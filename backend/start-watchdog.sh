#!/bin/bash
# Watchdog script to keep the IntelliAttend backend running
# Usage: ./start-watchdog.sh

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
LOG_FILE="$DIR/logs/watchdog.log"

mkdir -p "$DIR/logs"

echo "[$(date)] 🛡️  Starting IntelliAttend Watchdog" >> "$LOG_FILE"

while true; do
    # Start the server
    echo "[$(date)] 🚀 Starting backend..." >> "$LOG_FILE"
    bash "$DIR/start.sh" >> "$LOG_FILE" 2>&1
    
    EXIT_CODE=$?
    echo "[$(date)] ⚠️  Backend exited with code $EXIT_CODE. Restarting in 3 seconds..." >> "$LOG_FILE"
    sleep 3
done
