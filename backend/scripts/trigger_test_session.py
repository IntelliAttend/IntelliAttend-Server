
import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.services.auth.session_service import SessionService

async def trigger_session():
    service = SessionService()
    
    fac_email = "fac03@mrcet.ac.in"
    subject_id = "R22A6951"
    slot_id = "SLOT_TEST_FAC03_FRIDAY_1948"
    device_id = "RP1A.200720.011"
    
    print(f"🎬 Triggering session for {fac_email} with slot {slot_id}...")
    
    try:
        # We use the real faculty_id and their registered device_id
        result = await service.create_session(
            faculty_id=fac_email,
            course_id=subject_id,
            slot_id=slot_id,
            device_id=device_id,
            biometric_verified=True
        )
        
        print("\n" + "=" * 50)
        print("🚀 TEST SESSION CREATED SUCCESSFULLY")
        print("=" * 50)
        print(f"OTP CODE:     {result['otp']}")
        print(f"SESSION ID:   {result['session_id']}")
        print(f"FACULTY:      {fac_email}")
        print(f"SUBJECT:      {subject_id}")
        print("=" * 50)
        print("\nYou can now use this OTP on the SmartBoard.")
        
    except Exception as e:
        print(f"❌ Error creating session: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(trigger_session())
