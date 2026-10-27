<#
.SYNOPSIS
  Health + resource report for the local staging stack.

.DESCRIPTION
  Shows: compose service status, API health endpoints, container CPU/mem,
  and core row counts from the cloned database.
  Exit code 0 = API healthy, 1 = not healthy (automation-friendly).

.EXAMPLE
  scripts\staging-status.ps1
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

function Invoke-Compose {
    param([string[]]$ComposeArgs)
    & docker compose -f $script:ComposeFile --env-file $script:EnvFile @ComposeArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "docker compose $($ComposeArgs -join ' ') exited with $LASTEXITCODE"
    }
}

function Get-EnvValue {
    param([string]$Name, [string]$Default)
    $m = Select-String -Path $script:EnvFile -Pattern "^$Name=(.*)$" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($m) { return $m.Matches[0].Groups[1].Value.Trim() }
    return $Default
}

# ── 1. Containers ───────────────────────────────────────────
Write-Host "== containers ==" -ForegroundColor Cyan
Invoke-Compose @('ps')

# ── 2. API health ───────────────────────────────────────────
# NOTE: health.router is mounted WITHOUT an /api/v1 prefix (main.py:581):
#   /api/v1/health  -> lightweight handler (compose healthcheck target)
#   /health         -> full report incl. env self-report
#   /health/ready   -> postgres + redis readiness (503 when degraded)
Write-Host ""
Write-Host "== api health ==" -ForegroundColor Cyan
$apiHealthy = $false
foreach ($url in @('http://localhost:8000/api/v1/health', 'http://localhost:8000/health', 'http://localhost:8000/health/ready')) {
    try {
        $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 8
        $body = $r.Content
        if ($body.Length -gt 300) { $body = $body.Substring(0, 300) + '...' }
        Write-Host ("  OK   {0} -> {1} {2}" -f $url, $r.StatusCode, $body) -ForegroundColor Green
        if ($url -like '*/api/v1/health' -and $r.StatusCode -eq 200) { $apiHealthy = $true }
    }
    catch {
        Write-Host ("  FAIL {0} -> {1}" -f $url, $_.Exception.Message) -ForegroundColor Red
    }
}

# ── 3. Container resources ──────────────────────────────────
Write-Host ""
Write-Host "== container resources ==" -ForegroundColor Cyan
try {
    $names = @('intelliattend-api-staging', 'intelliattend-db-staging', 'intelliattend-redis-staging')
    $running = @(docker ps --format '{{.Names}}')
    $present = @($names | Where-Object { $running -contains $_ })
    if ($present.Count -gt 0) {
        docker stats --no-stream --format "table {{.Name}}`t{{.CPUPerc}}`t{{.MemUsage}}" @present
    }
    else {
        Write-Host "  (no staging containers running)"
    }
}
catch {
    Write-Warning "docker stats unavailable: $($_.Exception.Message)"
}

# ── 4. Database row summary ─────────────────────────────────
Write-Host ""
Write-Host "== database (intelliattend_school_staging) ==" -ForegroundColor Cyan
$dbUser = Get-EnvValue 'POSTGRES_USER' 'intelliattend'
$dbName = Get-EnvValue 'POSTGRES_DB' 'intelliattend_school_staging'
$dbUp = $false
try {
    $ps = @(docker ps --format '{{.Names}}')
    $dbUp = $ps -contains 'intelliattend-db-staging'
}
catch { $dbUp = $false }

if ($dbUp) {
    try {
        $t = docker exec intelliattend-db-staging psql -U $dbUser -d $dbName -tA -c "SELECT count(*) FROM information_schema.tables WHERE table_schema='public';"
        Write-Host "  public tables : $($t.Trim())"
        $u = docker exec intelliattend-db-staging psql -U $dbUser -d $dbName -tA -c "SELECT count(*) FROM users;"
        Write-Host "  users         : $($u.Trim())"
        $c = docker exec intelliattend-db-staging psql -U $dbUser -d $dbName -tA -c "SELECT current_database() || ' / ' || version();"
        Write-Host "  db / version  : $($c.Trim())"
    }
    catch {
        Write-Warning "psql queries failed: $($_.Exception.Message)"
    }
}
else {
    Write-Host "  (db container not running)"
}

Write-Host ""
if ($apiHealthy) {
    Write-Host "RESULT: staging API HEALTHY" -ForegroundColor Green
    exit 0
}
else {
    Write-Host "RESULT: staging API NOT HEALTHY" -ForegroundColor Red
    exit 1
}
