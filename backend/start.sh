#!/bin/bash
set -e

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
cd "$DIR"

echo "========================================="
echo " IntelliAttend-Server Pre-flight Checks  "
echo "========================================="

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

echo "[3/3] All checks passed! Starting Server..."
exec python -m uvicorn main:app --host 0.0.0.0 --port 8000 --reload
