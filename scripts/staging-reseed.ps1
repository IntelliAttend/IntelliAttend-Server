<#
.SYNOPSIS
  DESTROYS and rebuilds the local staging stack from the production snapshot.

.DESCRIPTION
  docker compose down -v (removes staging volumes) then up --build.
  First boot of an empty volume auto-restores backup/intelliattend_school.dump
  via scripts/staging-init-restore.sh (docker-entrypoint-initdb.d),
  then scripts/staging-migrate.ps1 applies alembic migrations (the dump
  is stamped at 0029; code head is 0042).
  Waits for the API health endpoint and prints a row summary.

.EXAMPLE
  scripts\staging-reseed.ps1          # prompts for confirmation
  scripts\staging-reseed.ps1 -Force   # no prompt
#>
[CmdletBinding()]
param(
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

$Root     = Split-Path -Parent $PSScriptRoot
$EnvFile  = Join-Path $Root 'backend\.env.staging'
$ComposeFile = Join-Path $Root 'docker-compose.staging.yml'

if (-not (Test-Path -LiteralPath $EnvFile)) {
    throw "backend/.env.staging missing - run scripts\staging-setup.ps1 first."
}

function Invoke-Compose {
    param([string[]]$ComposeArgs)
    & docker compose -f $script:ComposeFile --env-file $script:EnvFile @ComposeArgs
    if ($LASTEXITCODE -ne 0) { throw "docker compose $($ComposeArgs -join ' ') failed (exit $LASTEXITCODE)" }
}

Write-Host "RESEED: staging DB is destroyed and re-created from backup/intelliattend_school.dump" -ForegroundColor Yellow
if (-not $Force) {
    $answer = Read-Host "Type RESEED to continue"
    if ($answer -ne 'RESEED') { Write-Host "Aborted."; exit 1 }
}

Write-Host "== compose down -v ==" -ForegroundColor Cyan
Invoke-Compose @('down', '-v')

Write-Host "== compose up --build ==" -ForegroundColor Cyan
Invoke-Compose @('up', '-d', '--build')

Write-Host "== migrations (alembic upgrade head) ==" -ForegroundColor Cyan
& $PSScriptRoot\staging-migrate.ps1
if ($LASTEXITCODE -ne 0) { throw "staging-migrate.ps1 failed (exit $LASTEXITCODE)" }

# ── Wait for API (restore of a 3MB dump + migrations can take a while) ──
Write-Host "== waiting for api health (max 240s) ==" -ForegroundColor Cyan
$deadline = (Get-Date).AddSeconds(240)
$healthy = $false
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 5
    try {
        $r = Invoke-WebRequest -Uri 'http://localhost:8000/api/v1/health' -UseBasicParsing -TimeoutSec 4
        if ($r.StatusCode -eq 200) { $healthy = $true; break }
    }
    catch { }
    Write-Host "." -NoNewline
}
Write-Host ""

if ($healthy) {
    Write-Host "API healthy - verifying restored rows:" -ForegroundColor Green
    & $PSScriptRoot\staging-status.ps1
    exit $LASTEXITCODE
}
else {
    Write-Host "API did not become healthy within 240s - inspect:" -ForegroundColor Red
    Write-Host '  docker compose -f docker-compose.staging.yml --env-file backend/.env.staging logs --tail=50 api-staging db-staging'
    Invoke-Compose @('ps')
    exit 1
}
