"""
SmartBoard OTP Simulation Script (v6.0)
=======================================
Simulates the SmartBoard OTP verification step so you can test the full
Faculty Start → SmartBoard OTP → Student Sees Session flow without a physical SmartBoard.

Usage:
    python scripts/simulate_smartboard_otp.py <OTP>

    1. Faculty starts session on phone → gets OTP
    2. Run this script with that OTP
    3. Script calls verify_otp_and_mark_faculty() → writes to ActiveSessions
    4. Student app should now see "Slide to Mark Attendance"
"""

import asyncio
import sys
import os

# Add parent to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


async def simulate_otp_verification(otp: str):
    """Simulate the SmartBoard's POST /board/session/initiate call."""
    from app.core.firebase import initialize_firebase
    initialize_firebase()

    from app.services.session_service import SessionService

    service = SessionService()

    print(f"\n🖥️  SmartBoard Simulator v6.0")
    print(f"{'='*50}")
    print(f"📟 OTP to verify: {otp}")
    print(f"⏳ Calling verify_otp_and_mark_faculty()...")

    try:
        result = await service.verify_otp_and_mark_faculty(
            otp=otp,
            board_mac=None,  # No hardware binding for simulation
        )

        print(f"\n✅ HANDSHAKE SUCCESSFUL!")
        print(f"{'='*50}")
        print(f"📋 Session ID:    {result.get('session_id')}")
        print(f"🔐 Session Secret: {result.get('session_secret', '')[:20]}...")
        print(f"👨‍🏫 Faculty:        {result.get('context_ids', {}).get('faculty_id')}")
        print(f"📚 Subject:        {result.get('context_ids', {}).get('subject_id')}")
        print(f"🏫 Section:        {result.get('context_ids', {}).get('section_id')}")
        print(f"🚪 Room:           {result.get('context_ids', {}).get('room_id')}")
        print(f"\n🟢 ActiveSessions document is now LIVE in Firestore!")
        print(f"📱 Student app should detect this session via snapshot listener.")
        print(f"{'='*50}")

        return result

    except Exception as e:
        print(f"\n❌ HANDSHAKE FAILED: {e}")
        print(f"💡 Make sure:")
        print(f"   1. Faculty has started a session (Slide-to-Start)")
        print(f"   2. The OTP is correct and not expired")
        print(f"   3. The server is running")
        return None


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python scripts/simulate_smartboard_otp.py <OTP>")
        print("Example: python scripts/simulate_smartboard_otp.py 123456")
        sys.exit(1)

    otp = sys.argv[1]
    asyncio.run(simulate_otp_verification(otp))
