import asyncio
import sys
import os

# Add backend to path to use existing core modules
sys.path.insert(0, 'backend')

from app.core.firebase import db, auth
from google.api_core import exceptions

async def delete_user_completely(email: str):
    """
    Completely removes a user from:
    1. Firestore 'users' collection
    2. Firestore 'otps' collection (if any)
    3. Firebase Authentication
    """
    print(f"\n🧹 Starting complete cleanup for: {email}")
    print("=" * 60)

    # 1. Delete from Firestore 'users'
    try:
        user_ref = db.collection("users").document(email)
        user_doc = await user_ref.get()
        if user_doc.exists:
            await user_ref.delete()
            print(f"✅ Deleted Firestore document from 'users' collection.")
        else:
            print(f"ℹ️  No Firestore document found in 'users' for {email}.")
    except Exception as e:
        print(f"❌ Error deleting Firestore user doc: {e}")

    # 2. Delete from Firestore 'otps'
    try:
        otp_ref = db.collection("otps").document(email)
        otp_doc = await otp_ref.get()
        if otp_doc.exists:
            await otp_ref.delete()
            print(f"✅ Deleted Firestore document from 'otps' collection.")
    except Exception as e:
        print(f"❌ Error deleting Firestore OTP doc: {e}")

    # 3. Delete from Firebase Authentication
    try:
        user = auth.get_user_by_email(email)
        auth.delete_user(user.uid)
        print(f"✅ Deleted user from Firebase Authentication (UID: {user.uid}).")
    except exceptions.NotFound:
        print(f"ℹ️  User not found in Firebase Authentication.")
    except Exception as e:
        print(f"❌ Error deleting from Firebase Auth: {e}")

    print("=" * 60)
    print(f"✨ Cleanup complete for {email}. They can now register as a fresh user.\n")

if __name__ == "__main__":
    email_to_delete = "fac03@mrcet.ac.in"
    
    # Confirming intent before execution
    confirm = input(f"Are you sure you want to COMPLETELY delete {email_to_delete}? (y/n): ")
    if confirm.lower() == 'y':
        asyncio.run(delete_user_completely(email_to_delete))
    else:
        print("Operation cancelled.")
