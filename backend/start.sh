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
if lsof -Pi :$PORT -sTCP:LISTEN -t >/dev/null ; then
    echo "⚠️  Port $PORT is already in use. Cleaning up stale processes..."
    lsof -ti :$PORT | xargs kill -9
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

echo "[2.5/3] Verifying Redis Connectivity..."
if command -v redis-cli &> /dev/null; then
  if redis-cli ping | grep -q PONG; then
    echo "✅ Redis is running and reachable."
  else
    echo "⚠️  Redis is not running. App will start without Redis cache (degraded mode)."
  fi
else
  echo "⚠️  Warning: redis-cli not found. Skipping Redis check."
fi

echo "[2/3] Starting IntelliAttend Server..."
echo "  Database: PostgreSQL"
echo "  Firebase: Auth only (Firestore not used)"

python -m gunicorn main:app -w 1 -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:8000 --reload
