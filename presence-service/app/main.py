from fastapi import FastAPI, status
from datetime import datetime, UTC
import psutil
import os

app = FastAPI(
    title="IntelliAttend Presence Service",
    version="0.1.0"
)

@app.get("/health/live")
def liveness_check():
    return {"status": "alive", "timestamp": datetime.now(UTC).isoformat()}

@app.get("/health/ready")
def readiness_check():
    return {"status": "ready", "timestamp": datetime.now(UTC).isoformat()}

@app.get("/")
def root():
    return {
        "service": "IntelliAttend Presence Service",
        "status": "operational",
        "version": "0.1.0"
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8001, reload=True)
