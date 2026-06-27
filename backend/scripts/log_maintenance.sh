#!/usr/bin/env bash
set -euo pipefail

# =============================================================================
# IntelliAttend Log Maintenance Script
# Archives, compresses, and rotates log files.
#
# Usage:
#   ./scripts/log_maintenance.sh          # archive + rotate all logs
#   ./scripts/log_maintenance.sh --dry-run  # preview only
# =============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$(dirname "$SCRIPT_DIR")"
LOG_DIR="${BACKEND_DIR}/logs"
ARCHIVE_DIR="${LOG_DIR}/archive"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
DRY_RUN="${1:-}"

mkdir -p "$ARCHIVE_DIR"

archive_file() {
    local file="$1"
    local name="$2"
    local compressed="${ARCHIVE_DIR}/${name}_${TIMESTAMP}.gz"

    if [[ ! -f "$file" ]]; then
        echo "  Skipping $file — does not exist"
        return
    fi

    local size
    size=$(du -h "$file" | cut -f1)
    echo "  Archiving $name ($size) → $compressed"

    if [[ "$DRY_RUN" == "--dry-run" ]]; then
        return
    fi

    gzip -c "$file" > "$compressed"
    : > "$file"
    echo "    Truncated $file"
}

echo "=== Log Maintenance [${TIMESTAMP}] ==="

# 1. Archive app.log if non-empty
if [[ -s "${LOG_DIR}/app.log" ]]; then
    archive_file "${LOG_DIR}/app.log" "app"
else
    echo "  app.log is empty, skipping"
fi

# 2. Archive watchdog.log if non-empty
if [[ -s "${LOG_DIR}/watchdog.log" ]]; then
    archive_file "${LOG_DIR}/watchdog.log" "watchdog"
else
    echo "  watchdog.log is empty, skipping"
fi

# 3. Clean up archives older than 30 days
OLD_ARCHIVES=$(find "$ARCHIVE_DIR" -name '*.gz' -type f -mtime +30 2>/dev/null | wc -l)
if [[ "$OLD_ARCHIVES" -gt 0 ]]; then
    echo "  Removing ${OLD_ARCHIVES} archive(s) older than 30 days..."
    if [[ "$DRY_RUN" != "--dry-run" ]]; then
        find "$ARCHIVE_DIR" -name '*.gz' -type f -mtime +30 -delete
    fi
fi

echo "=== Done ==="
