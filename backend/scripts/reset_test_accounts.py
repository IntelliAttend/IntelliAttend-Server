import asyncio
import os
import sys
from datetime import datetime

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db

async def reset_accounts():
    target_ids = ["fac03", "23n31a6645"]
    collections = ["users", "students", "faculty"]
    
    print(f"🧹 Clearing hardware identity for: {target_ids}")
    print("=" * 50)

    for doc_id in target_ids:
        print(f"\n🔄 Resetting ID: {doc_id}")
        
        # Define fields to nullify or reset
        reset_payload = {
            "device_id": None,
            "device_fingerprint": None,
            "device_brand": None,
            "device_model": None,
            "os_version": None,
            "api_level": None,
            "is_rooted": False,
            "is_registered": False,
            "account_status": "PENDING_REGISTRATION",
            "pin_verified_at": None,
            "registration_otp": None,
            "updated_at": datetime.utcnow()
        }

        # Wipe from all relevant collections
        for coll_name in collections:
            doc_ref = db.collection(coll_name).document(doc_id)
            doc = await doc_ref.get()
            
            if doc.exists:
                # Use update instead of set to preserve other metadata like email/name
                await doc_ref.update(reset_payload)
                print(f"   ✅ Cleared from '{coll_name}'")
            else:
                if coll_name == "users":
                    print(f"   ⚠️  Warning: ID {doc_id} not found in 'users'")

    print("\n" + "=" * 50)
    print("🏆 ACCOUNTS PURGED. Ready for fresh registration.")

if __name__ == "__main__":
    asyncio.run(reset_accounts())
