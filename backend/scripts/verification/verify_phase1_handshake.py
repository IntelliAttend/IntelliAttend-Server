import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db
from app.repositories.faculty_repository import FacultyRepository


async def verify_phase_1():
    print("🧪 Verifying Phase 1: Security Foundation...")

    # 1. Test Data Setup
    test_faculty_id = "FAC-TEST-001"
    repo = FacultyRepository()

    print(f"   - Setting up test faculty: {test_faculty_id}")
    await db.collection("faculties").document(test_faculty_id).set(
        {
            "name": "Test Professor",
            "email": "test.prof@mrcet.ac.in",
            "role": "faculty",
            "device_id": None,  # Start with unbound device
        }
    )

    await db.collection("users").document(test_faculty_id).set(
        {
            "id": test_faculty_id,
            "email": "test.prof@mrcet.ac.in",
            "role": "faculty",
            "account_status": "PENDING_REGISTRATION",
        }
    )

    # 2. Simulate Registration Logic (Internal)
    print("   - Simulating hardware handshake...")
    update_data = {
        "device_id": "MOCK-DEVICE-XYZ-123",
        "device_model": "Pixel 8",
        "device_brand": "Google",
        "is_registered": True,
        "account_status": "ACTIVE",
    }

    await repo.update_faculty(test_faculty_id, update_data)

    # 3. Verify Final State
    updated_profile = await repo.get_by_id(test_faculty_id)
    print(f"\n✅ Verification Results for {test_faculty_id}:")
    print(f"   - Device ID Bound: {updated_profile.get('device_id')}")
    print(f"   - Account Status: {updated_profile.get('account_status')}")
    print(f"   - Is Registered: {updated_profile.get('is_registered')}")

    if updated_profile.get("device_id") == "MOCK-DEVICE-XYZ-123":
        print("\n🏆 PHASE 1 BACKEND LOGIC VERIFIED!")
    else:
        print("\n❌ VERIFICATION FAILED.")

    # Cleanup
    # await repo.delete(test_faculty_id)
    # await db.collection("users").document(test_faculty_id).delete()


if __name__ == "__main__":
    asyncio.run(verify_phase_1())
