
import asyncio
import json
import logging
from fastapi.testclient import TestClient
from main import app
from app.services.session_service import SessionService

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def test_flow_internal():
    client = TestClient(app)
    
    # 1. Create Session
    logger.info("Step 1: Creating Session...")
    # Bypass auth check by calling service directly
    loop = asyncio.get_event_loop()
    session_init = loop.run_until_complete(SessionService().create_session(
        faculty_id="faculty_kannaiah",
        course_id="R22A6602",
        slot_id=None
    ))
    
    session_id = session_init["session_id"]
    otp = session_init["otp"]
    logger.info(f"✅ Session Created: ID={session_id}, OTP={otp}")

    # 2. Verify OTP
    logger.info("Step 2: Verifying OTP via API...")
    verify_resp = client.post("/api/v1/sessions/verify-otp", json={"otp": otp})
    assert verify_resp.status_code == 200
    handshake = verify_resp.json()
    access_token = handshake["access_token"]
    logger.info(f"✅ OTP Verified. Faculty: {handshake['faculty_name']}")

    # 3. Resume Flow
    logger.info("Step 3: Testing Resume Flow...")
    resume_resp = client.get(f"/api/v1/sessions/active/4114")
    assert resume_resp.status_code == 200
    logger.info("✅ Resume Flow Successful")

    # 4. WebSocket (TestClient supports websocket_connect)
    logger.info("Step 4: Testing WebSocket Connection...")
    with client.websocket_connect(f"/api/v1/websocket/session/{session_id}?token={access_token}") as websocket:
        # Check for full_state_sync
        data = websocket.receive_json()
        logger.info(f"📡 Received WS Message: {data['type']}")
        assert data["type"] == "full_state_sync"
        logger.info("✅ Full State Sync received")
        
        # Test Ping/Pong
        websocket.send_json({"type": "ping"})
        data = websocket.receive_json()
        assert data["type"] == "pong"
        logger.info("✅ WebSocket Ping/Pong successful")

    logger.info("🎉 ALL TESTS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    test_flow_internal()
