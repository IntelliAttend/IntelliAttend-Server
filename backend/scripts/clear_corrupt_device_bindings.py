"""
Reset device registration data for re-registration.

Clears all device-specific fields from faculties and users docs
so the flow starts fresh. The faculty app re-registers via
/register-device which now captures the correct X-Device-ID.

Usage:
    python backend/scripts/clear_corrupt_device_bindings.py          # all docs
    python backend/scripts/clear_corrupt_device_bindings.py fac03    # single user
"""
import asyncio
import os
import sys
sys.path.insert(0, 'backend')

os.environ.setdefault(
    "GOOGLE_APPLICATION_CREDENTIALS",
    os.path.abspath("config/intelliattend-a2564-firebase-adminsdk-fbsvc-7f2846438c.json"),
)

from app.core.firebase import db

DEVICE_FIELDS = {
    "device_id", "device_model", "device_brand", "device_manufacturer",
    "os_version", "device_fingerprint", "registered_device_fingerprint",
    "biometrics_enabled", "is_rooted", "app_version", "firebase_fid",
    "last_device_registration_at", "pin_verified_at",
}

RESET_FIELDS = {
    "is_registered": False,
    "account_status": "PENDING_REGISTRATION",
}


async def reset_device_data(doc_id: str, coll: str):
    updates = {f: None for f in DEVICE_FIELDS}
    updates.update(RESET_FIELDS)
    await db.collection(coll).document(doc_id).update(updates)


async def main():
    target = sys.argv[1] if len(sys.argv) > 1 else None

    for coll in ("faculties", "users"):
        print(f"\n--- {coll} ---")
        docs = db.collection(coll).stream()
        async for doc in docs:
            if target and target not in doc.id:
                continue
            data = doc.to_dict() or {}
            device_id = data.get("device_id")
            if not device_id and not any(data.get(f) for f in DEVICE_FIELDS if f != "device_id"):
                print(f"  SKIP:  {coll}/{doc.id}  (no device data)")
                continue

            email = data.get("email", doc.id)
            print(f"  RESET: {coll}/{doc.id}  ({email})  device_id={device_id!r}")
            await reset_device_data(doc.id, coll)

    print("\nDone.")


if __name__ == "__main__":
    asyncio.run(main())
