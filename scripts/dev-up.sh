#!/usr/bin/env bash
# Bring up the local IntelliAttend dev stack (API + local Postgres).
#
#   ./scripts/dev-up.sh          # start / rebuild
#   ./scripts/dev-up.sh --migrate  # also run alembic migrations
#   ./scripts/dev-up.sh --down     # stop everything
#
set -euo pipefail

COMPOSE="docker compose -f docker-compose.dev.yml"
cd "$(dirname "$0")/.."

if [[ ! -f .env.dev ]]; then
  echo "No .env.dev found — creating from template. Review it before first run."
  cp .env.dev.example .env.dev
fi

case "${1:-up}" in
  --down)
    $COMPOSE --env-file .env.dev down
    exit 0
    ;;
  --migrate)
    $COMPOSE --env-file .env.dev up -d --build db-dev
    sleep 3
    $COMPOSE --env-file .env.dev run --rm api-dev alembic upgrade head
    echo "Migrations applied."
    exit 0
    ;;
  up)
    $COMPOSE --env-file .env.dev up -d --build
    echo "Waiting for API health..."
    for i in $(seq 1 30); do
      if curl -sf http://localhost:8001/api/v1/health > /dev/null; then
        echo "Dev API healthy at http://localhost:8001"
        echo "Next: ./scripts/dev-up.sh --migrate   (first run only)"
        exit 0
      fi
      sleep 2
    done
    echo "API did not become healthy — check: docker logs intelliattend-api-dev"
    exit 1
    ;;
  *)
    echo "Usage: $0 [--migrate|--down]"
    exit 64
    ;;
esac
