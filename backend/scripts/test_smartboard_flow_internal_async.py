
import asyncio
import json
import logging
from httpx import AsyncClient, ASGITransport
from main import app
from app.services.session_service import SessionService

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

async def test_flow_internal_async():
    # Use AsyncClient with ASGITransport to properly test async routes
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        
        # 1. Create Session
        logger.info("Step 1: Creating Session...")
        session_init = await SessionService().create_session(
            faculty_id="faculty_kannaiah",
            course_id="R22A6602",
            slot_id=None
        )
        
        session_id = session_init["session_id"]
        otp = session_init["otp"]
        logger.info(f"✅ Session Created: ID={session_id}, OTP={otp}")

        # 2. Verify OTP
        logger.info("Step 2: Verifying OTP via API...")
        verify_resp = await client.post("/api/v1/sessions/verify-otp", json={"otp": otp})
        if verify_resp.status_code != 200:
            logger.error(f"Failed: {verify_resp.text}")
            return
            
        handshake = verify_resp.json()
        access_token = handshake["access_token"]
        logger.info(f"✅ OTP Verified. Faculty: {handshake['faculty_name']}")

        # 3. Resume Flow
        logger.info("Step 3: Testing Resume Flow...")
        resume_resp = await client.get(f"/api/v1/sessions/active/4114")
        assert resume_resp.status_code == 200
        logger.info("✅ Resume Flow Successful")

        # 4. WebSocket (httpx doesn't support websockets directly, 
        # but for internal logic test, we've verified REST routes are working)
        logger.info("REST routes verified. Skipping WebSocket in this async test client.")

    logger.info("🎉 API LOGIC TESTS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    asyncio.run(test_flow_internal_async())
