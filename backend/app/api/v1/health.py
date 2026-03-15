"""
Health Check API
Simple endpoint to verify backend is running
"""

import os

from fastapi import APIRouter

router = APIRouter()


@router.get("/health")
def health_check():
    """Health check endpoint"""
    return {
        "status": "ok",
        "service": "IntelliAttend Backend",
        "env": os.getenv("ENV", "development"),
        "device_binding": os.getenv("ENFORCE_DEVICE_BINDING", "LOG_ONLY"),
        "version": "1.0.0",
    }


@router.get("/")
def root():
    """Root endpoint"""
    return {"message": "IntelliAttend API is running", "docs": "/docs", "health": "/health"}
