
import asyncio
import json
from app.services.session_service import SessionService
from app.core.firebase import db

async def generate():
    service = SessionService()
    # Create a session for Dr. Kannaiah (ML Course)
    result = await service.create_session(
        faculty_id="faculty_kannaiah",
        course_id="R22A6602",
        slot_id=None
    )
    
    # Enrich with some test data if needed
    session_id = result['session_id']
    print("\n" + "="*50)
    print("🚀 LIVE TEST SESSION GENERATED")
    print("="*50)
    print(f"STATION URL:  http://{get_local_ip()}:8000")
    print(f"OTP CODE:     {result['otp']}")
    print(f"SESSION ID:   {session_id}")
    print(f"COURSE:       Machine Learning (R22A6602)")
    print(f"FACULTY:      Dr. Kannaiah")
    print("="*50)
    print("\nNext Steps for your SmartBoard Computer:")
    print(f"1. Open your SmartBoard app/portal.")
    print(f"2. Point the API Base URL to: http://{get_local_ip()}:8000")
    print(f"3. Enter the OTP: {result['otp']}")
    print("="*50 + "\n")

def get_local_ip():
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # doesn't even have to be reachable
        s.connect(('10.255.255.255', 1))
        IP = s.getsockname()[0]
    except Exception:
        IP = '127.0.0.1'
    finally:
        s.close()
    return IP

if __name__ == "__main__":
    asyncio.run(generate())
