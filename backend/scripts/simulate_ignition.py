import asyncio
import os
import sys
from datetime import datetime, UTC

# Add project root to path
sys.path.append(os.getcwd())

from app.core.security import create_access_token
from app.services.session_service import SessionService
from app.core.firebase import db

async def run_simulation():
    email = "fac99@mrcet.ac.in"
    uid = "NWSIyS4tIKRmAC3NWm8UecjnJaY2"
    slot_id = "slot_bigdata_sunday_afternoon_FAC99"
    
    print(f"🚀 STARTING SIMULATION for {email}...")
    print(f"🕒 Current Time: {datetime.now().strftime('%H:%M:%S')}")

    # 1. Simulate the result of a successful Google Token Exchange
    # This creates the JWT that the mobile app would send in the header
    token_data = {
        "sub": email,
        "role": "faculty",
        "email": email,
        "id": email
    }
    access_token = create_access_token(token_data)
    print(f"🔑 Generated Backend JWT: {access_token[:20]}...")

    # 2. Call the Session Creation Logic (as the API would)
    print(f"📡 Requesting OTP for slot: {slot_id}...")
    
    try:
        session_service = SessionService()
        # We pass faculty_id as the email since our v4.0 architecture uses email as Doc ID
        result = await session_service.create_session(
            faculty_id=email,
            course_id="BDA", # Fallback if slot fails
            slot_id=slot_id,
            device_id="df4d6b584916c82b" # Sharabha Reddy's registered device
        )

        print("\n🎯 --- SIMULATION RESULT ---")
        print(f"✅ Success: {result.get('message')}")
        print(f"🔢 Generated OTP: {result.get('otp')}")
        print(f"🆔 Session ID: {result.get('session_id')}")
        print(f"⏳ Seconds Remaining: {result.get('seconds_remaining')}")
        print(f"📍 Room: {result.get('room_number')}")
        print("----------------------------\n")
        
        # 3. Verify it exists in Firestore
        session_id = result.get('session_id')
        doc = await db.collection("sessions").document(session_id).get()
        if doc.exists:
            print(f"🗄️ Firestore Verification: Session {session_id} is LIVE in the database.")
        
    except Exception as e:
        print(f"❌ Simulation Failed: {str(e)}")

if __name__ == "__main__":
    asyncio.run(run_simulation())
