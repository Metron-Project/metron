#!/usr/bin/env bash
# Set up, reset, start, stop, test or lint the local Metron development environment.
#
#   scripts/dev.sh setup [--restore PATH]       Create containers, .env, venv, and migrate.
#   scripts/dev.sh reset [--restore PATH] [-y]  Delete the database and Redis, then set up again.
#   scripts/dev.sh start                        Start the containers and the dev server, and
#                                               open it in the browser.
#   scripts/dev.sh stop                         Stop the dev server and the containers.
#   scripts/dev.sh test [PYTEST ARGS...]        Start the containers and run pytest; any
#                                               arguments are passed on to pytest.
#   scripts/dev.sh lint                         Fix lint errors and format the code with ruff.
#
# setup is safe to run again: it reuses what already exists and only fills in what is missing.
# reset keeps .env and .venv; it throws away the containers and the database volume.
#
# Needs podman and uv (https://docs.astral.sh/uv/). uv installs the Python version the
# project requires.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PG_CONTAINER=metron-postgres
PG_VOLUME=metron-pg18data
PG_IMAGE=docker.io/library/postgres:18
REDIS_CONTAINER=metron-redis
REDIS_IMAGE=docker.io/library/redis:latest
ENV_FILE="$ROOT/.env"
SERVER_HOST=127.0.0.1
SERVER_PORT=8000
SERVER_URL="http://$SERVER_HOST:$SERVER_PORT"

info() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mwarning:\033[0m %s\n' "$*" >&2; }
die() { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
    # Print the comment block at the top of this file.
    awk 'NR == 1 { next } /^#/ { sub(/^# ?/, ""); print; next } { exit }' "$0"
    exit "${1:-0}"
}

# Read KEY from .env without sourcing it (values may contain shell-special characters).
env_get() {
    local line
    line="$(grep -E "^$1=" "$ENV_FILE" | tail -n 1 || true)"
    printf '%s' "${line#*=}"
}

# Set KEY=VALUE in .env, replacing the existing line or appending one.
env_set() {
    local key="$1" value="$2" tmp
    tmp="$(mktemp)"
    if grep -qE "^$key=" "$ENV_FILE"; then
        awk -v k="$key" -v v="$value" 'index($0, k "=") == 1 { print k "=" v; next } { print }' \
            "$ENV_FILE" >"$tmp"
    else
        cat "$ENV_FILE" >"$tmp"
        printf '%s=%s\n' "$key" "$value" >>"$tmp"
    fi
    cat "$tmp" >"$ENV_FILE"
    rm -f "$tmp"
}

container_exists() { podman container exists "$1"; }
container_running() {
    [[ "$(podman container inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" == "true" ]]
}

check_prereqs() {
    command -v podman >/dev/null || die "podman is not installed."
    command -v uv >/dev/null ||
        die "uv is not installed. See https://docs.astral.sh/uv/getting-started/installation/"
}

# True if KEY has a real value in .env (not empty, not a <Placeholder> from .env.example).
env_has() {
    local value
    value="$(env_get "$1")"
    [[ -n "$value" && "$value" != \<*\> ]]
}

# Set KEY only if it has no real value yet.
env_default() { env_has "$1" || { env_set "$1" "$2"; info "  set $1 in .env"; }; }

ensure_env_file() {
    if [[ -f "$ENV_FILE" ]]; then
        info "Using existing .env (filling in anything missing)"
    else
        info "Creating .env from .env.example"
        cp "$ROOT/.env.example" "$ENV_FILE"
    fi

    # Add any key from .env.example that .env lacks: settings read most with no default.
    local line key
    while IFS= read -r line; do
        [[ "$line" =~ ^([A-Z0-9_]+)= ]] || continue
        key="${BASH_REMATCH[1]}"
        grep -qE "^$key=" "$ENV_FILE" || printf '%s\n' "$line" >>"$ENV_FILE"
    done <"$ROOT/.env.example"

    # Database: Django's DB_* and the container's POSTGRES_* must match. Take whichever set
    # already has a value, else a dev default.
    local name user password
    name="$(env_has DB_NAME && env_get DB_NAME || env_get POSTGRES_DB)"
    user="$(env_has DB_USER && env_get DB_USER || env_get POSTGRES_USER)"
    password="$(env_has DB_PASSWORD && env_get DB_PASSWORD || env_get POSTGRES_PASSWORD)"
    [[ -n "$name" && "$name" != \<*\> ]] || name=metron
    [[ -n "$user" && "$user" != \<*\> ]] || user=metron
    [[ -n "$password" && "$password" != \<*\> ]] || password="$(openssl rand -hex 16)"
    env_default DB_NAME "$name"
    env_default DB_USER "$user"
    env_default DB_PASSWORD "$password"
    env_default POSTGRES_DB "$name"
    env_default POSTGRES_USER "$user"
    env_default POSTGRES_PASSWORD "$password"
    env_default DB_HOST localhost
    env_default REDIS_URL redis://localhost:6379/0
    env_default SECRET_KEY "$(openssl rand -base64 48 | tr -d '\n=+/')"
    env_default ED25519_PRIVATE_KEY_HEX "$(openssl rand -hex 32)"

    [[ "$(env_get POSTGRES_USER)" == "$(env_get DB_USER)" &&
        "$(env_get POSTGRES_PASSWORD)" == "$(env_get DB_PASSWORD)" &&
        "$(env_get POSTGRES_DB)" == "$(env_get DB_NAME)" ]] ||
        die "POSTGRES_* and DB_* values in .env do not match."
}

ensure_venv() {
    info "Installing Python dependencies (uv sync)"
    uv sync
}

ensure_postgres() {
    if ! container_exists "$PG_CONTAINER"; then
        info "Creating $PG_CONTAINER container"
        podman run -d \
            --name "$PG_CONTAINER" \
            -e POSTGRES_DB="$(env_get POSTGRES_DB)" \
            -e POSTGRES_USER="$(env_get POSTGRES_USER)" \
            -e POSTGRES_PASSWORD="$(env_get POSTGRES_PASSWORD)" \
            -p 127.0.0.1:5432:5432 \
            -v "$PG_VOLUME":/var/lib/postgresql \
            "$PG_IMAGE" >/dev/null
    elif ! container_running "$PG_CONTAINER"; then
        info "Starting $PG_CONTAINER"
        podman start "$PG_CONTAINER" >/dev/null
    else
        info "$PG_CONTAINER is already running"
    fi

    # Check over TCP: during first-run init the server listens only on the Unix socket,
    # and it restarts once init finishes.
    info "Waiting for PostgreSQL to accept connections"
    local i
    for i in $(seq 1 60); do
        if podman exec "$PG_CONTAINER" pg_isready -h 127.0.0.1 -q 2>/dev/null; then
            check_db_password
            return
        fi
        sleep 1
    done
    die "PostgreSQL did not become ready. Check: podman logs $PG_CONTAINER"
}

# Check that PostgreSQL accepts the DB_* credentials in .env. The database volume keeps the
# password it was first created with, so a regenerated .env no longer matches it. Connections
# from 127.0.0.1 inside the container are trusted without a password, so connect through the
# container's own address, which needs the password like Django's connections do.
check_db_password() {
    if ! podman exec -e PGPASSWORD="$(env_get DB_PASSWORD)" "$PG_CONTAINER" \
        sh -c 'psql -h "$(hostname -i | cut -d " " -f 1)" -U "$1" -d "$2" -tAc "SELECT 1"' \
        sh "$(env_get DB_USER)" "$(env_get DB_NAME)" >/dev/null 2>&1; then
        die "PostgreSQL rejected the database password in .env (DB_PASSWORD).
       The $PG_VOLUME volume keeps the password it was first created with. Either:
         - put that password back in .env as DB_PASSWORD and POSTGRES_PASSWORD, or
         - run: scripts/dev.sh reset   (deletes the local database and starts over)"
    fi
}

ensure_redis() {
    if ! container_exists "$REDIS_CONTAINER"; then
        info "Creating $REDIS_CONTAINER container"
        podman run -d --name "$REDIS_CONTAINER" -p 127.0.0.1:6379:6379 "$REDIS_IMAGE" >/dev/null
    elif ! container_running "$REDIS_CONTAINER"; then
        info "Starting $REDIS_CONTAINER"
        podman start "$REDIS_CONTAINER" >/dev/null
    else
        info "$REDIS_CONTAINER is already running"
    fi
}

psql_exec() {
    podman exec -i "$PG_CONTAINER" \
        psql -v ON_ERROR_STOP=1 -q -U "$(env_get POSTGRES_USER)" -d "$(env_get POSTGRES_DB)" "$@"
}

ensure_extensions() {
    info "Creating PostgreSQL extensions and the immutable unaccent wrapper"
    psql_exec <<'SQL'
SET client_min_messages = warning;
CREATE EXTENSION IF NOT EXISTS unaccent;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE OR REPLACE FUNCTION public.unaccent(text)
  RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT AS
  $$ SELECT public.unaccent('public.unaccent', $1) $$;
SQL
}

database_has_tables() {
    [[ "$(psql_exec -tAc "SELECT to_regclass('public.django_migrations') IS NOT NULL")" == "t" ]]
}

restore_dump() {
    local dump="$1"
    if database_has_tables; then
        die "The database already has data, so the dump was not restored. Use: scripts/dev.sh reset --restore $dump"
    fi
    info "Restoring $dump (this can take a while)"
    podman cp "$dump" "$PG_CONTAINER":/tmp/dump.pgdump
    # pg_restore exits non-zero on harmless warnings (e.g. missing roles), so don't abort.
    if ! podman exec "$PG_CONTAINER" pg_restore -U "$(env_get POSTGRES_USER)" \
        -d "$(env_get POSTGRES_DB)" --no-owner --no-privileges /tmp/dump.pgdump; then
        warn "pg_restore reported errors; check the output above."
    fi
    podman exec "$PG_CONTAINER" rm -f /tmp/dump.pgdump
}

migrate() {
    info "Applying migrations"
    uv run python manage.py migrate
}

# Load each fixture in comicsdb/fixtures whose tables are still empty, so a restored
# production database and local edits are never overwritten.
seed_fixtures() {
    info "Loading fixtures into empty tables"
    uv run python manage.py seed_fixtures
}

DEV_USER=dev
DEV_EMAIL=dev@metron.dev
DEV_PASSWORD=dev

ensure_superuser() {
    if [[ "$(psql_exec -tAc "SELECT 1 FROM users_customuser WHERE username = '$DEV_USER'")" == "1" ]]; then
        info "User $DEV_USER already exists"
        return
    fi
    info "Creating superuser $DEV_USER (password: $DEV_PASSWORD)"
    DJANGO_SUPERUSER_PASSWORD="$DEV_PASSWORD" uv run python manage.py createsuperuser \
        --noinput --username "$DEV_USER" --email "$DEV_EMAIL"
}

cmd_setup() {
    local dump=""
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --restore) [[ $# -ge 2 ]] || die "--restore needs a path."; dump="$2"; shift 2 ;;
            -h | --help) usage ;;
            *) die "Unknown option for setup: $1" ;;
        esac
    done
    [[ -z "$dump" || -f "$dump" ]] || die "Dump file not found: $dump"
    [[ -z "$dump" ]] || dump="$(cd "$(dirname "$dump")" && pwd)/$(basename "$dump")"

    check_prereqs
    ensure_env_file
    ensure_postgres
    ensure_redis
    ensure_extensions
    [[ -z "$dump" ]] || restore_dump "$dump"
    ensure_venv
    migrate
    seed_fixtures
    ensure_superuser

    echo
    info "Development environment is ready."
    cat <<EOF
  Start the server:    scripts/dev.sh start
  Stop everything:     scripts/dev.sh stop
  Log in as:           $DEV_USER / $DEV_PASSWORD
EOF
}

# True if something accepts TCP connections on the dev server port.
server_listening() { (exec 3<>"/dev/tcp/$SERVER_HOST/$SERVER_PORT") 2>/dev/null; }

open_browser() {
    local opener
    for opener in xdg-open open; do
        if command -v "$opener" >/dev/null; then
            "$opener" "$SERVER_URL" >/dev/null 2>&1 &
            return
        fi
    done
    info "Open $SERVER_URL in your browser."
}

cmd_start() {
    [[ $# -eq 0 ]] || die "start takes no options."
    check_prereqs
    if [[ ! -f "$ENV_FILE" || ! -d "$ROOT/.venv" ]] ||
        ! container_exists "$PG_CONTAINER" || ! container_exists "$REDIS_CONTAINER"; then
        die "Setup has not been run yet. Run: scripts/dev.sh setup"
    fi
    if server_listening; then
        die "Something is already using port $SERVER_PORT. Stop it with: scripts/dev.sh stop"
    fi

    ensure_postgres
    ensure_redis

    # Open the browser once the server accepts connections (give up after 60 seconds).
    (
        for _ in $(seq 1 120); do
            if server_listening; then open_browser; exit; fi
            sleep 0.5
        done
    ) &

    info "Starting the development server at $SERVER_URL (Ctrl+C to stop)"
    exec uv run python manage.py runserver "$SERVER_HOST:$SERVER_PORT"
}

# PIDs of runserver processes (uv, the autoreloader and its child) started from this checkout.
# Where /proc is available, processes running in another directory (another project) are skipped.
runserver_pids() {
    local pid
    for pid in $(pgrep -f 'manage\.py runserver' || true); do
        if [[ -d /proc ]]; then
            [[ "$(readlink "/proc/$pid/cwd" 2>/dev/null)" == "$ROOT" ]] || continue
        fi
        echo "$pid"
    done
}

cmd_stop() {
    [[ $# -eq 0 ]] || die "stop takes no options."
    command -v podman >/dev/null || die "podman is not installed."

    local pids
    pids="$(runserver_pids)"
    if [[ -n "$pids" ]]; then
        info "Stopping the development server"
        # shellcheck disable=SC2086
        kill $pids 2>/dev/null || true
        for _ in $(seq 1 20); do
            pids="$(runserver_pids)"
            [[ -n "$pids" ]] || break
            sleep 0.25
        done
        # shellcheck disable=SC2086
        [[ -z "$pids" ]] || kill -9 $pids 2>/dev/null || true
    else
        info "The development server is not running"
    fi

    local name running=()
    for name in "$PG_CONTAINER" "$REDIS_CONTAINER"; do
        if container_running "$name"; then running+=("$name"); fi
    done
    if [[ ${#running[@]} -gt 0 ]]; then
        info "Stopping ${running[*]}"
        podman stop "${running[@]}" >/dev/null
    else
        info "The containers are not running"
    fi
}

cmd_test() {
    check_prereqs
    if [[ ! -f "$ENV_FILE" || ! -d "$ROOT/.venv" ]] ||
        ! container_exists "$PG_CONTAINER" || ! container_exists "$REDIS_CONTAINER"; then
        die "Setup has not been run yet. Run: scripts/dev.sh setup"
    fi

    ensure_postgres
    ensure_redis

    # .mo files are not committed; CI compiles them before testing, so do the same.
    if command -v msgfmt >/dev/null; then
        info "Compiling translations"
        uv run python manage.py compilemessages >/dev/null
    else
        warn "msgfmt not found (install gettext); translations are not compiled."
    fi

    info "Running pytest"
    exec uv run pytest "$@"
}

cmd_lint() {
    [[ $# -eq 0 ]] || die "lint takes no options."
    check_prereqs
    [[ -d "$ROOT/.venv" ]] || die "Setup has not been run yet. Run: scripts/dev.sh setup"
    info "Fixing lint errors (ruff check --fix)"
    uv run ruff check . --fix
    info "Formatting (ruff format)"
    uv run ruff format .
}

cmd_reset() {
    local yes=false args=()
    while [[ $# -gt 0 ]]; do
        case "$1" in
            -y | --yes) yes=true; shift ;;
            -h | --help) usage ;;
            *) args+=("$1"); shift ;;
        esac
    done

    check_prereqs
    if ! $yes; then
        printf 'This deletes the %s and %s containers and the %s volume (all local data).\n' \
            "$PG_CONTAINER" "$REDIS_CONTAINER" "$PG_VOLUME"
        read -r -p "Continue? [y/N] " reply
        [[ "$reply" =~ ^[Yy]$ ]] || die "Aborted."
    fi

    info "Removing containers and database volume"
    # The containers go first: a volume still in use cannot be removed. If the old volume
    # survived, setup would reuse it with its old password, so make sure it is gone.
    podman rm -f "$PG_CONTAINER" "$REDIS_CONTAINER" >/dev/null 2>&1 || true
    podman volume rm -f "$PG_VOLUME" >/dev/null 2>&1 || true
    ! container_exists "$PG_CONTAINER" && ! container_exists "$REDIS_CONTAINER" ||
        die "Could not remove the containers. Check: podman ps -a"
    ! podman volume exists "$PG_VOLUME" ||
        die "Could not remove the $PG_VOLUME volume. Check: podman volume inspect $PG_VOLUME"

    # setup then creates the new container from the credentials in .env, so they match.
    cmd_setup "${args[@]+"${args[@]}"}"
}

case "${1:-}" in
    setup) shift; cmd_setup "$@" ;;
    reset) shift; cmd_reset "$@" ;;
    start) shift; cmd_start "$@" ;;
    stop) shift; cmd_stop "$@" ;;
    test) shift; cmd_test "$@" ;;
    lint) shift; cmd_lint "$@" ;;
    -h | --help | help) usage ;;
    *) usage 1 ;;
esac
