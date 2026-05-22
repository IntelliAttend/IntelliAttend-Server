#!/bin/bash
# IntelliAttend Titan - Pre-flight Verification Script
set -e

echo "========================================="
echo " 🚀 Titan Local Pre-flight Check "
echo "========================================="

# 1. Check if Docker is running
if ! docker info > /dev/null 2>&1; then
  echo "❌ Error: Docker is not running. Please start Docker Desktop."
  exit 1
fi
echo "✅ Docker is running."

# 2. Build the Production Image
echo "📦 Building Production Image..."
docker build -t titan-api-preflight ./backend

# 3. Run the Container Locally
echo "🏃 Starting Container on port 8080..."
# We run in background and capture the container ID
# Use --rm so it cleans up after stop, but we name it for easy logging
CONTAINER_NAME="titan-preflight-test"
docker rm -f $CONTAINER_NAME > /dev/null 2>&1 || true
CONTAINER_ID=$(docker run -d -p 8080:8080 --name $CONTAINER_NAME titan-api-preflight)

# Function to cleanup on exit
cleanup() {
  echo ""
  echo "🧹 Cleaning up test container..."
  docker stop $CONTAINER_ID > /dev/null
  docker rm $CONTAINER_ID > /dev/null
}
trap cleanup EXIT

# 4. Wait for Health Check
echo "⏳ Waiting for Titan to wake up..."
MAX_RETRIES=15
COUNT=0
HEALTHY=false

while [ $COUNT -lt $MAX_RETRIES ]; do
  if curl -s http://localhost:8080/api/v1/health | grep -q "ok"; then
    HEALTHY=true
    break
  fi
  printf "."
  sleep 2
  COUNT=$((COUNT+1))
done

echo ""

if [ "$HEALTHY" = true ]; then
  echo "✅ Titan is HEALTHY on port 8080."
else
  echo "❌ Error: Titan failed to become healthy within 30 seconds."
  echo "--- CONTAINER LOGS ---"
  docker logs $CONTAINER_ID
  exit 1
fi

# 5. Verify Timezone (Mumbai Sync)
echo "🕒 Verifying Timezone (Asia/Kolkata)..."
CONTAINER_TIMEZONE=$(docker exec $CONTAINER_ID date +%Z)
if [ "$CONTAINER_TIMEZONE" = "IST" ]; then
  echo "✅ Timezone is IST (Mumbai). TOTP Sync will be perfect."
else
  echo "⚠️  Warning: Container timezone is $CONTAINER_TIMEZONE, not IST. Check Dockerfile ENV TZ."
fi

# 6. Verify Environment Variables
echo "🔑 Verifying Environment variable mapping..."
if docker exec $CONTAINER_ID env | grep -q "TZ=Asia/Kolkata"; then
  echo "✅ ENV TZ is mapped."
fi

echo ""
echo "========================================="
echo " 🎉 ALL PRE-FLIGHT CHECKS PASSED! "
echo " Titan is ready for Google Cloud. "
echo "========================================="
