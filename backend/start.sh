#!/bin/bash
set -e

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
cd "$DIR"

echo "========================================="
echo " IntelliAttend-Server Pre-flight Checks  "
echo "========================================="

# [0/3] Port Cleanup (v5.3 Dev UX Improvement)
PORT=8000
echo "🔍 Checking if port $PORT is occupied..."
if lsof -i :$PORT -t >/dev/null ; then
    echo "⚠️  Port $PORT is already in use. Cleaning up stale processes..."
    kill -9 $(lsof -t -i:$PORT) 2>/dev/null || true
    sleep 1
    echo "✅ Port $PORT cleared."
else
    echo "✅ Port $PORT is available."
fi

echo "[1/3] Checking environment configuration..."
if [ ! -f .env ]; then
  echo "⚠️  Warning: .env file not found at $DIR/.env. Will rely on environment variables."
else
  echo "✅ .env file found."
fi

echo "🔄 Activating virtual environment..."
if [ -d "venv" ]; then
  source venv/bin/activate
  echo "✅ Virtual environment activated."
else
  echo "⚠️  Warning: venv directory not found. Using global python environment."
fi

echo "[2.5/3] Verifying Redis Connectvity..."
if command -v redis-cli &> /dev/null; then
  if redis-cli ping | grep -q PONG; then
    echo "✅ Redis is running and reachable."
  else
    echo "❌ Redis is NOT running! Please start redis-server."
    exit 1
  fi
else
  echo "⚠️  Warning: redis-cli not found. Skipping Redis check."
fi

echo "[2/3] Verifying Database Connectvity (Firestore)..."

python - << 'EOF'
import sys
import asyncio
import logging

# Suppress debug logs for a cleaner startup check
logging.getLogger("app.core.firebase").setLevel(logging.ERROR)

try:
    from app.core.firebase import db
except ImportError as e:
    print(f"❌ Initialization failed. Could not import application modules: {e}")
    sys.exit(1)

async def check_db():
    try:
        # Try to retrieve one collection to test the connection.
        collections = db.collections()
        async for _ in collections:
            break
        print("✅ Successfully connected to Cloud Firestore.")
    except Exception as e:
        print(f"❌ Failed to connect to Firestore! Error: {e}")
        sys.exit(1)

if __name__ == "__main__":
    asyncio.run(check_db())
EOF

# [3/3] All checks passed! Starting Server...
# v5.3 Scaling Strategy:
# 1. Enable gRPC fork support (Critical for Gunicorn + Firestore)
export GRPC_ENABLE_FORK_SUPPORT=1

# 2. Production-ready: Gunicorn with Uvicorn workers.
# 3. Scaling factor: 1 worker (queue-based architecture: CommitQueue, AuditWorker, BoardWorker
#    all use blocking BRPOP on Redis, so multiple workers would duplicate/contend)
exec python -m gunicorn main:app -w 1 -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:8000 --timeout 120 --backlog 2048
