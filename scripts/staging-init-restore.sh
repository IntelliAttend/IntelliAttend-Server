#!/bin/sh
# staging-init-restore.sh — first-boot restore of the production snapshot
#
# Mounted into /docker-entrypoint-initdb.d by docker-compose.staging.yml.
# Runs ONLY when the data volume is empty (fresh `up` or after reseed).
#
# POSIX sh on purpose: postgres:16-alpine ships busybox sh, NO bash.
# The entrypoint executes this file directly (Windows-mounted files can
# appear executable), so the shebang must resolve inside the container.
#
# `|| true` mirrors backup/init-db.sh: pg_restore reports non-fatal errors
# (objects that already exist, extension ownership) without failing boot.

set -e

DUMP=/docker-entrypoint-initdb.d/01-restore.dump

if [ -f "$DUMP" ]; then
    echo "staging-init-restore: restoring $DUMP into ${POSTGRES_DB}"
    pg_restore --no-owner --no-privileges \
        --username "${POSTGRES_USER}" \
        --dbname "${POSTGRES_DB}" \
        "$DUMP" || true
    echo "staging-init-restore: restore finished"
else
    echo "staging-init-restore: no dump found, starting empty"
fi
