#!/bin/bash
set -e

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

echo "=== IntelliAttend Server — Docker Startup ==="

# [1/4] Start TCP proxy for PostgreSQL (bypasses pyenv network bug on macOS)
echo "[1/4] Ensuring PostgreSQL proxy on localhost:15433..."
if lsof -ti :15433 -sTCP:LISTEN 2>/dev/null | xargs -r ps -p 2>/dev/null | grep -q Python; then
    echo "  ✅ Proxy already running"
else
    lsof -ti :15433 -sTCP:LISTEN 2>/dev/null | xargs kill -9 2>/dev/null || true
    /usr/bin/python3 /tmp/pg_proxy.py &
    sleep 1
    if lsof -i :15433 -sTCP:LISTEN 2>/dev/null | grep -q Python; then
        echo "  ✅ Proxy started: localhost:15433 → 192.168.0.11:5432"
    else
        echo "  ❌ Failed to start proxy"
        exit 1
    fi
fi

# [2/4] Ensure Docker is running
echo "[2/4] Ensuring Docker is running..."
if ! docker info --format '{{.ServerVersion}}' 2>/dev/null; then
    echo "  Starting Docker Desktop..."
    open -a Docker
    for i in $(seq 1 30); do
        sleep 2
        if docker info --format '{{.ServerVersion}}' 2>/dev/null; then
            echo "  ✅ Docker ready"
            break
        fi
    done
else
    echo "  ✅ Docker already running"
fi

# [3/4] Start services
echo "[3/4] Starting Docker services..."
docker compose up -d 2>&1

# [4/4] Verify
echo "[4/4] Verifying server health..."
sleep 3
if curl -sf http://localhost:8000/api/v1/health > /dev/null 2>&1; then
    echo "✅ Server is running at http://localhost:8000"
    echo "   API docs: http://localhost:8000/docs"
else
    echo "⚠️  Server may still be starting. Check: docker compose logs titan-backend"
fi
