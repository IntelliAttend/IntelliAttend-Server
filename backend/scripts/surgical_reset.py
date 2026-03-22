import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def surgical_reset():
    # IDs to clean (normalized)
    target_ids = ["23n31a6645", "fac03"]
    
    print(f"🚀 SURGICAL RESET: {target_ids}")
    print("=" * 60)

    for doc_id in target_ids:
        print(f"\n⚡ Cleaning ID: {doc_id}")
        
        # 1. Delete from 'users' collection (Complete Auth Wipe)
        user_ref = db.collection("users").document(doc_id)
        if (await user_ref.get()).exists:
            await user_ref.delete()
            print(f"   🗑️ Deleted Auth record from 'users'")
        
        # 2. Reset Profile Collections (Students/Faculty)
        # We KEEP the profile record but WIPE all registration/password data
        # This allows them to re-register as if they were just imported.
        profile_collections = ["students", "faculty"]
        for coll_name in profile_collections:
            profile_ref = db.collection(coll_name).document(doc_id)
            profile_doc = await profile_ref.get()
            
            if profile_doc.exists:
                # WIPE EVERY TRACE of previous registration/passwords
                wipe_payload = {
                    "password_hash": None,
                    "device_id": None,
                    "device_fingerprint": None,
                    "device_brand": None,
                    "device_manufacturer": None,
                    "device_model": None,
                    "device_hardware": None,
                    "os_version": None,
                    "api_level": None,
                    "device_status": None,
                    "biometrics_enabled": False,
                    "is_rooted": False,
                    "app_version": None,
                    "firebase_fid": None,
                    "account_status": "PENDING_REGISTRATION",
                    "is_registered": False,
                    "pin_verified_at": None,
                    "last_registration_at": None,
                    "registered_device_fingerprint": None,
                    "firebase_uid": None,
                    "updated_at": datetime.utcnow()
                }
                
                # Use update() to preserve academic/personal data
                await profile_ref.update(wipe_payload)
                print(f"   ✅ Profile Reset in '{coll_name}' (Password & Device purged)")

        # 3. Cleanup OTPs
        otp_query = db.collection("otps").where("identifier", "==", doc_id)
        async for doc in otp_query.stream():
            await doc.reference.delete()
        print(f"   🗑️ OTP History Purged")

        # 4. Cleanup Blacklisted Tokens (optional but good)
        # We don't have a direct JTI mapping here, so we skip unless we search by user_id
        # In our implementation, jti is random, but we could search if we had a link.
        # For a fresh start, this is enough.

    print("\n" + "=" * 60)
    print("🏆 SYSTEM PURGE COMPLETE.")
    print("Students: 23N31A6645 | Faculty: FAC03")
    print("READY FOR REAL-WORLD PHYSICAL DEVICE TESTING.")

if __name__ == "__main__":
    asyncio.run(surgical_reset())
