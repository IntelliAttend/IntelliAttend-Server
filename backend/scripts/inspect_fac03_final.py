import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import db


async def inspect_final():
    user_id = "FAC03"
    print(f"🕵️ FINAL INSPECTION: {user_id}")
    print("=" * 50)

    # 1. Inspect 'users' collection (The Auth Record)
    user_doc = await db.collection("users").document(user_id).get()
    if user_doc.exists:
        data = user_doc.to_dict()
        print("\n[USERS COLLECTION]")
        print(f"✅ Account Status: {data.get('account_status')}")
        print(f"✅ Device ID: {data.get('device_id')}")
        print(f"✅ Fingerprint: {data.get('device_fingerprint')}")
        print(f"✅ Registered: {data.get('is_registered')}")
        print(f"✅ Password Hash Exists: {'YES' if data.get('password_hash') else 'NO'}")
        print(f"✅ Brand/Model: {data.get('device_brand')} / {data.get('device_model')}")
        print(f"✅ Biometrics: {data.get('biometrics_enabled')}")
        print(
            f"✅ PIN Verified Gate: {'CLEANED' if data.get('pin_verified_at') is None else 'WARNING: STALE'}"
        )
    else:
        print(f"❌ User doc {user_id} not found in 'users'")

    # 2. Inspect 'faculty' collection (The Profile Record)
    fac_doc = await db.collection("faculties").document(user_id).get()
    if fac_doc.exists:
        data = fac_doc.to_dict()
        print("\n[FACULTY COLLECTION]")
        print(f"✅ Sync Status: {data.get('account_status')}")
        print(f"✅ Device ID Match: {data.get('device_id')}")
        print(f"✅ Name: {data.get('name')}")
    else:
        print(f"❌ Faculty doc {user_id} not found in 'faculty'")

    # 3. Check Audit Logs
    print("\n[AUDIT LOGS]")
    audit_stream = (
        db.collection("audit_logs")
        .where("actor_id", "==", user_id)
        .order_by("timestamp", direction="DESCENDING")
        .limit(3)
        .stream()
    )
    async for audit in audit_stream:
        a_data = audit.to_dict()
        print(
            f"📅 {a_data.get('timestamp')} | {a_data.get('action_type')} | {a_data.get('resource_id')}"
        )


if __name__ == "__main__":
    asyncio.run(inspect_final())
