#!/bin/bash
set -e

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

echo "=== IntelliAttend Server — Docker Startup ==="

# ──────────────────────────────────────────────
# [1/4] SSH Tunnel to Remote PostgreSQL
# ──────────────────────────────────────────────
echo "[1/4] Ensuring SSH tunnel to remote DB on localhost:15433..."

TUNNEL_HOST="192.168.0.11"
TUNNEL_USER="anji"
TUNNEL_PORT="15433"
TUNNEL_ID="SSH tunnel ${TUNNEL_HOST}:5432 → localhost:${TUNNEL_PORT}"

# Check if tunnel is already alive
if lsof -ti :"${TUNNEL_PORT}" -sTCP:LISTEN 2>/dev/null | xargs -r ps -p 2>/dev/null | grep -q ssh; then
    echo "  ✅ ${TUNNEL_ID} — already running"
else
    echo "  Establishing ${TUNNEL_ID}..."
    lsof -ti :"${TUNNEL_PORT}" 2>/dev/null | xargs kill -9 2>/dev/null || true
    ssh -o BatchMode=yes -o StrictHostKeyChecking=accept-new \
        -o ExitOnForwardFailure=yes \
        -L "${TUNNEL_PORT}:localhost:5432" \
        -fN "${TUNNEL_USER}@${TUNNEL_HOST}" 2>&1
    sleep 2
    if lsof -ti :"${TUNNEL_PORT}" -sTCP:LISTEN 2>/dev/null | xargs -r ps -p 2>/dev/null | grep -q ssh; then
        echo "  ✅ ${TUNNEL_ID} — established"
    else
        echo "  ❌ Failed to establish ${TUNNEL_ID}"
        echo "     Run manually: ssh -L ${TUNNEL_PORT}:localhost:5432 ${TUNNEL_USER}@${TUNNEL_HOST}"
        exit 1
    fi
fi

# ──────────────────────────────────────────────
# [2/4] Ensure Docker Desktop is running
# ──────────────────────────────────────────────
echo "[2/4] Ensuring Docker is running..."
if docker info --format '{{.ServerVersion}}' 2>/dev/null; then
    echo "  ✅ Docker already running"
else
    echo "  Starting Docker Desktop..."
    open -a Docker
    DOCKER_READY=false
    for i in $(seq 1 30); do
        sleep 2
        if docker info --format '{{.ServerVersion}}' 2>/dev/null; then
            DOCKER_READY=true
            echo "  ✅ Docker ready (version $(docker info --format '{{.ServerVersion}}'))"
            break
        fi
        printf "."
    done
    echo ""
    if [ "$DOCKER_READY" != "true" ]; then
        echo "  ❌ Docker Desktop did not start within 60s"
        echo "     Please start Docker Desktop manually and re-run this script."
        exit 1
    fi
fi

# ──────────────────────────────────────────────
# [3/4] Start Docker Compose services
# ──────────────────────────────────────────────
echo "[3/4] Starting Docker services..."
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.yml}"
docker compose -f "$COMPOSE_FILE" up -d --remove-orphans 2>&1

# ──────────────────────────────────────────────
# [4/4] Health check with retries
# ──────────────────────────────────────────────
echo "[4/4] Verifying server health..."
HEALTHY=false
for i in $(seq 1 15); do
    if curl -sf http://localhost:8000/api/v1/health > /dev/null 2>&1; then
        HEALTHY=true
        break
    fi
    sleep 2
done

if [ "$HEALTHY" = "true" ]; then
    echo "✅ Server is running at http://localhost:8000"
    echo "   API docs: http://localhost:8000/docs"
    if [ -n "${CADDY_DOMAIN:-}" ]; then
        echo "   HTTPS: https://$CADDY_DOMAIN"
    fi
else
    echo "⚠️  Server health check failed. Check logs:"
    echo "   docker compose logs titan-backend"
    exit 1
fi
