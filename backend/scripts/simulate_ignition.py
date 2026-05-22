import asyncio
import os
import sys
from datetime import UTC, datetime

sys.path.append(os.getcwd())

from app.core.firebase import db


async def run_simulation():
    # Init Redis BEFORE importing IgnitionService (it captures redis_client at import time)
    from app.core.redis import get_redis
    await get_redis()

    from app.services.ignition_service import IgnitionService

    email = "fac99@mrcet.ac.in"
    uid = "NWSIyS4tIKRmAC3NWm8UecjnJaY2"
    slot_id = "slot_bigdata_sunday_afternoon_FAC99"

    print(f"STARTING SIMULATION for {email}...")
    print(f"Current Time: {datetime.now(UTC).strftime('%H:%M:%S')}")

    slot_doc = await db.collection("timetable_slots").document(slot_id).get()
    if not slot_doc.exists:
        print(f"Slot {slot_id} not found in Firestore")
        return
    slot = slot_doc.to_dict()

    classroom_id = slot.get("classroom_id")
    section_id = slot.get("section_id")
    subject_id = slot.get("subject_id")

    classroom_doc = await db.collection("classrooms").document(classroom_id).get()
    classroom = classroom_doc.to_dict() or {}
    smartboard_id = (
        classroom.get("smartboard_id")
        or (classroom.get("devices") or {}).get("smartboard_id")
        or slot.get("smart_board_id")
    )

    if not smartboard_id:
        print(f"No SmartBoard bound to classroom {classroom_id}")
        return

    print(f"Board: {smartboard_id} | Room: {classroom_id} | Section: {section_id} | Subject: {subject_id}")

    try:
        result = await IgnitionService.request_ignition(
            smartboard_id=smartboard_id,
            faculty_id=email,
            classroom_id=classroom_id,
            section_id=section_id,
            subject_id=subject_id,
            slot_id=slot_id,
        )

        print("\n--- SIMULATION RESULT ---")
        print(f"Status: {result.get('message')}")
        print(f"OTP: {result.get('otp')}")
        print(f"Session ID: {result.get('session_id')}")
        print(f"Expires At: {result.get('expires_at')}")
        print("-------------------------\n")

        session_id = result.get("session_id")

        doc = await db.collection("ActiveSessions").document(session_id).get()
        if doc.exists:
            data = doc.to_dict() or {}
            print(f"ActiveSessions doc exists: status={data.get('status')}")
        else:
            print("ActiveSessions doc does not exist yet (created on activation)")

    except Exception as e:
        print(f"Simulation Failed: {str(e)}")


if __name__ == "__main__":
    asyncio.run(run_simulation())
