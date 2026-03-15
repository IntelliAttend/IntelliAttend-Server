
import asyncio
import traceback
from app.services.session_service import SessionService

async def debug():
    service = SessionService()
    try:
        print("Testing create_session...")
        result = await service.create_session(
            faculty_id="faculty_kannaiah",
            course_id="R22A6602",
            slot_id=None,
            device_id="test_device",
            biometric_verified=False
        )
        print("✅ Success:", result)
    except Exception as e:
        print("❌ Failed!")
        traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(debug())
