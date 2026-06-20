#!/bin/bash
set -euo pipefail

# IntelliAttend Firestore Backup
# Requires: gcloud authenticated with a service account that has
#   datastore.importExport and storage.objectAdmin roles
#
# Service account key: place at $SA_KEY_PATH and activate with:
#   gcloud auth activate-service-account --key-file=$SA_KEY_PATH

BACKUP_BUCKET="${FIRESTORE_BACKUP_BUCKET:-gs://intelliattend-firestore-backups}"
PROJECT_ID="${FIREBASE_PROJECT_ID:-intelliattend-a2564}"
SA_KEY_PATH="/home/anji/.gcp/firestore-backup-sa.json"
DATE=$(date +%F-%H%M)

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }

# Activate service account if key exists
if [ -f "$SA_KEY_PATH" ]; then
    gcloud auth activate-service-account --key-file="$SA_KEY_PATH" --quiet
    log "Service account activated from $SA_KEY_PATH"
else
    log "WARNING: No service account key at $SA_KEY_PATH"
    log "Create one at https://console.cloud.google.com/iam-admin/serviceaccounts"
    log "Roles needed: Cloud Datastore Import Export Admin + Storage Object Admin"
    log "Place the key at $SA_KEY_PATH"
    exit 1
fi

log "Starting Firestore export to $BACKUP_BUCKET/$DATE/ ..."
gcloud firestore export "$BACKUP_BUCKET/$DATE/" --project="$PROJECT_ID" --quiet
log "Export complete: $BACKUP_BUCKET/$DATE/"

# Clean up exports older than 30 days
log "Cleaning up exports older than 30 days..."
gsutil ls "$BACKUP_BUCKET/" 2>/dev/null | while read -r path; do
    timestamp=$(echo "$path" | grep -oP '\d{4}-\d{2}-\d{2}')
    if [ -n "$timestamp" ] && [ "$(date -d "$timestamp" +%s 2>/dev/null)" -lt "$(date -d '30 days ago' +%s)" ]; then
        gsutil -m rm -r "$path" 2>/dev/null && log "Removed old backup: $path"
    fi
done

log "Backup complete!"
