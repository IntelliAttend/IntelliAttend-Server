import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.services.registration_service import RegistrationService
from app.core.firebase import db

async def test_flow():
    test_id = "faculty_ms_t_anusha"
    print(f"🚀 Testing Unified Registration for: {test_id}")

    try:
        # 1. Initiate
        print("\nStep 1: Initiating...")
        res1 = await RegistrationService.initiate_registration(test_id)
        print(f"   Result: {res1['status']} - {res1['message']}")
        otp = res1.get('debug_otp')
        print(f"   [DEBUG] OTP Received: {otp}")

        if not otp:
            print("❌ Failed to get OTP from initiate step.")
            return

        # 2. Verify PIN
        print("\nStep 2: Verifying PIN...")
        res2 = await RegistrationService.verify_registration_pin(test_id, otp)
        print(f"   Result: {res2['status']} - {res2['message']}")

        # 3. Complete
        print("\nStep 3: Completing Registration...")
        res3 = await RegistrationService.complete_registration(
            identifier=test_id,
            password="new_secure_password_2026",
            device_id="test-hardware-id-abc",
            device_fingerprint="sha256-test-fingerprint-xyz",
            role="faculty"
        )
        print(f"   Result: Success={res3}")

        # 4. Final Validation check in DB
        print("\nStep 4: Final Validation in DB...")
        user_doc = await db.collection("users").document(test_id).get()
        if user_doc.exists:
            data = user_doc.to_dict()
            print(f"   Account Status: {data.get('account_status')}")
            print(f"   Is Registered: {data.get('is_registered')}")
            print(f"   Fingerprint: {data.get('device_fingerprint')}")
            
            if data.get('account_status') == "ACTIVE" and data.get('is_registered') == True:
                print("\n✅ UNIFIED REGISTRATION FLOW PASSED HUNDRED PERCENT!")
            else:
                print("\n❌ Final DB state mismatch.")
        else:
            print("\n❌ User document disappeared!")

    except Exception as e:
        print(f"\n💥 FLOW FAILED: {str(e)}")

if __name__ == "__main__":
    asyncio.run(test_flow())
