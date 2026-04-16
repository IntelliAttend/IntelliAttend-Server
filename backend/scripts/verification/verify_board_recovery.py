import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import SERVER_TIMESTAMP, db
from app.services.session_service import SessionService


async def verify_board_recovery():
    print("🧪 Verifying Phase 3: SmartBoard Recovery & Reactive Sync...")

    room_id = "room_101"
    session_id = "SESS-RECOVERY-TEST"

    # 0. Cleanup any existing active sessions in this room to avoid conflicts
    sessions_stream = (
        db.collection("sessions")
        .where("classroom_id", "==", room_id)
        .where("status", "==", "active")
        .stream()
    )
    async for doc in sessions_stream:
        await doc.reference.update({"status": "ended"})

    # 1. Setup an Active Session
    print(f"   - Setting up active session in {room_id}...")
    session_payload = {
        "id": session_id,
        "status": "active",
        "classroom_id": room_id,
        "faculty_id": "FAC-001",
        "section_id": "SECTION-A",
        "subject_id": "MATH-101",
        "session_secret": "RECOVERY-SECRET-123",
        "created_at": SERVER_TIMESTAMP,
    }
    await db.collection("sessions").document(session_id).set(session_payload)

    # Setup Faculty & Classroom
    # Use 'users' collection for the profile context
    await db.collection("users").document("FAC-001").set(
        {
            "name": "Dr. Recovery",
            "role": "faculty",
            "email": "recovery@mrcet.ac.in",
            "department_id": "CSE",
        }
    )
    await db.collection("classrooms").document(room_id).set(
        {"name": "Recovery Hall", "grid_dimensions": {"rows": 4, "columns": 4}}
    )

    # 2. Test the Recovery Service
    print("   - Testing SessionService.get_active_session_by_room...")
    service = SessionService()
    recovery_data = await service.get_active_session_by_room(room_id)

    print(f"\n✅ Recovery Results for {room_id}:")
    print(f"   - Session ID: {recovery_data['session_id']}")
    print(f"   - Faculty: {recovery_data['context']['faculty']['name']}")
    print(f"   - Roster Count: {recovery_data['roster_count']}")
    print(f"   - Secret Key: {recovery_data['session_secret']}")

    if (
        recovery_data["session_id"] == session_id
        and recovery_data["session_secret"] == "RECOVERY-SECRET-123"
    ):
        print("\n🏆 PHASE 3 SERVER-SIDE VERIFIED!")
    else:
        print("\n❌ RECOVERY FAILED.")


if __name__ == "__main__":
    asyncio.run(verify_board_recovery())
