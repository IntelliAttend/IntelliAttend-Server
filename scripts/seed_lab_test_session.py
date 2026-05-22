"""
Seed a dedicated lab test session for v7.0 Binary QR Protocol validation.
Session ID: sess_lab_test_001
Status: active
"""

import asyncio
import base64
import hashlib
import hmac
import os
import sys
import time

# Add backend to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend")))

from app.core.firebase import db
from app.core.redis import get_redis

async def seed_lab_session():
    session_id = "sess_lab_test_001"
    # Known secret components
    half1_b64 = "dGhpcyBpcyBhIHRlc3QgaGFsZg" # "this is a test half"
    hw_id = "TEST_BOARD_123"
    
    # Derive full secret (matches TOTPValidator.derive_full_secret)
    half1_raw = half1_b64
    half2 = hmac.new(
        hw_id.encode("utf-8"),
        half1_raw.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()[:16]
    full_secret = half1_raw + half2
    
    # Compute v7 sid_hash
    sid_hash = hashlib.sha256(session_id.encode("utf-8")).digest()[:6]
    sid_hash_hex = sid_hash.hex()
    
    print(f"--- Seeding Lab Test Session: {session_id} ---")
    print(f"Secret: {full_secret}")
    print(f"SID Hash: {sid_hash_hex}")

    # 1. Firestore Injection
    session_data = {
        "session_id": session_id,
        "subject_id": "LAB_TEST_101",
        "subject_name": "Lab Hardware Test",
        "faculty_name": "System Debugger",
        "room_id": "LAB_001",
        "status": "active",
        "section_id": "TEST_SECTION",
        "department": "Engineering",
        "session_secret": full_secret,
        "server_time": int(time.time() * 1000),
        "geofence": {
            "lat": 17.3850,
            "lng": 78.4867,
            "radius_meters": 5000, # Large radius for remote testing
        }
    }
    await db.collection("sessions").document(session_id).set(session_data)
    print("✅ Firestore session record created.")

    # 2. Redis Injection
    redis = await get_redis()
    
    # Session metadata
    session_key = f"session:{session_id}"
    await redis.hset(session_key, mapping={
        "session_secret_half1": half1_b64,
        "hardware_id": hw_id,
        "status": "active"
    })
    
    # v7 Reverse Index
    await redis.set(f"v7:sid_hash:{sid_hash_hex}", session_id, ex=86400)
    print("✅ Redis keys injected (TTL 24h).")
    
    print("\n🚀 Ready for Lab Hardware Test.")
    print(f"SmartBoard Simulator config: session_id={session_id}, secret={full_secret}")

if __name__ == "__main__":
    asyncio.run(seed_lab_session())
