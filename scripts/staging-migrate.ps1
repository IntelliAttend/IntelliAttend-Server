<#
.SYNOPSIS
  Applies alembic migrations to the local staging database (idempotent).

.DESCRIPTION
  The production snapshot dump is alembic-stamped at 0029 while the code
  carries migrations up to 0042 (0036 adds users.department_id, 0042
  backfills objects the stamp skips). Runs `alembic upgrade head` inside
  a one-off api container, retrying while Postgres finishes first-boot
  restore. Safe to run repeatedly - at head it is a no-op.

.EXAMPLE
  scripts\staging-migrate.ps1
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'

$Root     = Split-Path -Parent $PSScriptRoot
$EnvFile  = Join-Path $Root 'backend\.env.staging'
$ComposeFile = Join-Path $Root 'docker-compose.staging.yml'

if (-not (Test-Path -LiteralPath $EnvFile)) {
    throw "backend/.env.staging missing - run scripts\staging-setup.ps1 first."
}

function Get-EnvValue {
    param([string]$Name)
    foreach ($line in Get-Content -LiteralPath $EnvFile) {
        if ($line -match "^$Name=(.+)$") { return $Matches[1].Trim() }
    }
    return $null
}

$dbUrl = Get-EnvValue 'DATABASE_URL'
if (-not $dbUrl) { throw "DATABASE_URL missing from backend/.env.staging" }
$dbUrl = $dbUrl -replace '\+asyncpg', '+psycopg2'

$PgUser = Get-EnvValue 'POSTGRES_USER'
$PgDb   = Get-EnvValue 'POSTGRES_DB'
$PgPw   = Get-EnvValue 'POSTGRES_PASSWORD'
if (-not ($PgUser -and $PgDb -and $PgPw)) {
    throw "POSTGRES_USER/POSTGRES_DB/POSTGRES_PASSWORD missing from backend/.env.staging"
}

# The production dump ships duplicate alembic_version rows (same version
# twice after restore). Alembic updates only one of them, leaving a stale
# row that a later run may read and crash on. Keep exactly one row: the
# highest version.
Write-Host "== normalizing alembic_version (dedupe) ==" -ForegroundColor Cyan
& docker exec -e "PGPASSWORD=$PgPw" intelliattend-db-staging `
    psql -U $PgUser -d $PgDb -v ON_ERROR_STOP=1 -c `
    'DO $$ BEGIN IF to_regclass(''alembic_version'') IS NOT NULL THEN DELETE FROM alembic_version WHERE ctid <> (SELECT ctid FROM alembic_version ORDER BY version_num DESC, ctid DESC LIMIT 1); END IF; END $$;'
if ($LASTEXITCODE -ne 0) { throw "alembic_version normalization failed (exit $LASTEXITCODE)" }

Write-Host "== alembic upgrade head (one-off api container) ==" -ForegroundColor Cyan
$ok = $false
for ($i = 1; $i -le 12; $i++) {
    & docker compose -f $ComposeFile --env-file $EnvFile run --rm --no-deps -T `
        -e "DATABASE_URL=$dbUrl" api-staging alembic upgrade head
    if ($LASTEXITCODE -eq 0) { $ok = $true; break }
    Write-Host "alembic attempt $i failed (exit $LASTEXITCODE) - db initializing? retrying in 5s" -ForegroundColor Yellow
    Start-Sleep -Seconds 5
}
if (-not $ok) { throw "alembic upgrade head failed after 12 attempts." }
Write-Host "alembic: schema at head (0042)" -ForegroundColor Green
