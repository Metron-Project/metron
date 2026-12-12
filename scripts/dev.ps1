<#
.SYNOPSIS
Set up, reset, start, stop, test or lint the local Metron development environment (Windows version of dev.sh).

.DESCRIPTION
    scripts\dev.cmd setup [-Restore PATH]          Create containers, .env, venv, and migrate.
    scripts\dev.cmd reset [-Restore PATH] [-Yes]   Delete the database and Redis, then set up again.
    scripts\dev.cmd start                          Start the containers and the dev server, and
                                                   open it in the browser.
    scripts\dev.cmd stop                           Stop the dev server and the containers.
    scripts\dev.cmd test [-PytestArgs "ARGS"]      Start the containers and run pytest. Pass
                                                   pytest arguments as one quoted string.
    scripts\dev.cmd lint                           Fix lint errors and format the code with ruff.

setup is safe to run again: it reuses what already exists and only fills in what is missing.
reset keeps .env and .venv; it throws away the containers and the database volume.

Needs Podman (with a running podman machine) and uv (https://docs.astral.sh/uv/).
uv installs the Python version the project requires.

dev.cmd runs this script with the execution policy bypassed. To run it directly:
    powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 setup

.EXAMPLE
scripts\dev.cmd setup -Restore C:\dumps\metron.pgdump

.EXAMPLE
scripts\dev.cmd test -PytestArgs "tests/reading_lists -k 'detail and not url'"
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('setup', 'reset', 'start', 'stop', 'test', 'lint', 'help')]
    [string]$Command = 'help',

    # A pg_dump custom-format file to restore into the empty database.
    [string]$Restore,

    # reset only: skip the confirmation prompt.
    [Alias('y')]
    [switch]$Yes,

    # test only: arguments for pytest, as one string. pytest reads them from PYTEST_ADDOPTS,
    # so PowerShell never parses them (it would read -v as -Verbose).
    [string]$PytestArgs
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$PgContainer = 'metron-postgres'
$PgVolume = 'metron-pg18data'
$PgImage = 'docker.io/library/postgres:18'
$RedisContainer = 'metron-redis'
$RedisImage = 'docker.io/library/redis:latest'
$EnvFile = Join-Path $Root '.env'
$EnvExample = Join-Path $Root '.env.example'
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$ServerHost = '127.0.0.1'
$ServerPort = 8000
$ServerUrl = "http://${ServerHost}:$ServerPort"

function Write-Info([string]$Message) { Write-Host '==> ' -ForegroundColor Blue -NoNewline; Write-Host $Message }
function Write-Warn([string]$Message) { Write-Host "warning: $Message" -ForegroundColor Yellow }
function Stop-WithError([string]$Message) {
    Write-Host "error: $Message" -ForegroundColor Red
    exit 1
}

function Show-Usage {
    Get-Help $PSCommandPath -Detailed | Out-String | Write-Host
}

# Run a native command and return its exit code. Under Windows PowerShell 5.1, stderr from a
# native command becomes an error record, which 'Stop' would turn into a terminating error.
function Invoke-Native {
    param([scriptblock]$Block, [switch]$Quiet)
    $ErrorActionPreference = 'Continue'
    if ($Quiet) { & $Block *> $null } else { & $Block | Out-Host }
    return $LASTEXITCODE
}

function Assert-Native([scriptblock]$Block, [string]$What) {
    $code = Invoke-Native $Block
    if ($code -ne 0) { Stop-WithError "$What failed (exit code $code)." }
}

# ── .env helpers ──────────────────────────────────────────────────────────────
# .env is read and written as plain lines (never dot-sourced); written as UTF-8 without a BOM
# and with LF line endings, so python-decouple reads it the same as on Linux.

function Read-EnvLines {
    if (Test-Path $EnvFile) { return @([System.IO.File]::ReadAllLines($EnvFile)) }
    return @()
}

function Write-EnvLines([string[]]$Lines) {
    [System.IO.File]::WriteAllText($EnvFile, (($Lines -join "`n") + "`n"), $Utf8NoBom)
}

function Get-EnvValue([string]$Key) {
    $value = ''
    foreach ($line in Read-EnvLines) {
        if ($line.StartsWith("$Key=")) { $value = $line.Substring($Key.Length + 1) }
    }
    return $value
}

function Set-EnvValue([string]$Key, [string]$Value) {
    $lines = @(Read-EnvLines)
    $found = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i].StartsWith("$Key=")) { $lines[$i] = "$Key=$Value"; $found = $true }
    }
    if (-not $found) { $lines += "$Key=$Value" }
    Write-EnvLines $lines
}

# True if the value is real: not empty, not a <Placeholder> from .env.example.
function Test-RealValue([string]$Value) {
    return ($Value -ne '') -and -not ($Value.StartsWith('<') -and $Value.EndsWith('>'))
}

function Test-EnvValue([string]$Key) { return Test-RealValue (Get-EnvValue $Key) }

# Set KEY only if it has no real value yet.
function Set-EnvDefault([string]$Key, [string]$Value) {
    if (-not (Test-EnvValue $Key)) {
        Set-EnvValue $Key $Value
        Write-Info "  set $Key in .env"
    }
}

function Get-RandomBytes([int]$Count) {
    $bytes = New-Object byte[] $Count
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    $rng.Dispose()
    return , $bytes
}

function New-RandomHex([int]$Bytes) {
    return -join ((Get-RandomBytes $Bytes) | ForEach-Object { $_.ToString('x2') })
}

function New-SecretKey {
    return [Convert]::ToBase64String((Get-RandomBytes 48)) -replace '[=+/]', ''
}

# ── Steps ─────────────────────────────────────────────────────────────────────

function Assert-Prereqs {
    if (-not (Get-Command podman -ErrorAction SilentlyContinue)) {
        Stop-WithError 'podman is not installed. See https://podman.io/docs/installation#windows'
    }
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        Stop-WithError 'uv is not installed. See https://docs.astral.sh/uv/getting-started/installation/'
    }
    if ((Invoke-Native { podman info } -Quiet) -ne 0) {
        Stop-WithError 'podman cannot reach its machine. Start it with: podman machine start'
    }
}

function Initialize-EnvFile {
    if (Test-Path $EnvFile) {
        Write-Info 'Using existing .env (filling in anything missing)'
    } else {
        Write-Info 'Creating .env from .env.example'
        Write-EnvLines ([System.IO.File]::ReadAllLines($EnvExample))
    }

    # Add any key from .env.example that .env lacks: settings read most with no default.
    $lines = @(Read-EnvLines)
    $added = $false
    foreach ($line in [System.IO.File]::ReadAllLines($EnvExample)) {
        if ($line -cmatch '^([A-Z0-9_]+)=') {
            $key = $Matches[1]
            if (-not ($lines | Where-Object { $_.StartsWith("$key=") })) {
                $lines += $line
                $added = $true
            }
        }
    }
    if ($added) { Write-EnvLines $lines }

    # Database: Django's DB_* and the container's POSTGRES_* must match. Take whichever set
    # already has a value, else a dev default.
    $name = if (Test-EnvValue 'DB_NAME') { Get-EnvValue 'DB_NAME' } else { Get-EnvValue 'POSTGRES_DB' }
    $user = if (Test-EnvValue 'DB_USER') { Get-EnvValue 'DB_USER' } else { Get-EnvValue 'POSTGRES_USER' }
    $password = if (Test-EnvValue 'DB_PASSWORD') { Get-EnvValue 'DB_PASSWORD' } else { Get-EnvValue 'POSTGRES_PASSWORD' }
    if (-not (Test-RealValue $name)) { $name = 'metron' }
    if (-not (Test-RealValue $user)) { $user = 'metron' }
    if (-not (Test-RealValue $password)) { $password = New-RandomHex 16 }
    Set-EnvDefault 'DB_NAME' $name
    Set-EnvDefault 'DB_USER' $user
    Set-EnvDefault 'DB_PASSWORD' $password
    Set-EnvDefault 'POSTGRES_DB' $name
    Set-EnvDefault 'POSTGRES_USER' $user
    Set-EnvDefault 'POSTGRES_PASSWORD' $password
    Set-EnvDefault 'DB_HOST' 'localhost'
    Set-EnvDefault 'REDIS_URL' 'redis://localhost:6379/0'
    Set-EnvDefault 'SECRET_KEY' (New-SecretKey)
    Set-EnvDefault 'ED25519_PRIVATE_KEY_HEX' (New-RandomHex 32)

    if ((Get-EnvValue 'POSTGRES_USER') -cne (Get-EnvValue 'DB_USER') -or
        (Get-EnvValue 'POSTGRES_PASSWORD') -cne (Get-EnvValue 'DB_PASSWORD') -or
        (Get-EnvValue 'POSTGRES_DB') -cne (Get-EnvValue 'DB_NAME')) {
        Stop-WithError 'POSTGRES_* and DB_* values in .env do not match.'
    }
}

function Test-ContainerExists([string]$Name) {
    return (Invoke-Native { podman container exists $Name } -Quiet) -eq 0
}

function Test-ContainerRunning([string]$Name) {
    $ErrorActionPreference = 'Continue'
    $state = podman container inspect -f '{{.State.Running}}' $Name 2> $null
    return "$state".Trim() -eq 'true'
}

function Start-Postgres {
    if (-not (Test-ContainerExists $PgContainer)) {
        Write-Info "Creating $PgContainer container"
        $db = Get-EnvValue 'POSTGRES_DB'
        $user = Get-EnvValue 'POSTGRES_USER'
        $password = Get-EnvValue 'POSTGRES_PASSWORD'
        Assert-Native {
            podman run -d --name $PgContainer `
                -e "POSTGRES_DB=$db" -e "POSTGRES_USER=$user" -e "POSTGRES_PASSWORD=$password" `
                -p 127.0.0.1:5432:5432 -v "${PgVolume}:/var/lib/postgresql" $PgImage
        } "Creating $PgContainer"
    } elseif (-not (Test-ContainerRunning $PgContainer)) {
        Write-Info "Starting $PgContainer"
        Assert-Native { podman start $PgContainer } "Starting $PgContainer"
    } else {
        Write-Info "$PgContainer is already running"
    }

    # Check over TCP: during first-run init the server listens only on the Unix socket,
    # and it restarts once init finishes.
    Write-Info 'Waiting for PostgreSQL to accept connections'
    for ($i = 0; $i -lt 60; $i++) {
        if ((Invoke-Native { podman exec $PgContainer pg_isready -h 127.0.0.1 -q } -Quiet) -eq 0) {
            Assert-DbPassword
            return
        }
        Start-Sleep -Seconds 1
    }
    Stop-WithError "PostgreSQL did not become ready. Check: podman logs $PgContainer"
}

# Check that PostgreSQL accepts the DB_* credentials in .env. The database volume keeps the
# password it was first created with, so a regenerated .env no longer matches it. Connections
# from 127.0.0.1 inside the container are trusted without a password, so connect through the
# container's own address, which needs the password like Django's connections do.
function Assert-DbPassword {
    $password = Get-EnvValue 'DB_PASSWORD'
    $user = Get-EnvValue 'DB_USER'
    $db = Get-EnvValue 'DB_NAME'
    # No double quotes in the script: Windows PowerShell 5.1 strips them from native arguments.
    $script = 'h=$(hostname -i); psql -h ${h%% *} -U $1 -d $2 -tAc ''SELECT 1'''
    $code = Invoke-Native {
        podman exec -e "PGPASSWORD=$password" $PgContainer sh -c $script sh $user $db
    } -Quiet
    if ($code -ne 0) {
        Stop-WithError @"
PostgreSQL rejected the database password in .env (DB_PASSWORD).
       The $PgVolume volume keeps the password it was first created with. Either:
         - put that password back in .env as DB_PASSWORD and POSTGRES_PASSWORD, or
         - run: scripts\dev.cmd reset   (deletes the local database and starts over)
"@
    }
}

function Start-Redis {
    if (-not (Test-ContainerExists $RedisContainer)) {
        Write-Info "Creating $RedisContainer container"
        Assert-Native {
            podman run -d --name $RedisContainer -p 127.0.0.1:6379:6379 $RedisImage
        } "Creating $RedisContainer"
    } elseif (-not (Test-ContainerRunning $RedisContainer)) {
        Write-Info "Starting $RedisContainer"
        Assert-Native { podman start $RedisContainer } "Starting $RedisContainer"
    } else {
        Write-Info "$RedisContainer is already running"
    }
}

# Run SQL through psql in the container and return its output.
function Invoke-Psql([string]$Sql, [switch]$Scalar) {
    $ErrorActionPreference = 'Continue'
    $user = Get-EnvValue 'POSTGRES_USER'
    $db = Get-EnvValue 'POSTGRES_DB'
    $extra = @()
    if ($Scalar) { $extra = @('-t', '-A') }
    $output = $Sql | podman exec -i $PgContainer psql -v ON_ERROR_STOP=1 -q -U $user -d $db @extra
    if ($LASTEXITCODE -ne 0) { Stop-WithError 'psql failed; see the output above.' }
    return $output
}

function Initialize-Extensions {
    Write-Info 'Creating PostgreSQL extensions and the immutable unaccent wrapper'
    $sql = @'
SET client_min_messages = warning;
CREATE EXTENSION IF NOT EXISTS unaccent;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE OR REPLACE FUNCTION public.unaccent(text)
  RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT AS
  $$ SELECT public.unaccent('public.unaccent', $1) $$;
'@
    Invoke-Psql $sql | Out-Host
}

function Test-DatabaseHasTables {
    $result = Invoke-Psql "SELECT to_regclass('public.django_migrations') IS NOT NULL;" -Scalar
    return "$result".Trim() -eq 't'
}

function Restore-Dump([string]$Dump) {
    if (Test-DatabaseHasTables) {
        Stop-WithError "The database already has data, so the dump was not restored. Use: scripts\dev.cmd reset -Restore $Dump"
    }
    Write-Info "Restoring $Dump (this can take a while)"
    # Copy by bare file name from the dump's folder: podman cp reads 'C:\...' as container 'C'.
    Push-Location (Split-Path -Parent $Dump)
    try {
        $leaf = Split-Path -Leaf $Dump
        Assert-Native { podman cp ".\$leaf" "${PgContainer}:/tmp/dump.pgdump" } 'Copying the dump into the container'
    } finally {
        Pop-Location
    }
    $user = Get-EnvValue 'POSTGRES_USER'
    $db = Get-EnvValue 'POSTGRES_DB'
    # pg_restore exits non-zero on harmless warnings (e.g. missing roles), so don't abort.
    $code = Invoke-Native {
        podman exec $PgContainer pg_restore -U $user -d $db --no-owner --no-privileges /tmp/dump.pgdump
    }
    if ($code -ne 0) { Write-Warn 'pg_restore reported errors; check the output above.' }
    Invoke-Native { podman exec $PgContainer rm -f /tmp/dump.pgdump } -Quiet | Out-Null
}

$DevUser = 'dev'
$DevEmail = 'dev@metron.dev'
$DevPassword = 'dev'

# Load each fixture in comicsdb/fixtures whose tables are still empty, so a restored
# production database and local edits are never overwritten.
function Initialize-Fixtures {
    Write-Info 'Loading fixtures into empty tables'
    Assert-Native { uv run python manage.py seed_fixtures } 'Loading fixtures'
}

function Initialize-Superuser {
    $exists = Invoke-Psql "SELECT 1 FROM users_customuser WHERE username = '$DevUser';" -Scalar
    if ("$exists".Trim() -eq '1') {
        Write-Info "User $DevUser already exists"
        return
    }
    Write-Info "Creating superuser $DevUser (password: $DevPassword)"
    $env:DJANGO_SUPERUSER_PASSWORD = $DevPassword
    try {
        Assert-Native {
            uv run python manage.py createsuperuser --noinput --username $DevUser --email $DevEmail
        } 'Creating the superuser'
    } finally {
        Remove-Item Env:DJANGO_SUPERUSER_PASSWORD -ErrorAction SilentlyContinue
    }
}

function Invoke-Setup {
    $dump = $null
    if ($Restore) {
        if (-not (Test-Path -LiteralPath $Restore -PathType Leaf)) { Stop-WithError "Dump file not found: $Restore" }
        $dump = (Resolve-Path -LiteralPath $Restore).ProviderPath
    }

    Assert-Prereqs
    Initialize-EnvFile
    Start-Postgres
    Start-Redis
    Initialize-Extensions
    if ($dump) { Restore-Dump $dump }

    Write-Info 'Installing Python dependencies (uv sync)'
    Assert-Native { uv sync } 'uv sync'
    Write-Info 'Applying migrations'
    Assert-Native { uv run python manage.py migrate } 'Migrations'
    Initialize-Fixtures
    Initialize-Superuser

    Write-Host ''
    Write-Info 'Development environment is ready.'
    Write-Host @"
  Start the server:    scripts\dev.cmd start
  Stop everything:     scripts\dev.cmd stop
  Log in as:           $DevUser / $DevPassword
"@
}

# True if something accepts TCP connections on the dev server port.
function Test-ServerListening {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        return $client.ConnectAsync($ServerHost, $ServerPort).Wait(500) -and $client.Connected
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

function Invoke-Start {
    Assert-Prereqs
    if (-not (Test-Path $EnvFile) -or -not (Test-Path (Join-Path $Root '.venv')) -or
        -not (Test-ContainerExists $PgContainer) -or -not (Test-ContainerExists $RedisContainer)) {
        Stop-WithError 'Setup has not been run yet. Run: scripts\dev.cmd setup'
    }
    if (Test-ServerListening) {
        Stop-WithError "Something is already using port $ServerPort. Stop it with: scripts\dev.cmd stop"
    }

    Start-Postgres
    Start-Redis

    # Open the browser once the server accepts connections (give up after 60 seconds).
    $opener = Start-Job -ArgumentList $ServerHost, $ServerPort, $ServerUrl -ScriptBlock {
        param($HostName, $Port, $Url)
        for ($i = 0; $i -lt 120; $i++) {
            $client = New-Object System.Net.Sockets.TcpClient
            try {
                if ($client.ConnectAsync($HostName, $Port).Wait(500) -and $client.Connected) {
                    Start-Process $Url
                    return
                }
            } catch {
            } finally {
                $client.Dispose()
            }
            Start-Sleep -Milliseconds 500
        }
    }

    Write-Info "Starting the development server at $ServerUrl (Ctrl+C to stop)"
    # Called directly, not through Invoke-Native, so the server keeps its console (and colours).
    $ErrorActionPreference = 'Continue'
    try {
        uv run python manage.py runserver "${ServerHost}:$ServerPort"
        $code = $LASTEXITCODE
    } finally {
        Remove-Job $opener -Force -ErrorAction SilentlyContinue
    }
    exit $code
}

# runserver processes: uv, the autoreloader and its child. Windows does not expose a process's
# working directory, so this matches every runserver, including other projects'.
function Get-RunserverProcesses {
    if ($PSVersionTable.PSVersion.Major -ge 7) {
        return @(Get-Process | Where-Object {
                $_.Id -ne $PID -and "$($_.CommandLine)" -like '*manage.py*runserver*'
            })
    }
    return @(Get-CimInstance Win32_Process -Filter "CommandLine LIKE '%manage.py%runserver%'" |
            Where-Object { $_.ProcessId -ne $PID } |
            ForEach-Object { Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue })
}

function Invoke-Stop {
    if (-not (Get-Command podman -ErrorAction SilentlyContinue)) {
        Stop-WithError 'podman is not installed.'
    }

    $processes = @(Get-RunserverProcesses)
    if ($processes.Count -gt 0) {
        Write-Info 'Stopping the development server'
        $processes | Stop-Process -Force -ErrorAction SilentlyContinue
    } else {
        Write-Info 'The development server is not running'
    }

    if ((Invoke-Native { podman info } -Quiet) -ne 0) {
        Write-Info 'The podman machine is not running, so neither are the containers'
        return
    }
    $running = @($PgContainer, $RedisContainer | Where-Object { Test-ContainerRunning $_ })
    if ($running.Count -gt 0) {
        Write-Info "Stopping $($running -join ' ')"
        Assert-Native { podman stop @running } 'Stopping the containers'
    } else {
        Write-Info 'The containers are not running'
    }
}

function Invoke-Test {
    Assert-Prereqs
    if (-not (Test-Path $EnvFile) -or -not (Test-Path (Join-Path $Root '.venv')) -or
        -not (Test-ContainerExists $PgContainer) -or -not (Test-ContainerExists $RedisContainer)) {
        Stop-WithError 'Setup has not been run yet. Run: scripts\dev.cmd setup'
    }

    Start-Postgres
    Start-Redis

    # .mo files are not committed; CI compiles them before testing, so do the same.
    if (Get-Command msgfmt -ErrorAction SilentlyContinue) {
        Write-Info 'Compiling translations'
        $code = Invoke-Native { uv run python manage.py compilemessages } -Quiet
        if ($code -ne 0) { Stop-WithError "Compiling translations failed (exit code $code)." }
    } else {
        Write-Warn 'msgfmt not found (install gettext); translations are not compiled.'
    }

    Write-Info 'Running pytest'
    if ($PytestArgs) { $env:PYTEST_ADDOPTS = $PytestArgs }
    # Called directly, not through Invoke-Native, so pytest keeps its console (and colours).
    $ErrorActionPreference = 'Continue'
    try {
        uv run pytest
        $code = $LASTEXITCODE
    } finally {
        Remove-Item Env:PYTEST_ADDOPTS -ErrorAction SilentlyContinue
    }
    exit $code
}

function Invoke-Lint {
    Assert-Prereqs
    if (-not (Test-Path (Join-Path $Root '.venv'))) {
        Stop-WithError 'Setup has not been run yet. Run: scripts\dev.cmd setup'
    }
    Write-Info 'Fixing lint errors (ruff check --fix)'
    Assert-Native { uv run ruff check . --fix } 'ruff check'
    Write-Info 'Formatting (ruff format)'
    Assert-Native { uv run ruff format . } 'ruff format'
}

function Invoke-Reset {
    Assert-Prereqs
    if (-not $Yes) {
        Write-Host "This deletes the $PgContainer and $RedisContainer containers and the $PgVolume volume (all local data)."
        $reply = Read-Host 'Continue? [y/N]'
        if ($reply -notmatch '^[Yy]$') { Stop-WithError 'Aborted.' }
    }

    Write-Info 'Removing containers and database volume'
    # The containers go first: a volume still in use cannot be removed. If the old volume
    # survived, setup would reuse it with its old password, so make sure it is gone.
    Invoke-Native { podman rm -f $PgContainer $RedisContainer } -Quiet | Out-Null
    Invoke-Native { podman volume rm -f $PgVolume } -Quiet | Out-Null
    if ((Test-ContainerExists $PgContainer) -or (Test-ContainerExists $RedisContainer)) {
        Stop-WithError 'Could not remove the containers. Check: podman ps -a'
    }
    if ((Invoke-Native { podman volume exists $PgVolume } -Quiet) -eq 0) {
        Stop-WithError "Could not remove the $PgVolume volume. Check: podman volume inspect $PgVolume"
    }

    # setup then creates the new container from the credentials in .env, so they match.
    Invoke-Setup
}

switch ($Command) {
    { $_ -ne 'reset' -and $Yes } { Stop-WithError '-Yes only applies to reset.' }
    { $_ -notin 'setup', 'reset' -and $Restore } { Stop-WithError '-Restore only applies to setup and reset.' }
    { $_ -ne 'test' -and $PytestArgs } { Stop-WithError '-PytestArgs only applies to test.' }
    'setup' { Invoke-Setup }
    'reset' { Invoke-Reset }
    'start' { Invoke-Start }
    'stop' { Invoke-Stop }
    'test' { Invoke-Test }
    'lint' { Invoke-Lint }
    default { Show-Usage }
}
