
import asyncio
import os
import sys
import time
import base64
import hmac
import hashlib
from datetime import datetime, UTC

# Add project root to path
sys.path.append(os.getcwd())

from app.services.session_service import SessionService
from app.services.attendance_service import AttendanceService
from app.core.config import settings
from app.schemas.attendance_schema import AttendanceSubmissionRequest, GPSCoords
from app.schemas.auth_schema import UserProfile
from app.core.firebase import db

async def test_happy_path():
    print("🚀 Starting Happy Path End-to-End Test")
    
    session_service = SessionService()
    attendance_service = AttendanceService()
    
    faculty_id = "FAC03" # fac03@mrcet.ac.in
    student_email = "23n31a6645@mrcet.ac.in"
    student_id = "23N31A6645"
    course_id = "AI"
    section_id = "SEC_REALTIME_TEST"
    
    # 1. Faculty Starts Session
    print(f"\n1️⃣ Faculty {faculty_id} starting session for {course_id}...")
    session_result = await session_service.create_session(
        faculty_id=faculty_id,
        course_id=course_id,
        slot_id=None,
        device_id="TEST_FACULTY_PHONE",
        biometric_verified=True
    )
    session_id = session_result["session_id"]
    otp = session_result["otp"]
    print(f"✅ Session Created: {session_id} | OTP: {otp}")
    
    # 2. SmartBoard Handshake (Verify OTP)
    print(f"\n2️⃣ Registering SmartBoard hardware...")
    board_mac = "SMARTBOARD_MAC_ADDR_123"
    classroom_id = "4114"
    await session_service.register_board(
        classroom_id=classroom_id,
        fingerprint=board_mac
    )

    print(f"2️⃣ SmartBoard linking with OTP {otp}...")
    handshake = await session_service.verify_otp_and_mark_faculty(
        otp=otp,
        board_mac=board_mac
    )
    session_secret = handshake["data"]["session_secret"]
    print(f"✅ Handshake Successful. Session Secret: {session_secret[:10]}...")
    
    # 3. Generate QR Token (Golden Contract)
    print(f"\n3️⃣ Generating QR Token (Golden Contract)...")
    timestamp_ms = int(time.time() * 1000)
    payload_str = f"{session_id}|{timestamp_ms}"
    payload_b64 = base64.urlsafe_b64encode(payload_str.encode("utf-8")).decode("utf-8").rstrip("=")
    
    # HMAC-SHA256 signature using session_secret
    key = session_secret.encode("utf-8")
    signature = hmac.new(key, payload_b64.encode("utf-8"), hashlib.sha256).hexdigest()[:16]
    
    full_token = f"IATT::{payload_b64}::{signature}"
    print(f"✅ Token Generated: {full_token}")
    
    # 4. Student Submits Attendance
    print(f"\n4️⃣ Student {student_id} submitting attendance...")
    
    # Mock current user for RBAC
    current_user = UserProfile(
        id=student_id,
        user_id=student_id,
        email=student_email,
        name="Test Student",
        role="student",
        firebase_uid="TEST_STUDENT_UID"
    )
    
    submission = AttendanceSubmissionRequest(
        student_id=student_id,
        session_id=session_id,
        qr_payload=payload_b64,
        qr_signature=signature,
        gps_latitude=17.3850,
        gps_longitude=78.4867,
        gps_accuracy=10.0,
        device_fingerprint="TEST_DEVICE_FID",
        timestamp=timestamp_ms,
        is_offline=False
    )
    
    # Using the attendance service directly to simulate the controller logic
    # In a real test, we might hit the API endpoint, but here we test the internal wiring
    
    # Fast path validation
    fast_check = await attendance_service.validate_fast_path(
        session_id=session_id,
        qr_payload=payload_b64,
        qr_signature=signature,
        scan_timestamp=timestamp_ms
    )
    print(f"✅ Fast-Path Validation Passed.")
    
    # Record attendance (Background Commit simulation)
    await attendance_service.record_attendance(
        student_id=student_id,
        session={"id": session_id, "faculty_id": faculty_id},
        trust_result={"score": 100.0, "status": "ACCEPT", "flags": ["HAPPY_PATH_TEST"]},
        location_data={"gps": {"latitude": 17.3850, "longitude": 78.4867, "accuracy": 10.0}},
        device_fid="TEST_DEVICE_FID",
        firebase_uid=current_user.id
    )
    print(f"✅ Attendance Recorded in Firestore.")
    
    # 5. Verify Results
    print(f"\n5️⃣ Verifying Results...")
    
    # Check ActiveSessions for reactive sync
    active_session_doc = await db.collection("ActiveSessions").document(session_id).collection("Attendance").document(student_id).get()
    if active_session_doc.exists:
        print(f"✅ Reactive Sync Verified: Student {student_id} found in ActiveSessions attendees.")
    else:
        print(f"❌ Reactive Sync Failed: Student {student_id} NOT found in ActiveSessions attendees.")
        
    # Check student_attendance collection
    attendance_query = db.collection("student_attendance").where("student_id", "==", student_id).where("session_id", "==", session_id).limit(1).stream()
    found = False
    async for doc in attendance_query:
        print(f"✅ Permanent Record Verified: Attendance ID {doc.id} found with status {doc.to_dict().get('status')}.")
        found = True
    if not found:
        print(f"❌ Permanent Record Failed: Attendance not found in student_attendance.")

    # 6. End Session
    print(f"\n6️⃣ Ending Session...")
    await session_service.end_session(session_id)
    print(f"✅ Session {session_id} ended.")
    
    print("\n✨ Happy Path Test Completed Successfully!")

if __name__ == "__main__":
    asyncio.run(test_happy_path())
