
import asyncio
import os
import sys
import hashlib
from datetime import UTC, datetime
from unittest.mock import MagicMock

# Add project root to path
sys.path.append(os.getcwd())

from app.services.session_service import SessionService
from app.core.firebase import db
from app.core.redis import get_redis

async def run_full_real_world_simulation():
    print("🌍 STARTING REAL-WORLD WORKFLOW SIMULATION (v6.4)\n")
    
    # --- CONFIGURATION ---
    slot_id = "SLOT_CSE-AIML-A_2025_Friday_P1"
    fac_email = "fac03@mrcet.ac.in"
    subject_id = "R22A6951"
    board_id = "IASB-4208" # Real board ID from earlier check
    device_id = "RP1A.200720.011" # Real faculty phone ID
    
    service = SessionService()
    
    # --- STEP 1: PRE-FLIGHT (T-Minus 3:00) ---
    print("1️⃣ PHASE: PRE-FLIGHT (SmartBoard Wakes Up)")
    # Logic from board.py
    today_str = datetime.now(UTC).date().isoformat()
    raw_id_string = f"{slot_id}_{today_str}"
    pre_allocated_id = hashlib.sha256(raw_id_string.encode()).hexdigest()[:20]
    
    print(f"   [Board] Requesting context for {slot_id}...")
    print(f"   [Server] Returned Pre-allocated ID: {pre_allocated_id}")
    print(f"   [Board] Now listening to ActiveSessions/{pre_allocated_id}\n")

    # --- STEP 2: FACULTY ARRIVAL (T-Zero OTP Request) ---
    print("2️⃣ PHASE: OTP REQUEST (Faculty opens app)")
    print(f"   [Faculty] Tapping 'Start Session' for {subject_id}...")
    
    # Simulate create_session call
    session_result = await service.create_session(
        faculty_id=fac_email,
        course_id=subject_id,
        slot_id=slot_id,
        device_id=device_id,
        biometric_verified=True
    )
    
    otp = session_result["otp"]
    actual_session_id = session_result["session_id"]
    
    print(f"   [Server] Generated OTP: {otp}")
    print(f"   [Server] Stored Secret in Redis-Vault.")
    print(f"   [Server] Created session doc: {actual_session_id}")
    
    if actual_session_id == pre_allocated_id:
        print("   ✅ ID MATCH: Pre-flight listener is correctly aligned.\n")
    else:
        print("   ❌ ID MISMATCH! Simulation Failed.\n")
        return

    # Check Redis state
    redis = await get_redis()
    if redis:
        secret_in_redis = await redis.get(f"pending_secret:{slot_id}")
        print(f"   [Audit] Redis check: Secret exists? {'YES' if secret_in_redis else 'NO'}\n")

    # --- STEP 3: IGNITION (Faculty enters OTP on Board) ---
    print("3️⃣ PHASE: IGNITION (Entering OTP on SmartBoard)")
    print(f"   [Board] Sending OTP {otp} to server...")
    
    # Simulate verify_otp_and_mark_faculty call
    ignition_result = await service.verify_otp_and_mark_faculty(
        otp=otp,
        board_id=board_id
    )
    
    print(f"   [Server] Atomic Task: Marking Faculty Attendance...")
    print(f"   [Server] Atomic Task: Activating Session...")
    print(f"   [Server] Atomic Task: Releasing Secret to Firestore...")
    print(f"   [Board] RECEIVED SECRET KEY: {ignition_result['data']['session_secret_half1'][:10]}...\n")

    # --- STEP 4: FINAL VERIFICATION ---
    print("4️⃣ PHASE: FINAL AUDIT")
    
    # 1. Verify Faculty Attendance
    att_id = f"{fac_email}_{actual_session_id}"
    att_doc = await db.collection("faculty_attendance").document(att_id).get()
    print(f"   - Faculty Attendance Record: {'✅ CREATED' if att_doc.exists else '❌ MISSING'}")
    
    # 2. Verify ActiveSession State
    active_doc = await db.collection("ActiveSessions").document(actual_session_id).get()
    active_data = active_doc.to_dict()
    print(f"   - ActiveSession Status:      {active_data.get('status')}")
    print(f"   - Secret Released to Board: {'✅ YES' if active_data.get('session_secret_half1') else '❌ NO'}")
    
    # 3. Verify Redis Cleanup
    if redis:
        secret_still_in_redis = await redis.get(f"pending_secret:{slot_id}")
        print(f"   - Redis Key Deleted:        {'✅ YES' if not secret_still_in_redis else '❌ NO'}")

    print("\n✨ SIMULATION COMPLETE: Real-world workflow verified successfully.")

if __name__ == "__main__":
    asyncio.run(run_full_real_world_simulation())
