"""
Faculty Re-registration Script
Clears device binding so faculty can re-register fresh.

Run: python3 scripts/faculty_reregister.py
"""

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["GRPC_ENABLE_FORK_SUPPORT"] = "1"



async def reset_faculty_registration(email: str):
    print(f"\n=== Resetting registration for {email} ===\n")

    # --- Doc 1: email-keyed document (fac03@mrcet.ac.in) ---

    if primary_doc.exists:
        clear_fields = {
            "is_registered": False,
            "device_id": None,
            "device_fingerprint": None,
            "registered_device_fingerprint": None,
            "device_brand": None,
            "device_manufacturer": None,
            "device_model": None,
            "os_version": None,
            "app_version": None,
            "biometrics_enabled": None,
            "is_rooted": None,
            "pin_verified_at": None,
            "last_device_registration_at": None,
            "firebase_fid": None,
            "account_status": "PENDING_REGISTRATION",
        }
        print(f"  ✅ {email} — device fields cleared, is_registered=false")
    else:
        print(f"  ⚠️  Document {email} not found")

    # --- Doc 2: legacy short-ID document (FAC03) ---

            "is_registered": False,
        })
        print(f"  ✅ {email.split('@')[0].upper()} — is_registered=false")
    else:
        print(f"  ⚠️  Legacy doc {email.split('@')[0].upper()} not found or email mismatch")

    # --- Clean up any active Redis session keys for this user ---
    from app.core.redis import redis_client
    if redis_client:
        try:
            keys = await redis_client.keys(f"*{email.split('@')[0]}*")
            if keys:
                print(f"  ✅ Redis: cleared {len(keys)} stale key(s)")
            else:
                print(f"  ℹ️  Redis: no stale keys found")
        except Exception as e:
            print(f"  ⚠️  Redis cleanup skipped: {e}")

    print(f"\n=== Done. {email} can now re-register ===\n")


if __name__ == "__main__":
    asyncio.run(reset_faculty_registration(email))
