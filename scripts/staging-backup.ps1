<#
.SYNOPSIS
  Logical backup of the LOCAL staging database (pg_dump -Fc).

.DESCRIPTION
  Runs pg_dump inside the staging container, copies the file to the host
  via docker cp (byte-safe - PowerShell redirection would corrupt binary),
  removes the temp file. Output: D:\IntelliAttend-Staging-Backups\
  intelliattend-staging-<timestamp>.dump by default.

.EXAMPLE
  scripts\staging-backup.ps1
  scripts\staging-backup.ps1 -Destination E:\backups
#>
[CmdletBinding()]
param(
    [string]$Destination = 'D:\IntelliAttend-Staging-Backups'
)

$ErrorActionPreference = 'Stop'

$Root     = Split-Path -Parent $PSScriptRoot
$EnvFile  = Join-Path $Root 'backend\.env.staging'

if (-not (Test-Path -LiteralPath $EnvFile)) {
    throw "backend/.env.staging missing - run scripts\staging-setup.ps1 first."
}

function Get-EnvValue {
    param([string]$Name, [string]$Default)
    $m = Select-String -Path $script:EnvFile -Pattern "^$Name=(.*)$" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($m) { return $m.Matches[0].Groups[1].Value.Trim() }
    return $Default
}

$dbUser = Get-EnvValue 'POSTGRES_USER' 'intelliattend'
$dbName = Get-EnvValue 'POSTGRES_DB' 'intelliattend_school_staging'

$running = @(docker ps --format '{{.Names}}')
if ($running -notcontains 'intelliattend-db-staging') {
    throw "Container intelliattend-db-staging is not running - start the stack first."
}

if (-not (Test-Path -LiteralPath $Destination)) {
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
}

$stamp   = Get-Date -Format 'yyyyMMdd-HHmmss'
$remote  = "/tmp/staging-$stamp.dump"
$local   = Join-Path $Destination "intelliattend-staging-$stamp.dump"

Write-Host "pg_dump -Fc $dbName -> $local" -ForegroundColor Cyan

docker exec intelliattend-db-staging pg_dump -U $dbUser -d $dbName -Fc -f $remote
if ($LASTEXITCODE -ne 0) { throw "pg_dump failed (exit $LASTEXITCODE)" }

docker cp "intelliattend-db-staging`:$remote" $local
if ($LASTEXITCODE -ne 0) { throw "docker cp failed (exit $LASTEXITCODE)" }

docker exec intelliattend-db-staging rm -f $remote

if (-not (Test-Path -LiteralPath $local)) { throw "Backup file missing after docker cp: $local" }
$size = [math]::Round((Get-Item -LiteralPath $local).Length / 1MB, 2)
Write-Host "OK: $local ($size MB)" -ForegroundColor Green
Write-Host "Restore anywhere with: pg_restore -U <user> -d <db> --no-owner --no-privileges <file>"
exit 0
