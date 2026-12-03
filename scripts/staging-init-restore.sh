#!/bin/sh
# staging-init-restore.sh — first boot of an empty staging volume.
#
# There is intentionally NO production snapshot to restore. Staging starts
# empty; run scripts/staging-migrate.ps1 to apply migrations, then seed only
# synthetic data. Real production rows never land on staging or local machines.
#
# POSIX sh on purpose: postgres:16-alpine ships busybox sh, NO bash.
set -e

echo "staging-init-restore: starting with an EMPTY database (no production dump)"
