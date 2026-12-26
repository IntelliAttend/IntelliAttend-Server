#!/usr/bin/env bash
set -euo pipefail

# =============================================================================
# IntelliAttend PostgreSQL Backup Script
# Creates timestamped, gzipped dumps with configurable retention.
#
# Usage:
#   ./scripts/pg_backup.sh                          # uses DATABASE_URL from .env
#   DATABASE_URL="postgresql://u:p@host:5432/db" ./scripts/pg_backup.sh
#   UPLOAD_TO_R2=true ./scripts/pg_backup.sh        # also upload to R2
#   BACKUP_WEBHOOK_URL=https://... ./scripts/pg_backup.sh  # status pings
#
# Schedule (crontab on host):
#   0 2 * * * /opt/intelliattend/backend/scripts/pg_backup.sh >> /var/log/pg_backup.log 2>&1
#
# Schedule (docker exec):
#   0 2 * * * docker exec intelliattend-titan-api-prod /app/scripts/pg_backup.sh
# =============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$(dirname "$SCRIPT_DIR")"
BACKUP_DIR="${BACKEND_DIR}/backups"
ENV_FILE="${BACKEND_DIR}/.env"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
RETENTION_DAYS="${RETENTION_DAYS:-7}"
if [[ -z "${UPLOAD_TO_R2:-}" && -f "$ENV_FILE" ]]; then
    UPLOAD_TO_R2=$(grep -E '^UPLOAD_TO_R2=' "$ENV_FILE" | sed 's/^UPLOAD_TO_R2=//' | tr -d '"' | tr -d "'")
fi
UPLOAD_TO_R2="${UPLOAD_TO_R2:-false}"
R2_BACKUP_PREFIX="${R2_BACKUP_PREFIX:-backups/prod}"
BACKUP_WEBHOOK_URL="${BACKUP_WEBHOOK_URL:-}"
LOG_FILE="${BACKUP_DIR}/backup_${TIMESTAMP}.log"

mkdir -p "$BACKUP_DIR"

# Logging function
log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" | tee -a "$LOG_FILE"
}

# Optional non-sensitive status ping (strict no-op when unset).
send_webhook() {
    local status="$1" detail="$2"
    [[ -z "$BACKUP_WEBHOOK_URL" ]] && return 0
    local payload
    payload=$(printf '{"service":"pg_backup","host":"%s","status":"%s","detail":"%s","file":"%s","size_bytes":"%s"}' \
        "$(hostname)" "$status" "$detail" "${DUMP_FILE:-}" "${FILE_SIZE:-0}")
    curl -fsS -X POST -H 'Content-Type: application/json' -d "$payload" "$BACKUP_WEBHOOK_URL" \
        >/dev/null 2>> "$LOG_FILE" || log "WARNING: backup webhook ping failed"
    return 0
}

fail() {
    log "ERROR: $1"
    send_webhook "failed" "$1"
    exit 1
}

trap 'fail "unexpected_error"' ERR

log "Starting PostgreSQL backup..."

# Check if pg_dump is available
if ! command -v pg_dump &> /dev/null; then
    fail "pg_dump_not_found"
fi

# Resolve DATABASE_URL
if [[ -z "${DATABASE_URL:-}" && -f "$ENV_FILE" ]]; then
    DATABASE_URL=$(grep -E '^DATABASE_URL=' "$ENV_FILE" | sed 's/^DATABASE_URL=//' | sed 's/^"//;s/"$//' | tr -d "'")
fi

if [[ -z "${DATABASE_URL:-}" ]]; then
    fail "database_url_missing"
fi

# The env uses container-only DNS; pg_dump runs on the host.
DATABASE_URL="${DATABASE_URL/host.docker.internal/127.0.0.1}"

# Convert asyncpg URL to pg_dump-compatible URL
PG_URL="${DATABASE_URL/+asyncpg/}"

DUMP_FILE="${BACKUP_DIR}/intelliattend_${TIMESTAMP}.sql.gz"

# Never log credentials — only the target database name.
log "Database target: ${PG_URL##*/} (local peer as postgres)"
log "Backup file: $DUMP_FILE"

# Create backup. FORCE RLS blocks pg_dump as the owner role, so use local
# postgres peer auth when available (sudo -n -u postgres); no password on argv.
DB_NAME="${PG_URL##*/}"
if sudo -n -u postgres true 2>/dev/null; then
    if ! sudo -n -u postgres pg_dump --clean --if-exists --no-owner --no-privileges "$DB_NAME" | gzip > "$DUMP_FILE"; then
        rm -f "$DUMP_FILE"
        fail "pg_dump_failed"
    fi
elif pg_dump --clean --if-exists --no-owner --no-privileges "$PG_URL" | gzip > "$DUMP_FILE"; then
    :
else
    rm -f "$DUMP_FILE"
    fail "pg_dump_failed"
fi
log "pg_dump completed successfully"

# Verify backup file exists and is not empty
if [[ ! -f "$DUMP_FILE" ]]; then
    fail "backup_file_missing"
fi

FILE_SIZE=$(stat -f%z "$DUMP_FILE" 2>/dev/null || stat -c%s "$DUMP_FILE" 2>/dev/null || echo "0")
if [[ "$FILE_SIZE" -eq 0 ]]; then
    rm -f "$DUMP_FILE"
    fail "backup_file_empty"
fi

# Verify gzip integrity
if gzip -t "$DUMP_FILE" 2>/dev/null; then
    SIZE=$(du -h "$DUMP_FILE" | cut -f1)
    log "Backup verified: $DUMP_FILE ($SIZE)"
else
    rm -f "$DUMP_FILE"
    fail "backup_corrupted"
fi

# Upload to R2 if enabled
if [[ "$UPLOAD_TO_R2" == "true" ]]; then
    log "Uploading backup to R2..."

    # Check for R2 credentials
    if [[ -f "$ENV_FILE" ]]; then
        R2_ACCOUNT_ID=$(grep -E '^R2_ACCOUNT_ID=' "$ENV_FILE" | sed 's/^R2_ACCOUNT_ID=//' | tr -d '"' | tr -d "'")
        R2_ACCESS_KEY_ID=$(grep -E '^R2_ACCESS_KEY_ID=' "$ENV_FILE" | sed 's/^R2_ACCESS_KEY_ID=//' | tr -d '"' | tr -d "'")
        R2_SECRET_ACCESS_KEY=$(grep -E '^R2_SECRET_ACCESS_KEY=' "$ENV_FILE" | sed 's/^R2_SECRET_ACCESS_KEY=//' | tr -d '"' | tr -d "'")
        R2_BUCKET_NAME=$(grep -E '^R2_BUCKET_NAME=' "$ENV_FILE" | sed 's/^R2_BUCKET_NAME=//' | tr -d '"' | tr -d "'")
    fi

    if [[ -n "${R2_ACCOUNT_ID:-}" && -n "${R2_ACCESS_KEY_ID:-}" && -n "${R2_SECRET_ACCESS_KEY:-}" && -n "${R2_BUCKET_NAME:-}" ]]; then
        export AWS_ACCESS_KEY_ID="$R2_ACCESS_KEY_ID"
        export AWS_SECRET_ACCESS_KEY="$R2_SECRET_ACCESS_KEY"
        if command -v aws &> /dev/null; then
            if ! aws s3 cp "$DUMP_FILE" "s3://${R2_BUCKET_NAME}/${R2_BACKUP_PREFIX}/intelliattend_${TIMESTAMP}.sql.gz" \
                --endpoint-url "https://${R2_ACCOUNT_ID}.r2.cloudflarestorage.com" \
                --region auto 2>> "$LOG_FILE"; then
                fail "r2_upload_failed"
            fi
            log "Backup uploaded to R2"
        elif command -v rclone &> /dev/null; then
            if ! rclone copy "$DUMP_FILE" "r2:${R2_BUCKET_NAME}/${R2_BACKUP_PREFIX}/" 2>> "$LOG_FILE"; then
                fail "r2_upload_failed"
            fi
            log "Backup uploaded to R2 via rclone"
        else
            fail "r2_cli_missing"
        fi
    else
        fail "r2_credentials_missing"
    fi
fi

# Retention: remove files older than RETENTION_DAYS
DELETED=$(find "$BACKUP_DIR" -name 'intelliattend_*.sql.gz' -type f -mtime "+${RETENTION_DAYS}" -delete -print | wc -l)
log "Cleaned up $DELETED backup(s) older than ${RETENTION_DAYS} days"

# Clean up old log files (keep 30 days)
find "$BACKUP_DIR" -name 'backup_*.log' -type f -mtime +30 -delete 2>/dev/null || true

log "Backup completed successfully"
send_webhook "ok" "backup_verified"
echo "Done"
