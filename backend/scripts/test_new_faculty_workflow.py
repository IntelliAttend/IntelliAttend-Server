import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.services.registration_service import RegistrationService
from app.services.session_service import SessionService
from app.core.firebase import db

async def run_full_faculty_test():
    faculty_id = "FAC_TEST_99"
    email = "fac_test_99@mrcet.ac.in"
    
    print(f"🚀 STARTING FULL WORKFLOW TEST FOR: {faculty_id}")
    print("=" * 60)

    try:
        # STEP 0: PRE-REQUISITE - Create Faculty Profile in 'faculty' collection
        # (In real world, this is done by Admin via CSV/Portal)
        print(f"\n[Step 0] Pre-seeding faculty profile for {faculty_id}...")
        await db.collection("faculty").document(faculty_id).set({
            "id": faculty_id,
            "name": "Test Faculty 99",
            "email": email,
            "department_id": "CSE",
            "status": "active",
            "created_at": datetime.utcnow()
        })
        print(f"✅ Faculty profile created.")

        # STEP 1: INITIATE REGISTRATION (Python Server)
        print(f"\n[Step 1] Mobile App: Initiating registration for {faculty_id}...")
        res1 = await RegistrationService.initiate_registration(faculty_id, role="faculty")
        otp = res1.get('debug_otp')
        print(f"✅ OTP Generated: {otp}")

        # STEP 2: VERIFY PIN (Python Server)
        print(f"\n[Step 2] Mobile App: Verifying PIN {otp}...")
        res2 = await RegistrationService.verify_registration_pin(faculty_id, otp)
        print(f"✅ {res2['message']}")

        # STEP 3: COMPLETE REGISTRATION (Hardware Binding - Python Server)
        print(f"\n[Step 3] Mobile App: Completing registration with Hardware Binding...")
        device_info = {
            "device_id": "test-phone-uuid-001",
            "device_fingerprint": "fp-9921-test-abc",
            "brand": "Google",
            "model": "Pixel 8",
            "manufacturer": "Google",
            "os_version": "Android 14",
            "biometrics_enabled": True
        }
        
        success = await RegistrationService.complete_registration(
            identifier=faculty_id,
            password="SecurePassword99!",
            device_info=device_info,
            role="faculty"
        )
        
        if success:
            print(f"✅ Hardware Bound. Account {faculty_id} is now ACTIVE.")
        else:
            print(f"❌ Registration completion failed.")
            return

        # STEP 4: SIMULATE LOGIN (Firebase Logic - Skipped here as it's client-side)
        print(f"\n[Step 4] Mobile App: (Simulated) Login via Firebase successful.")

        # STEP 5: START SESSION & GENERATE OTP (Python Server)
        print(f"\n[Step 5] Mobile App: Starting an ad-hoc session to get SmartBoard OTP...")
        
        # We need a course and room for the session
        course_id = "CS101" # Mock course
        room_id = "ROOM_301" # Mock room
        
        session_service = SessionService()
        session_res = await session_service.create_session(
            faculty_id=faculty_id,
            course_id=course_id,
            device_id=device_info["device_id"]
        )
        
        session_id = session_res.get("session_id")
        board_otp = session_res.get("otp")
        
        print(f"✅ Session Created: {session_id}")
        print(f"🔥 SMARTBOARD OTP: {board_otp}")
        print(f"⏳ Expires in: {session_res.get('seconds_remaining')} seconds")

        print("\n" + "=" * 60)
        print(f"🏆 WORKFLOW SUCCESSFUL: {faculty_id} registered and generated OTP!")
        print("=" * 60)

    except Exception as e:
        print(f"\n💥 TEST ERROR: {str(e)}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(run_full_faculty_test())
