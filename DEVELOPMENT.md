# Development Setup

## Prerequisites

- Podman
- Python (see `.python-version` for required version)
- A production database dump (optional, see below)

## Quick Start

This needs Podman and [uv](https://docs.astral.sh/uv/getting-started/installation/); uv installs the required Python.

`scripts/dev.sh` does every step below for you:

```bash
scripts/dev.sh setup                                 # fresh database
scripts/dev.sh setup --restore /path/to/dump.pgdump  # restore a production dump
scripts/dev.sh reset [--restore PATH] [-y]           # delete the database and Redis then set up again
scripts/dev.sh start                                 # start the containers and the server, open the browser
scripts/dev.sh stop                                  # stop the server and the containers
scripts/dev.sh test [PYTEST ARGS...]                 # start the containers and run the tests
scripts/dev.sh lint                                  # fix lint errors and format the code with ruff
```

`setup` creates the environment.

`start` starts the containers and the server.

`stop` stops the server and the containers.

`test` starts the containers, compiles the translations, then runs `pytest`. Arguments after `test` go to pytest, for example `scripts/dev.sh test tests/reading_lists -k detail`. After you change a migration add `--create-db` once to rebuild the test database. On Windows, pass the pytest arguments as one quoted string: `scripts\dev.cmd test -PytestArgs "tests/reading_lists -k detail"`.

`lint` runs `ruff check . --fix` and then `ruff format .`. It stops if ruff finds an error it cannot fix.

On Windows use `scripts\dev.cmd`. Start the Podman machine first (`podman machine start`).

```bat
scripts\dev.cmd setup
scripts\dev.cmd setup -Restore C:\path\to\dump.pgdump
scripts\dev.cmd reset [-Restore PATH] [-Yes]
scripts\dev.cmd start
scripts\dev.cmd stop
scripts\dev.cmd test
scripts\dev.cmd lint
```

The sections below describe the same steps done by hand.

## Container Setup

### PostgreSQL

```bash
podman run -d \
  --name metron-postgres \
  -e POSTGRES_DB=metron \
  -e POSTGRES_USER=<DB User> \
  -e POSTGRES_PASSWORD=<DB Password> \
  -p 5432:5432 \
  -v metron-pg18data:/var/lib/postgresql \
  postgres:18
```

The named volume (`metron-pg18data`) ensures data persists even if the container is removed.
PostgreSQL 18 images keep their data in `/var/lib/postgresql/18/docker`, so the
volume must be mounted at `/var/lib/postgresql`, not `/var/lib/postgresql/data`.

### Redis

```bash
podman run -d \
  --name metron-redis \
  -p 6379:6379 \
  redis
```

## Environment Variables

Copy `.env.example` to `.env` and fill in the values. Add the following variables that are not in the example:

```ini
DB_HOST=localhost

REDIS_URL=redis://localhost:6379/0
```

## Database Setup

### Option A: Restore from a production dump

First, set up the required PostgreSQL extensions and the immutable `unaccent` wrapper (needed for trigram indexes):

```bash
podman exec -it metron-postgres psql -U <DB User> -d metron -c "
CREATE EXTENSION IF NOT EXISTS unaccent;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE OR REPLACE FUNCTION public.unaccent(text)
  RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT AS
  \$\$ SELECT public.unaccent('public.unaccent', \$1) \$\$;
"
```

Then copy the dump into the container and restore it:

```bash
podman cp /path/to/dump.pgdump metron-postgres:/tmp/dump.pgdump
podman exec -it metron-postgres pg_restore -U <DB User> -d metron --no-owner /tmp/dump.pgdump
```

Finally, apply any migrations not yet on production:

```bash
python manage.py migrate
```

### Option B: Fresh database

```bash
python manage.py migrate

# Load required fixtures for a fresh database.
python manage.py seed_fixtures
```

`seed_fixtures` loads every fixture in `comicsdb/fixtures` whose tables are all empty and skips the rest. Plain `loaddata` replaces rows with the same primary key. Running it on a restored production database would overwrite production's values. A fixture that refers to rows a fresh database lacks, such as `universes.yaml` (which needs its publishers), is reported and skipped.

## Starting and Stopping Containers

```bash
# Start
podman start metron-postgres metron-redis

# Stop
podman stop metron-postgres metron-redis
```
