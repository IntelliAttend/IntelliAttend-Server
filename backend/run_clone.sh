#!/bin/bash
# Run the API against the production data clone instead of the default dev DB.
# Loads normal settings from backend/.env, then applies the DATABASE_URL
# override from backend/.env.clone (git-ignored). Nothing here touches the
# existing `intelliattend_school` database.
set -e
DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
cd "$DIR"

source venv/bin/activate

if [ ! -f .env.clone ]; then
  echo "missing backend/.env.clone — see backup/clones/intelliattend_prod_20261121/" >&2
  exit 1
fi
set -a
# shellcheck disable=SC1091
. ./.env.clone
set +a

echo "Starting IntelliAttend API against CLONE database: ${DATABASE_URL}"
exec python -m uvicorn main:app --host 0.0.0.0 --port "${PORT:-8000}" --reload
