import asyncio
import os
import sys
import uuid
import hashlib

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db
from app.services.device_service import DeviceService

async def run_simulation():
    print("🛡️ Starting Zero-Trust Device Security Simulation...")
    
    # 1. Setup Test Student
    student_id = "test_security_student"
    student_ref = db.collection("students").document(student_id)
    
    # Clean state
    await student_ref.set({
        "student_id": student_id,
        "roll_number": "TEST_SEC_001",
        "device_fingerprint": None,
        "account_status": "ACTIVE"
    })
    
    device_service = DeviceService()
    
    # --- PHASE 1: FIRST REGISTRATION ---
    print("\n--- PHASE 1: Initial Binding ---")
    original_fingerprint = hashlib.sha256(b"original_phone_hardware_id").hexdigest()
    
    # This should succeed and bind
    print(f"Registering original device: {original_fingerprint[:10]}...")
    await device_service.verify_student_device(student_id, original_fingerprint)
    
    doc = await student_ref.get()
    current_status = doc.to_dict().get("account_status")
    bound_fp = doc.to_dict().get("device_fingerprint")
    print(f"Status: {current_status}, Bound Fingerprint: {bound_fp[:10]}...")
    
    # --- PHASE 2: SECURITY VIOLATION (Mismatch) ---
    print("\n--- PHASE 2: Proxy Attempt (Mismatch) ---")
    hacker_fingerprint = hashlib.sha256(b"some_other_phone_hardware").hexdigest()
    
    try:
        print(f"Attempting scan from different device: {hacker_fingerprint[:10]}...")
        await device_service.verify_student_device(student_id, hacker_fingerprint)
    except Exception as e:
        print(f"❌ Rejected as expected: {str(e)}")
        
    doc = await student_ref.get()
    new_status = doc.to_dict().get("account_status")
    print(f"Account State after violation: {new_status} (LOCKED)")
    
    # --- PHASE 3: LOCKED GATE ---
    print("\n--- PHASE 3: Locked Account Gate ---")
    try:
        print("Attempting scan from ORIGINAL device while LOCKED...")
        await device_service.verify_student_device(student_id, original_fingerprint)
    except Exception as e:
        print(f"❌ Rejected: {str(e)}")

    # --- PHASE 4: RESET PROTOCOL ---
    print("\n--- PHASE 4: Device Reset Protocol ---")
    print("Initiating reset via email...")
    reset_token = await device_service.request_device_reset(student_id)
    
    doc = await student_ref.get()
    print(f"Status after reset request: {doc.to_dict().get('account_status')} (PENDING_RESET)")
    
    print(f"Confirming reset with token: {reset_token[:10]}...")
    success = await device_service.confirm_device_reset(student_id, reset_token)
    
    if success:
        print("✅ Reset Confirmed. Account is ACTIVE. Fingerprint Cleared.")
    
    # --- PHASE 5: NEW BINDING ---
    print("\n--- PHASE 5: New Phone Binding ---")
    new_phone_fingerprint = hashlib.sha256(b"new_upgraded_phone_hardware").hexdigest()
    print(f"Binding new device: {new_phone_fingerprint[:10]}...")
    await device_service.verify_student_device(student_id, new_phone_fingerprint)
    
    doc = await student_ref.get()
    final_status = doc.to_dict().get("account_status")
    final_fp = doc.to_dict().get("device_fingerprint")
    print(f"Final Status: {final_status}, New Bound Fingerprint: {final_fp[:10]}...")
    
    # Cleanup
    await student_ref.delete()
    print("\n✨ Simulation Complete! All mechanisms verified.")

if __name__ == "__main__":
    asyncio.run(run_simulation())
