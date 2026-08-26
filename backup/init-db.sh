#!/bin/bash
# PostgreSQL initialization script
# This script restores the database dump from the remote server

set -e

echo "=== Restoring PostgreSQL database from dump ==="

# Check if the dump file exists
if [ -f "/docker-entrypoint-initdb.d/01-restore.dump" ]; then
    echo "Found dump file, restoring..."
    
    # Restore the dump (database already exists from POSTGRES_DB env var)
    pg_restore --no-owner --no-privileges --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" /docker-entrypoint-initdb.d/01-restore.dump || true
    
    echo "=== Database restore completed ==="
else
    echo "No dump file found, skipping restore"
fi
