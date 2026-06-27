#!/usr/bin/env bash
set -euo pipefail

# =============================================================================
# IntelliAttend PostgreSQL Restore Script
# Restores a backup file created by pg_backup.sh.
#
# Usage:
#   ./scripts/pg_restore.sh backups/intelliattend_20250101_020000.sql.gz
#   DATABASE_URL="postgresql://u:p@host:5432/db" ./scripts/pg_restore.sh <file>
#
# WARNING: This will DROP existing tables and recreate from backup.
# =============================================================================

if [[ $# -lt 1 ]]; then
    echo "Usage: $0 <backup-file.sql.gz>"
    echo "Example: $0 backups/intelliattend_20250101_020000.sql.gz"
    exit 1
fi

BACKUP_FILE="$1"

if [[ ! -f "$BACKUP_FILE" ]]; then
    echo "ERROR: Backup file not found: $BACKUP_FILE"
    exit 1
fi

# Validate gzip
if ! gzip -t "$BACKUP_FILE" 2>/dev/null; then
    echo "ERROR: Backup file is corrupted: $BACKUP_FILE"
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$(dirname "$SCRIPT_DIR")"
ENV_FILE="${BACKEND_DIR}/.env"

# Resolve DATABASE_URL
if [[ -z "${DATABASE_URL:-}" && -f "$ENV_FILE" ]]; then
    DATABASE_URL=$(grep -E '^DATABASE_URL=' "$ENV_FILE" | sed 's/^DATABASE_URL=//' | sed 's/^"//;s/"$//' | tr -d "'")
fi

if [[ -z "${DATABASE_URL:-}" ]]; then
    echo "ERROR: DATABASE_URL not set and not found in $ENV_FILE"
    exit 1
fi

PG_URL="${DATABASE_URL/+asyncpg/}"

SIZE=$(du -h "$BACKUP_FILE" | cut -f1)
echo "Restoring from: $BACKUP_FILE ($SIZE)"
echo "Target: $PG_URL"
echo "WARNING: Existing tables will be dropped and recreated."
read -rp "Continue? (y/N): " CONFIRM
if [[ "$CONFIRM" != "y" && "$CONFIRM" != "Y" ]]; then
    echo "Restore cancelled."
    exit 0
fi

gunzip -c "$BACKUP_FILE" | psql "$PG_URL"
echo "Restore complete."
