import asyncio
import base64
import hashlib
import hmac
import json
import os
import sys
import time
from datetime import datetime

import requests

# Add backend to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import settings
from app.core.firebase import db, initialize_firebase
from app.core.security import get_password_hash

API_BASE = "http://localhost:8000/api/v1"


async def setup_test_data():
    print("🌱 Setting up test data for attendance flow (Roll Number Centric)...")

    # 1. Initialize Firebase
    try:
        initialize_firebase()
    except Exception:
        pass

    student_id = "23N31A6645"
    student_email = f"{student_id}@mrcet.ac.in"
    password = "password123"
    hashed_password = get_password_hash(password)

    # 2. Create User record for login
    # For students, we ensure roll_number is present
    user_ref = db.collection("users").document(student_email)
    await user_ref.set(
        {
            "id": student_email,
            "email": student_email,
            "roll_number": student_id,
            "password_hash": hashed_password,
            "role": "student",
            "created_at": datetime.utcnow(),
        }
    )
    print(f"✅ User record created for {student_email} with roll_number {student_id}")

    # 3. Create Student record (Indexed by roll number)
    student_ref = db.collection("students").document(student_id)
    await student_ref.set(
        {
            "student_id": student_id,
            "name": "Balaseetharamanjaneyulu",
            "roll_number": student_id,
            "email": student_email,
            "section_id": "ci_2025_a",
            "role": "student",
            "created_at": datetime.utcnow(),
        }
    )
    print(f"✅ Student record created for {student_id}")

    # 4. Create an active session
    session_id = "test_session_attendance"
    session_ref = db.collection("sessions").document(session_id)
    await session_ref.set(
        {
            "session_id": session_id,
            "section_id": "ci_2025_a",
            "subject_id": "R22A6602",
            "faculty_id": "faculty_kanniaah",
            "classroom_id": "room_4208",
            "status": "active",
            "start_time": datetime.utcnow(),
            "latitude": 17.5563,
            "longitude": 78.5616,
            "created_at": datetime.utcnow(),
        }
    )
    print(f"✅ Active session created: {session_id}")

    return student_id, student_email, password, session_id


def generate_qr_token(session_id: str, secret_key: str):
    """Generate a valid QR token using backend logic"""
    timestamp = int(time.time())
    payload = {"sid": session_id, "ts": timestamp}
    payload_json = json.dumps(payload, separators=(",", ":"))
    payload_b64 = base64.urlsafe_b64encode(payload_json.encode("utf-8")).decode("utf-8").rstrip("=")

    # Sign
    key = secret_key.encode("utf-8")
    message = payload_b64.encode("utf-8")
    computed_bytes = hmac.new(key, message, hashlib.sha256).digest()
    computed_b64 = base64.urlsafe_b64encode(computed_bytes).decode("utf-8")
    signature = computed_b64[:16]

    return f"IATT::{payload_b64}::{signature}"


async def run_test():
    student_id, email, password, session_id = await setup_test_data()

    print("\n🔹 Step 1: Logging in as Student using Roll Number...")
    login_payload = {"username": student_id, "password": password, "role": "student"}

    try:
        res = requests.post(f"{API_BASE}/auth/login", json=login_payload)
        res.raise_for_status()
        data = res.json()
        token = data["access_token"]
        print("✅ Student Authenticated via Roll Number")

        # Verify if the token contains the Roll Number as 'sub'
        # (This is just for our verification, real app doesn't need to decode)
        import jose.jwt

        payload = jose.jwt.get_unverified_claims(token)
        print(f"ℹ️ Token Subject (sub): {payload.get('sub')}")
        if payload.get("sub") == student_id:
            print("✅ Token 'sub' correctly matches Roll Number")
        else:
            print(
                f"❌ Token 'sub' ({payload.get('sub')}) does NOT match Roll Number ({student_id})"
            )

    except Exception as e:
        print(f"❌ Login Failed: {res.text if 'res' in locals() else e}")
        return

    print("\n🔹 Step 2: Generating QR Token...")
    qr_token = generate_qr_token(session_id, settings.QR_SECRET_KEY)
    print(f"✅ QR Token Generated: {qr_token}")

    print("\n🔹 Step 3: Submitting Attendance with Roll Number...")
    headers = {"Authorization": f"Bearer {token}"}
    attendance_payload = {
        "student_id": student_id,  # Using Roll Number now
        "session_id": session_id,
        "qr_token": qr_token,
        "proximity_data": {
            "gps": {
                "latitude": 17.5563,
                "longitude": 78.5616,
                "accuracy": 10.0,
                "timestamp": int(time.time()),
            },
            "wifi": {"ssid": "MRCET_4208", "bssid": "AA:BB:CC:DD:EE:01", "rssi": -50},
            "ble": [
                {
                    "uuid": "f7826da6-4fa2-4e98-8024-bc5b71e0893e",
                    "major": 100,
                    "minor": 4208,
                    "rssi": -60,
                }
            ],
        },
        "device_fingerprint_hash": "test_device_hash_123",
    }

    try:
        res = requests.post(
            f"{API_BASE}/attendance/submit", headers=headers, json=attendance_payload
        )
        if res.status_code == 200:
            result = res.json()
            print(
                f"✅ Attendance Recorded: ID={result['attendance_id']}, Status={result['status']}, Score={result['trust_score']}"
            )
            if result["flags"]:
                print(f"⚠️ Flags: {result['flags']}")
        else:
            print(f"❌ Attendance Failed: {res.status_code} - {res.text}")
    except Exception as e:
        print(f"❌ Error: {e}")

    print("\n🎉 Attendance Flow Test Complete!")


if __name__ == "__main__":
    loop = asyncio.get_event_loop()
    loop.run_until_complete(run_test())
