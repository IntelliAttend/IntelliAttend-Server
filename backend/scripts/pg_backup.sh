#!/usr/bin/env bash
set -euo pipefail

# =============================================================================
# IntelliAttend PostgreSQL Backup Script
# Creates timestamped, gzipped dumps with 7-day retention.
#
# Usage:
#   ./scripts/pg_backup.sh                          # uses DATABASE_URL from .env
#   DATABASE_URL="postgresql://u:p@host:5432/db" ./scripts/pg_backup.sh
#
# Schedule (crontab):
#   0 2 * * * /path/to/IntelliAttend-Server/backend/scripts/pg_backup.sh
# =============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$(dirname "$SCRIPT_DIR")"
BACKUP_DIR="${BACKEND_DIR}/backups"
ENV_FILE="${BACKEND_DIR}/.env"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
RETENTION_DAYS=7

mkdir -p "$BACKUP_DIR"

# Resolve DATABASE_URL
if [[ -z "${DATABASE_URL:-}" && -f "$ENV_FILE" ]]; then
    DATABASE_URL=$(grep -E '^DATABASE_URL=' "$ENV_FILE" | sed 's/^DATABASE_URL=//' | sed 's/^"//;s/"$//' | tr -d "'")
fi

if [[ -z "${DATABASE_URL:-}" ]]; then
    echo "ERROR: DATABASE_URL not set and not found in $ENV_FILE"
    exit 1
fi

# Convert asyncpg URL to pg_dump-compatible URL
PG_URL="${DATABASE_URL/+asyncpg/}"

DUMP_FILE="${BACKUP_DIR}/intelliattend_${TIMESTAMP}.sql.gz"

echo "Backing up PostgreSQL to: $DUMP_FILE"
echo "Database URL: $PG_URL"

pg_dump --clean --if-exists --no-owner --no-privileges "$PG_URL" | gzip > "$DUMP_FILE"

# Verify backup
if gzip -t "$DUMP_FILE" 2>/dev/null; then
    SIZE=$(du -h "$DUMP_FILE" | cut -f1)
    echo "Backup complete: $DUMP_FILE ($SIZE)"
else
    echo "ERROR: Backup file is corrupted"
    rm -f "$DUMP_FILE"
    exit 1
fi

# 7-day retention: remove files older than RETENTION_DAYS
find "$BACKUP_DIR" -name 'intelliattend_*.sql.gz' -type f -mtime "+${RETENTION_DAYS}" -delete
echo "Cleaned up backups older than ${RETENTION_DAYS} days"

echo "Done"
