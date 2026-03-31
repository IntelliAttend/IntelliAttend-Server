
import asyncio
import os
import sys
import time

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db
from app.services.session_service import SessionService
from app.services.attendance_service import AttendanceService
from app.utils.totp_validator import TOTPValidator

async def run_simulation():
    print("🚀 Starting Full Attendance Workflow Simulation...")
    
    # 1. FACULTY SIDE: Start Class (FAC03)
    session_service = SessionService()
    attendance_service = AttendanceService()
    
    faculty_id = "FAC03" 
    slot_id = "slot_ci_2025_a_fri_2" # 10:30-11:30 Friday Section A
    course_id = "R22A0517"
    
    print(f"\n[FACULTY] Starting session for faculty {faculty_id}...")
    try:
        session_result = await session_service.create_session(
            faculty_id=faculty_id,
            course_id=course_id,
            slot_id=slot_id,
            device_id="df4d6b584916c82b",
            biometric_verified=True
        )
        session_id = session_result["session_id"]
        otp = session_result["otp"]
        print(f"✅ Session Created: {session_id}, OTP: {otp}")
    except Exception as e:
        print(f"❌ Failed to create session: {e}")
        import traceback
        traceback.print_exc()
        return

    # 2. Get the session secret for QR generation (simulated SmartBoard/Backend side)
    session_doc = await db.collection("sessions").document(session_id).get()
    session_data = session_doc.to_dict()
    session_secret = session_data["session_secret"]
    
    # 3. STUDENT SIDE: Scan QR (23N31A6645)
    student_id = "23N31A6645"
    current_time_ms = int(time.time() * 1000)
    qr_token = TOTPValidator.generate_token(session_secret, current_time_ms)
    
    print(f"\n[STUDENT] Scanned QR. Student: {student_id}")
    print(f"Generated QR Token: {qr_token}")
    
    # Simulation Data (GPS/WiFi/BLE matching room_4208)
    location_data = {
        "gps": {
            "latitude": 17.5563, # Mock classroom lat
            "longitude": 78.5616, # Mock classroom lng
            "accuracy": 10.0,
        },
        "wifi": {"bssid": "WIFI_4208"},
        "ble": [{"uuid": "BLE_4208", "rssi": -70}]
    }
    
    # 4. SERVER SIDE: Process Submission
    print("\n[SERVER] Processing attendance submission via AttendanceService.mark_attendance...")
    
    try:
        result = await attendance_service.mark_attendance(
            session_id=session_id,
            student_id=student_id,
            qr_token=qr_token,
            location_data=location_data,
            scan_timestamp=current_time_ms,
            is_offline=False
        )
        
        print(f"\n✅ Simulation Complete!")
        print(f"Attendance ID: {result['id']}")
        print(f"Final Status: {result['status']}")
        print(f"Trust Score: {result['trust_score']}")
        print(f"Verification Flags: {result['trust_flags']}")
        
    except Exception as e:
        print(f"❌ Failed to mark attendance: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(run_simulation())
