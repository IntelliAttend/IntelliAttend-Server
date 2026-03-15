
import asyncio
import os
import sys

# Add backend to sys.path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.session_service import SessionService

async def start_test_session():
    service = SessionService()
    # faculty_kannaiah, Machine Learning (R22A6602)
    result = await service.create_session(
        faculty_id="faculty_kannaiah",
        course_id="R22A6602",
        device_id="SB_4114_DEBUG",
        biometric_verified=True
    )
    
    # We also need the session_secret for the TOTP/QR generation
    from app.core.firebase import db
    session_doc = await db.collection("sessions").document(result["session_id"]).get()
    session_data = session_doc.to_dict()
    
    print(f"SESSION_ID={result['session_id']}")
    print(f"SESSION_OTP={result['otp']}")
    print(f"SESSION_SECRET={session_data.get('session_secret')}")

if __name__ == "__main__":
    asyncio.run(start_test_session())
