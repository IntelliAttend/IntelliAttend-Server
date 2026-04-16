import asyncio
import os
import sys

# Add project root to path
sys.path.append(os.getcwd())

from app.core.firebase import auth, db


async def repair_fac03_auth():
    email = "fac03@mrcet.ac.in"
    target_uid = "FAC03"

    print(f"🔧 REPAIRING AUTH FOR: {email}")
    print("=" * 50)

    # 1. Remove the "Ghost" user with random UID
    try:
        old_user = auth.get_user_by_email(email)
        print(f"🗑️ Deleting old account with UID: {old_user.uid}...")
        auth.delete_user(old_user.uid)
        print("✅ Old account deleted.")
    except Exception:
        print("ℹ️ No old account found by email.")

    # 2. Create correct account with linked UID
    try:
        print(f"✨ Creating new account with UID: {target_uid}...")
        user = auth.create_user(
            uid=target_uid,
            email=email,
            password="SecurePassword123!",  # Standard dev password
            display_name="DR GURUNADHAM",
        )
        print("✅ New account created.")

        # 3. Inject the Faculty Badge (Custom Claims)
        print("👑 Injecting 'faculty' role badge...")
        auth.set_custom_user_claims(target_uid, {"role": "faculty", "id": target_uid})
        print("✅ Badge injected.")

        # 4. Sync Firestore Master Record
        print("🔄 Syncing Firestore master record...")
        await db.collection("users").document(target_uid).set(
            {
                "firebase_uid": target_uid,
                "role": "faculty",
                "email": email,
                "account_status": "ACTIVE",
                "is_registered": True,
            },
            merge=True,
        )
        print("✅ Firestore synced.")

        print("\n🏆 REPAIR SUCCESSFUL!")
        print(f"👉 Mobile Team: Login now with {email}")
        print("👉 Token Refresh: The 'faculty' badge is now live.")

    except Exception as e:
        print(f"💥 Repair failed: {e}")


if __name__ == "__main__":
    asyncio.run(repair_fac03_auth())
