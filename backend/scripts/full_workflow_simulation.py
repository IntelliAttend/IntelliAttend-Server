import asyncio
import hashlib
import os
import sys
from datetime import UTC, datetime

sys.path.append(os.getcwd())

from app.core.firebase import db


async def run_full_real_world_simulation():
    # Init Redis BEFORE importing IgnitionService (it captures redis_client at import time)
    from app.core.redis import get_redis
    redis = await get_redis()
    if not redis:
        print("Redis unavailable - aborting")
        return

    from app.services.auth.ignition_service import IgnitionService

    print("REAL-WORLD WORKFLOW SIMULATION (v7.0 - Current Architecture)\n")

    slot_id = "SLOT_CSE-AIML-A_2025_Friday_P1"
    fac_email = "fac03@mrcet.ac.in"
    subject_id = "R22A6951"
    board_id = "IASB-4208"

    slot_doc = await db.collection("timetable_slots").document(slot_id).get()
    if not slot_doc.exists:
        print(f"Slot {slot_id} not found")
        return
    slot = slot_doc.to_dict()

    classroom_id = slot.get("classroom_id")
    section_id = slot.get("section_id")

    print(f"1 PHASE: PRE-FLIGHT (SmartBoard Wakes Up)")
    today_str = datetime.now(UTC).date().isoformat()
    raw_id_string = f"{slot_id}_{today_str}"
    pre_allocated_id = hashlib.sha256(raw_id_string.encode()).hexdigest()[:20]
    print(f"   [Board] Requesting context for {slot_id}...")
    print(f"   [Server] Derived Pre-allocated ID: {pre_allocated_id}")
    print(f"   [Board] Will listen to ActiveSessions/{pre_allocated_id}\n")

    print(f"2 PHASE: OTP REQUEST (Faculty opens app)")
    print(f"   [Faculty] Tapping 'Start Session' for {subject_id}...")

    session_result = await IgnitionService.request_ignition(
        smartboard_id=board_id,
        faculty_id=fac_email,
        classroom_id=classroom_id,
        section_id=section_id,
        subject_id=subject_id,
        slot_id=slot_id,
    )

    otp = session_result["otp"]
    actual_session_id = session_result["session_id"]

    print(f"   [Server] Generated OTP: {otp}")
    print(f"   [Server] Stored in Redis (session_auth: prefix, 120s TTL)")
    print(f"   [Server] Session ID: {actual_session_id}")

    if actual_session_id == pre_allocated_id:
        print(f"   ID MATCH: Pre-flight listener is correctly aligned.\n")
    else:
        print(f"   ID MISMATCH: {actual_session_id} != {pre_allocated_id}\n")

    auth_raw = await redis.get(f"session_auth:{actual_session_id}")
    print(f"   [Audit] Redis session_auth key exists? {'YES' if auth_raw else 'NO'}")
    otp_index_raw = await redis.get(f"session_auth:otp:{otp}")
    print(f"   [Audit] Redis OTP index exists? {'YES' if otp_index_raw else 'NO'}\n")

    print(f"3 PHASE: IGNITION (Entering OTP on SmartBoard)")
    print(f"   [Board] Sending OTP {otp} to server (X-Board-ID: {board_id})...")

    ignition_result = await IgnitionService.activate_session(
        otp=otp,
        board_id=board_id,
    )

    data = ignition_result["data"]
    print(f"   [Server] Session Activated: {data['session_id']}")
    print(f"   [Server] half1 returned: {data['session_secret_half1'][:10]}...")
    print(f"   [Board] Derives full secret via HMAC(board_id, half1)\n")

    print(f"4 PHASE: FINAL AUDIT (waiting 5s for background tasks...)")
    await asyncio.sleep(5)

    att_id = f"{fac_email}_{actual_session_id}"
    att_doc = await db.collection("faculty_attendance").document(att_id).get()
    print(f"   - Faculty Attendance Record: {'CREATED' if att_doc.exists else 'MISSING'}")

    active_doc = await db.collection("ActiveSessions").document(actual_session_id).get()
    active_data = active_doc.to_dict() or {}
    print(f"   - ActiveSession Status:      {active_data.get('status')}")
    print(f"   - session_secret_half1 set:  {'YES' if active_data.get('session_secret_half1') else 'NO'}")

    auth_still_exists = await redis.get(f"session_auth:{actual_session_id}")
    print(f"   - Redis session_auth evicted: {'YES (cleaned up)' if not auth_still_exists else 'NO (still present)'}")
    session_hydrated = await redis.get(f"session:{actual_session_id}")
    print(f"   - Redis session:{actual_session_id} hydrated: {'YES' if session_hydrated else 'NO'}")

    print("\nSIMULATION COMPLETE")

if __name__ == "__main__":
    asyncio.run(run_full_real_world_simulation())
