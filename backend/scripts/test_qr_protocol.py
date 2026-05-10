import asyncio
import base64
import hashlib
import hmac
import sys
import os
import time
from datetime import UTC, datetime

# Add project root to path
sys.path.insert(0, os.path.join(os.getcwd()))

from app.core.firebase import initialize_firebase, db
from app.utils.token_generator import TokenGenerator
from app.services.reactive_attendance_service import ReactiveAttendanceService
from app.services.active_sessions_service import ActiveSessionsService

async def test_protocol():
    initialize_firebase()
    
    session_id = "test_session_v6"
    student_id = "21BCS1234"
    student_name = "Test Student"
    session_secret = "super_secret_key_123"
    
    print(f"\n🧪 Testing Protocol v6.0 Implementation")
    print(f"{'='*50}")
    
    # 1. Setup Mock Active Session
    print(f"📡 Setting up mock session: {session_id}")
    await ActiveSessionsService.create_active_session(
        session_id=session_id,
        session_secret=session_secret,
        class_id="CSE-A",
        faculty_id="FAC_001"
    )
    
    try:
        # 2. Test Case: Valid Token
        print(f"\n✅ Case 1: Valid Token")
        token_data = TokenGenerator.generate_token(session_id, session_secret)
        scanned_token = token_data["token"]
        print(f"   Generated: {scanned_token}")
        
        result = await ReactiveAttendanceService.verify_attendance(
            session_id=session_id,
            student_id=student_id,
            student_name=student_name,
            scanned_token=scanned_token
        )
        print(f"   Result: {result}")
        assert result["success"] is True
        
        # 3. Test Case: Expired Token (Simulate by passing old timestamp)
        print(f"\n⏰ Case 2: Expired Token (8s old)")
        old_ts = int(time.time() * 1000) - 8000
        payload_str = f"{session_id}|{old_ts}"
        payload_b64 = base64.b64encode(payload_str.encode("utf-8")).decode("utf-8")
        sig = hmac.new(session_secret.encode("utf-8"), payload_b64.encode("utf-8"), hashlib.sha256).hexdigest()
        expired_token = f"IATT::{payload_b64}::{sig}"
        
        try:
            await ReactiveAttendanceService.verify_attendance(
                session_id=session_id,
                student_id=student_id,
                student_name=student_name,
                scanned_token=expired_token
            )
            print("   ❌ FAILED: Should have rejected expired token")
        except Exception as e:
            print(f"   Expected Error: {e.detail if hasattr(e, 'detail') else e}")
            assert "TOKEN_EXPIRED" in str(e)
            
        # 4. Test Case: HMAC Mismatch
        print(f"\n🛡️ Case 3: HMAC Mismatch")
        wrong_token = f"IATT::{payload_b64}::wrong_signature"
        try:
            await ReactiveAttendanceService.verify_attendance(
                session_id=session_id,
                student_id=student_id,
                student_name=student_name,
                scanned_token=wrong_token
            )
            print("   ❌ FAILED: Should have rejected tampered token")
        except Exception as e:
            print(f"   Expected Error: {e.detail if hasattr(e, 'detail') else e}")
            assert "HMAC_MISMATCH" in str(e)

        # 5. Test Case: Session Not Active
        print(f"\n🛑 Case 4: Session Not Active")
        try:
            await ReactiveAttendanceService.verify_attendance(
                session_id="non_existent_session",
                student_id=student_id,
                student_name=student_name,
                scanned_token=scanned_token
            )
            print("   ❌ FAILED: Should have rejected non-active session")
        except Exception as e:
            print(f"   Expected Error: {e.detail if hasattr(e, 'detail') else e}")
            assert "SESSION_NOT_ACTIVE" in str(e)

        print(f"\n✨ ALL PROTOCOL TESTS PASSED!")
        
    finally:
        # Cleanup
        print(f"\n🧹 Cleaning up test data...")
        await db.collection("ActiveSessions").document(session_id).delete()
        await db.collection("student_attendance").document(f"{student_id}_{session_id}").delete()
        print("Done.")

if __name__ == "__main__":
    asyncio.run(test_protocol())
