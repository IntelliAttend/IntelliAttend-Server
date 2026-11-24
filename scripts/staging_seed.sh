#!/usr/bin/env bash
# Seed the STAGING database so it resembles a real school (never an empty one).
#
# Empty staging = useless staging: you cannot test attendance flows, timetables,
# or dashboards against zero data. Run this once after the first staging deploy
# and whenever the staging schema is reset.
#
# Run INSIDE the staging container (from repo root, on the staging host):
#
#   export COMPOSE_PROJECT_NAME=intelliattend-staging
#   bash scripts/staging_seed.sh
#
# Runs against backend/.env.staging ONLY — never production credentials.
#
# Adjust DEFAULT_CHAIN if you prefer a different dataset; each script is
# idempotent-ish (re-runs skip existing rows), failures are reported but do
# not abort later steps so you see the full picture.

set -uo pipefail

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.staging.yml}"
export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-intelliattend-staging}"

# Order matters: roles → sections → slots → timetable → attendance.
DEFAULT_CHAIN="
seed_roles.py
seed_cse_aiml_sections_bcde.py
seed_slot_definitions.py
seed_cse_aiml_timetable.py
seed_attendance_week1.py
"
CHAIN="${SEED_SCRIPTS:-$DEFAULT_CHAIN}"

failed=0
for script in $CHAIN; do
  echo "──▶ running scripts/$script"
  if docker compose -f "$COMPOSE_FILE" run --rm api-staging python "scripts/$script"; then
    echo "    ✅ $script"
  else
    echo "    ❌ $script failed (continuing — may already be seeded)"
    failed=$((failed + 1))
  fi
done

echo
if [ "$failed" -eq 0 ]; then
  echo "SEED COMPLETE — staging now has a usable dataset."
else
  echo "SEED FINISHED WITH $failed FAILURE(S) — inspect output above."
  echo "If failures are 'already exists', staging is fine."
fi
