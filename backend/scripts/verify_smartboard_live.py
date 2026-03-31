import asyncio
import uuid
from datetime import datetime, UTC, timedelta
from app.core.firebase import db
from app.services.attendance_service import AttendanceService
from app.services.session_service import SessionService

async def verify_logic():
    print("🚀 Starting Logic Verification for SmartBoard Live Scan...")
    
    # 1. Setup Mock Context
    room_id = "TEST_ROOM_101"
    student_id = f"test_student_{uuid.uuid4().hex[:4]}"
    board_mac = "00:11:22:33:44:55"
    
    # Ensure classroom exists
    await db.collection("classrooms").document(room_id).set({
        "room_number": "101",
        "smartboard_id": board_mac
    }, merge=True)
    
    # Ensure smartboard exists
    await db.collection("smart_boards").document(board_mac).set({
        "device_id": board_mac,
        "room_id": room_id,
        "status": "ACTIVE"
    }, merge=True)
    
    # 2. Create Active Session in that room
    session_data = {
        "faculty_id": "test_faculty",
        "subject_id": "test_subject",
        "classroom_id": room_id,
        "status": "active",
        "created_at": datetime.now(UTC),
        "otp": "123456"
    }
    session_id = await db.collection("sessions").add(session_data)
    session_id = session_id[1].id
    print(f"✅ Created Mock Session: {session_id}")
    
    # 3. Test Service Logic directly
    try:
        service = AttendanceService()
        print(f"🧪 Testing record_board_attendance for {student_id}...")
        
        result = await service.record_board_attendance(
            student_id=student_id,
            session_id=session_id,
            room_id=room_id,
            entry_type="RFID",
            timestamp_ms=int(datetime.now(UTC).timestamp() * 1000)
        )
        
        print(f"✅ Logic Result: {result}")
        print("🎉 Verification Successful!")
        
    except Exception as e:
        print(f"❌ Verification Failed: {e}")
    finally:
        # Cleanup
        # await db.collection("sessions").document(session_id).delete()
        # await db.collection("student_attendance").document(f"{student_id}_{session_id}").delete()
        pass

if __name__ == "__main__":
    asyncio.run(verify_logic())
