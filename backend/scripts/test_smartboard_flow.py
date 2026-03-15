
import asyncio
import httpx
import json
import logging
from websockets import connect

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BASE_URL = "http://localhost:8000/api/v1"
WS_URL = "ws://localhost:8000/api/v1/websocket"

async def test_flow():
    # 1. Create Session (Bypassing API auth for test)
    logger.info("Step 1: Creating Session (Internal Service Call)...")
    from app.services.session_service import SessionService
    service = SessionService()
    session_init = await service.create_session(
        faculty_id="faculty_kannaiah",
        course_id="R22A6602",
        slot_id=None,
        device_id="test_device",
        biometric_verified=False
    )
    
    session_id = session_init["session_id"]
    otp = session_init["otp"]
    room_id = "4114" # Default for test
    logger.info(f"✅ Session Created: ID={session_id}, OTP={otp}")

    async with httpx.AsyncClient() as client:
        # 2. Verify OTP (SmartBoard)
        logger.info("Step 2: Verifying OTP...")
        verify_resp = await client.post(f"{BASE_URL}/sessions/verify-otp", json={
            "otp": otp
        })
        
        if verify_resp.status_code != 200:
            logger.error(f"Failed to verify OTP: {verify_resp.text}")
            return
            
        handshake = verify_resp.json()
        access_token = handshake["access_token"]
        logger.info(f"✅ OTP Verified. Faculty: {handshake['faculty_name']}, Course: {handshake['course_name']}")
        logger.info(f"✅ Grid Dimensions: {handshake['grid_dimensions']}")

        # 3. Resume Flow Test
        logger.info("Step 3: Testing Resume Flow...")
        resume_resp = await client.get(f"{BASE_URL}/sessions/active/{room_id}")
        if resume_resp.status_code == 200:
            logger.info("✅ Resume Flow Successful")
        else:
            logger.error(f"❌ Resume Flow Failed: {resume_resp.text}")

        # 4. WebSocket Connection
        logger.info("Step 4: Connecting to WebSocket...")
        ws_uri = f"{WS_URL}/session/{session_id}?token={access_token}"
        
        try:
            async with connect(ws_uri) as websocket:
                logger.info("✅ WebSocket Connected")
                
                # Wait for full_state_sync
                msg = await websocket.recv()
                data = json.loads(msg)
                if data["type"] == "full_state_sync":
                    logger.info(f"✅ Received Full State Sync: {len(data['students'])} students")
                
                # Start a background task to simulate student attendance
                asyncio.create_task(simulate_attendance(session_id))
                
                # Listen for updates (qr_update and attendance_update)
                updates_received = 0
                while updates_received < 3:
                    msg = await websocket.recv()
                    data = json.loads(msg)
                    logger.info(f"📡 Received WS Message: {data['type']}")
                    if data["type"] == "attendance_update":
                        logger.info(f"✅ Attendance Update: {data['stats']['present']} present")
                        if "latest_student" in data:
                            logger.info(f"✅ Latest Student: {data['latest_student']}")
                    elif data["type"] == "qr_update":
                        logger.info(f"✅ QR Update: Token={data['qr_token'][:10]}... Expires at {data['expires_at']}")
                    
                    updates_received += 1
                
        except Exception as e:
            logger.error(f"WebSocket Error: {e}")

async def simulate_attendance(session_id):
    await asyncio.sleep(2) # Wait for WS to be ready
    async with httpx.AsyncClient() as client:
        logger.info("🧪 Simulating Student Attendance...")
        # We need to bypass some auth or use a real student token
        # For simplicity in this test, we call notify_attendance_marked directly if we had an internal trigger
        # But let's try the real endpoint
        
        # Note: This will fail without a student JWT, but we can see the server log attempt
        # In a real test we'd login a student first.
        # For now, let's just use a dummy student and see if we can trigger it.
        pass

if __name__ == "__main__":
    asyncio.run(test_flow())
