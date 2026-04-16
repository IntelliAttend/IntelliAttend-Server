import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import SERVER_TIMESTAMP, db
from app.services.reactive_attendance_service import ReactiveAttendanceService


async def verify_magic_sync():
    print("🧪 Verifying Phase 2: Magic Sync (Trust & Stream)...")

    # 1. Setup Mock Session
    session_id = "SESS-LIVE-001"
    student_id = "STUD-TEST-99"
    secret = "BASE32SECRET3232"  # Mock TOTP Secret

    print(f"   - Setting up live session: {session_id}")
    session_payload = {
        "id": session_id,
        "status": "active",
        "room_id": "room_101",
        "classroom_id": "room_101",
        "session_secret": secret,
        "expected_latitude": 17.5,
        "expected_longitude": 78.5,
        "created_at": SERVER_TIMESTAMP,
    }
    await db.collection("active_sessions").document(session_id).set(session_payload)
    await db.collection("sessions").document(session_id).set(session_payload)

    # Setup Campus
    await db.collection("campuses").document("main_campus").set(
        {
            "name": "Main Campus",
            "center_coordinates": {"latitude": 17.5, "longitude": 78.5},
            "boundary_polygon": {
                "coordinates": [
                    {"latitude": 17.51, "longitude": 78.51},
                    {"latitude": 17.51, "longitude": 78.49},
                    {"latitude": 17.49, "longitude": 78.49},
                    {"latitude": 17.49, "longitude": 78.51},
                ]
            },
            "radius_meters": 1000,
            "status": "ACTIVE",
        }
    )

    # Setup Classroom
    await db.collection("classrooms").document("room_101").set(
        {"name": "Room 101", "latitude": 17.5, "longitude": 78.5, "campus_id": "main_campus"}
    )

    # Setup Student
    await db.collection("students").document(student_id).set(
        {"name": "Rahul Test", "roll_number": student_id}
    )

    # 2. Generate a valid TOTP for right now
    import time

    from app.utils.totp_validator import TOTPValidator

    current_ms = int(time.time() * 1000)
    current_token = TOTPValidator.generate_token(secret, current_ms)
    print(f"   - Generated TOTP: {current_token}")

    # 3. Simulate Student Scan (The "Trust" Step)
    print("   - Simulating student scan and trust calculation...")

    location_data = {
        "gps": {"latitude": 17.50001, "longitude": 78.50001, "accuracy": 5.0},
        "wifi": {"bssid": "AA:BB:CC:DD:EE:FF", "rssi": -45},
    }

    device_info = {"device_id": "PHONE-FINGERPRINT-123"}

    try:
        result = await ReactiveAttendanceService.mark_attendance(
            session_id=session_id,
            student_id=student_id,
            qr_token=current_token,
            location_data=location_data,
            device_info=device_info,
        )

        print(f"\n✅ Scan Result: {result['message']}")
        print(f"   - Trust Score: {result['trust_score']}")

        # 4. Verify the "Magic Sync" (The "Stream" Step)
        # Check if the attendee appeared in the sub-collection
        attendee_doc = (
            await db.collection("active_sessions")
            .document(session_id)
            .collection("attendees")
            .document(student_id)
            .get()
        )

        if attendee_doc.exists:
            data = attendee_doc.to_dict()
            print(f"🚀 MAGIC SYNC VERIFIED! Student '{data['name']}' appeared in the live stream.")
            print(f"   - Status: {data['status']}")
            print(f"   - Device: {data['device_id']}")
        else:
            print("❌ MAGIC SYNC FAILED: Document not found in active_sessions sub-collection.")

    except Exception as e:
        print(f"❌ Error during verification: {str(e)}")

    # Cleanup (Optional)
    # await db.collection("active_sessions").document(session_id).delete()


if __name__ == "__main__":
    asyncio.run(verify_magic_sync())
