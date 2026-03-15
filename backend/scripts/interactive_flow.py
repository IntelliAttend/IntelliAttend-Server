
import asyncio
import os
import sys
import time

# Add backend to sys.path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.session_service import SessionService
from app.core.firebase import db

async def interactive_simulation():
    service = SessionService()
    
    print("\n" + "="*50)
    print("🎓 INTELLIATTEND REAL-TIME WORKFLOW SIMULATOR")
    print("="*50)
    
    # 1. Faculty Fingerprint Verification
    print("\n[STEP 1: FACULTY TERMINAL]")
    verified = input("👉 Faculty Fingerprint Verification (Enter 'true' to proceed): ").lower()
    
    if verified != 'true':
        print("❌ Biometric verification failed. Aborting.")
        return

    print("\n⏳ Creating session on server...")
    # Simulate faculty starting session for Machine Learning
    session_result = await service.create_session(
        faculty_id="faculty_kannaiah",
        course_id="R22A6602",
        device_id="FACULTY_PHONE_001",
        biometric_verified=True
    )
    
    session_id = session_result['session_id']
    generated_otp = session_result['otp']
    
    print(f"✅ Session Created: {session_id}")
    print(f"🔑 DISPLAYING OTP ON FACULTY PHONE: {generated_otp}")
    
    # 2. SmartBoard OTP Entry
    print("\n[STEP 2: SMARTBOARD TERMINAL]")
    entered_otp = input(f"👉 Enter the OTP shown on Faculty Phone to link SmartBoard: ")
    
    if entered_otp != generated_otp:
        print("❌ Invalid OTP. SmartBoard linking failed.")
        return
        
    print("\n⏳ Verifying OTP and linking SmartBoard...")
    link_result = await service.verify_otp_and_mark_faculty(entered_otp)
    
    print("\n" + "-"*30)
    print("📡 SMARTBOARD LINKED SUCCESSFULLY")
    print(f"🔑 Access Token: {link_result['access_token'][:30]}...")
    print(f"🔐 Session Secret (for QR): {link_result['session_secret']}")
    print(f"🏫 Classroom: {link_result['classroom_id']} (Room 4114)")
    print(f"👨‍🏫 Faculty: {link_result['faculty_name']}")
    print(f"📖 Course: {link_result['course_name']}")
    print("-"*30)
    
    # 3. Server Verification
    print("\n[STEP 3: SERVER VERIFICATION]")
    confirm = input("👉 Does the SmartBoard data match the classroom records? (yes/no): ").lower()
    
    if confirm != 'yes':
        print("❌ Data mismatch reported. Investigation required.")
        return

    print("\n✅ WORKFLOW VERIFIED: SYSTEM IS NOW BROADCASTING QR TOKENS.")
    print("📱 Student 'Balaseetharamanjaneyulu' can now mark attendance.")
    
    # 4. Generate Student Payload
    print("\n[STEP 4: STUDENT PAYLOAD GENERATION]")
    print("Copy this JSON for your student device terminal simulation:")
    print("="*50)
    import json
    payload = {
        "student_id": "23N31A6645",
        "session_id": session_id,
        "qr_token": "GENERATED_BY_SECRET_IN_NEXT_STEP",
        "device_fingerprint_hash": "abc123_device_fingerprint",
        "proximity_data": {
            "wifi": {"ssid": "WIFI_4114", "rssi": -45},
            "ble": [{"uuid": "BLE_4114", "rssi": -50}],
            "gps": {"latitude": 17.5565, "longitude": 78.5618, "accuracy": 10}
        }
    }
    print(json.dumps(payload, indent=2))
    print("="*50)

if __name__ == "__main__":
    asyncio.run(interactive_simulation())
