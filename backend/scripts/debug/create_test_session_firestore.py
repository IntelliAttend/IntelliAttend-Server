
import asyncio
import os
import sys

# Add backend to path
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from app.services.session_service import SessionService
from app.core.firebase import initialize_firebase

async def main():
    initialize_firebase()
    
    # Faculty: Dr. Kanniaah
    faculty_id = "faculty_kanniaah"
    course_id = "R22A6602" # Machine Learning
    
    print(f"Creating test session for {faculty_id}...")
    try:
        service = SessionService()
        session = await service.create_session(
            faculty_id=faculty_id,
            course_id=course_id,
            slot_id=None,
            device_id="test_device_001",
            biometric_verified=True
        )
        
        print("\n" + "="*40)
        print("✅ TEST SESSION CREATED")
        print("="*40)
        print(f"Session ID: {session['session_id']}")
        print(f"OTP Code:   {session['otp']}")
        print("="*40)
        print("\nUse this OTP in the SmartBoard portal to link the session.")
        
    except Exception as e:
        print(f"❌ Error: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(main())
