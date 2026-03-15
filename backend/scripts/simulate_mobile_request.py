
import asyncio
import os
import sys
import time
import httpx
from datetime import datetime, UTC

# Add backend to sys.path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.security import create_access_token
from app.services.session_service import SessionService
from app.utils.totp_validator import TOTPValidator
from app.core.config import settings
from app.core.firebase import db

async def simulate():
    print("📱 Starting Mobile Request Simulation...")
    
    # 0. Fix campus document for high-trust validation
    campus_id = "mrcet_main"
    print(f"📍 Fixing campus document: {campus_id}...")
    await db.collection("campuses").document(campus_id).set({
        "campus_id": campus_id,
        "name": "Malla Reddy College of Engineering and Technology",
        "center_coordinates": {
            "latitude": 17.5563,
            "longitude": 78.5616
        },
        "radius_meters": 1000,
        "status": "active"
    }, merge=True)

    # Pre-create a room in 'rooms' collection for high-trust validation
    room_id = "test_room_101"
    print(f"🏫 Creating/updating temporary room: {room_id}...")
    await db.collection("rooms").document(room_id).set({
        "room_id": room_id,
        "name": "Test Room 101",
        "campus_id": campus_id,
        "block_id": "block_ci",
        "floor_id": "3",
        "expected_location": {
            "latitude": 17.5563,
            "longitude": 78.5616
        },
        "trusted_wifi_aps": [
            {
                "bssid": "AA:BB:CC:DD:EE:01",
                "ssid": "MRCET_4208"
            }
        ],
        "trusted_ble_beacons": [
            {
                "uuid": "f7826da6-4fa2-4e98-8024-bc5b71e0893e",
                "major": 100,
                "minor": 4208
            }
        ]
    })

    # 1. Create a session for Dr. Kannaiah (ML Course)
    session_service = SessionService()
    print("🏫 Creating test session...")
    session_result = await session_service.create_session(
        faculty_id="faculty_kannaiah",
        course_id="R22A6602",
        slot_id=None
    )
    session_id = session_result['session_id']
    
    # Update session to use our test room and expected location
    await db.collection("sessions").document(session_id).update({
        "classroom_id": room_id,
        "campus_id": campus_id,
        "block_id": "block_ci",
        "expected_location": {
            "latitude": 17.5563,
            "longitude": 78.5616,
            "radius_meters": 100
        }
    })
    
    # Fetch session details to get the secret
    session_details = await session_service.get_session_details(session_id)
    session_secret = session_details.get('session_secret')
    
    if not session_secret:
        print("❌ Error: session_secret not found in session details")
        return

    print(f"✅ Session Created: {session_id}")
    
    # 2. Generate JWT for student 23N31A6645
    print("🔐 Generating student JWT...")
    student_id = "23N31A6645"
    token_data = {
        "sub": student_id,
        "role": "student",
        "id": student_id,
        "name": "Balaseetharamanjaneyulu",
        "email": "23n31a6645@mrcet.ac.in",
        "section_id": "ci_2025_a"
    }
    access_token = create_access_token(token_data)
    print(f"✅ JWT Generated")

    # 2a. Register Device Fingerprint
    print("📱 Registering device fingerprint...")
    from app.services.device_service import DeviceService
    from app.repositories.user_repository import StudentRepository
    device_service = DeviceService()
    student_repo = StudentRepository()
    
    raw_fingerprint = "simulation_device_12345"
    # Use the same hashing logic as the service
    hashed_fingerprint = DeviceService._hash_device_fingerprint(raw_fingerprint, student_id)
    
    # Update student record to match this device
    await student_repo.update(student_id, {"registered_device_fingerprint": hashed_fingerprint})
    print(f"✅ Device Registered: {hashed_fingerprint[:10]}...")

    # 3. Generate QR Token (TOTP)
    print("🔢 Generating QR token (TOTP)...")
    current_ms = int(time.time() * 1000)
    qr_token = TOTPValidator.generate_token(session_secret, current_ms)
    print(f"✅ QR Token: {qr_token[:10]}...")

    # 4. Prepare Attendance Submission Request
    print("📤 Submitting attendance...")
    submission_data = {
        "session_id": session_id,
        "student_id": student_id,
        "qr_token": qr_token,
        "device_fingerprint_hash": raw_fingerprint,
        "proximity_data": {
            "gps": {
                "latitude": 17.5563,
                "longitude": 78.5616,
                "accuracy": 10.0,
                "timestamp": int(current_ms / 1000)
            },
            "wifi": {
                "ssid": "MRCET_4208",
                "bssid": "AA:BB:CC:DD:EE:01",
                "rssi": -50
            },
            "ble": [
                {
                    "uuid": "f7826da6-4fa2-4e98-8024-bc5b71e0893e",
                    "major": 100,
                    "minor": 4208,
                    "rssi": -60
                }
            ]
        }
    }

    # 5. Send request to the running server
    async with httpx.AsyncClient() as client:
        response = await client.post(
            "http://localhost:8000/api/v1/attendance/submit",
            json=submission_data,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10.0
        )
    
    print("\n" + "="*50)
    print("🏁 SIMULATION RESULT")
    print("="*50)
    print(f"Status Code: {response.status_code}")
    print(f"Response Body: {response.text}")
    print("="*50 + "\n")

if __name__ == "__main__":
    asyncio.run(simulate())
