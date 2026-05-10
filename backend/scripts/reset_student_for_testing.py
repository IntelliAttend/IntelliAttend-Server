"""
Complete reset of student 23n31a6645@mrcet.ac.in for re-testing.
1. Delete Firebase Auth user
2. Reset Firestore: users, students, student_profiles
3. Clear OTPs
"""

import asyncio
import os
import sys
from datetime import datetime

sys.path.append(os.getcwd())

from app.core.firebase import db

# Firebase Admin SDK for auth user deletion
from firebase_admin import auth as firebase_admin_auth

STUDENT_EMAIL = "23n31a6645@mrcet.ac.in"
ROLL_NUMBER = "23n31a6645"


async def inspect_user():
    """Check current state across all collections"""
    print(f"\n{'='*60}")
    print(f"INSPECTING: {STUDENT_EMAIL}")
    print(f"{'='*60}")

    collections = ["users", "students", "student_profiles"]
    for coll in collections:
        doc = await db.collection(coll).document(STUDENT_EMAIL).get()
        if doc.exists:
            data = doc.to_dict()
            print(f"\n📄 '{coll}/{STUDENT_EMAIL}':")
            print(f"   is_registered: {data.get('is_registered')}")
            print(f"   firebase_uid: {data.get('firebase_uid')}")
            print(f"   device_id: {data.get('device_id')}")
            print(f"   account_status: {data.get('account_status')}")
            print(f"   has password_hash: {'Yes' if data.get('password_hash') else 'No'}")
        else:
            print(f"\n❌ '{coll}/{STUDENT_EMAIL}': NOT FOUND")

    # Check if Firebase Auth user exists
    try:
        fb_user = firebase_admin_auth.get_user_by_email(STUDENT_EMAIL)
        print(f"\n🔥 Firebase Auth user EXISTS: uid={fb_user.uid}")
        return fb_user.uid
    except firebase_admin_auth.UserNotFoundError:
        print(f"\n🔥 Firebase Auth user NOT FOUND")
        return None
    except Exception as e:
        print(f"\n⚠️  Firebase lookup error: {e}")
        return None


async def delete_firebase_user():
    """Delete the Firebase Auth user"""
    try:
        fb_user = firebase_admin_auth.get_user_by_email(STUDENT_EMAIL)
        firebase_admin_auth.delete_user(fb_user.uid)
        print(f"🗑️  Firebase Auth user DELETED: uid={fb_user.uid}")
        return True
    except firebase_admin_auth.UserNotFoundError:
        print(f"ℹ️  Firebase Auth user already doesn't exist")
        return True
    except Exception as e:
        print(f"⚠️  Failed to delete Firebase user: {e}")
        return False


async def reset_firestore():
    """Reset device/registration data in all collections"""
    reset_payload = {
        "device_id": None,
        "device_fingerprint": None,
        "device_brand": None,
        "device_manufacturer": None,
        "device_model": None,
        "os_version": None,
        "api_level": None,
        "biometrics_enabled": False,
        "is_rooted": False,
        "app_version": None,
        "firebase_fid": None,
        "firebase_uid": None,
        "account_status": "PENDING_REGISTRATION",
        "is_registered": False,
        "pin_verified_at": None,
        "last_device_registration_at": None,
        "registered_device_fingerprint": None,
        "password_hash": None,
        "updated_at": datetime.utcnow(),
    }

    collections = ["users", "students", "student_profiles"]
    for coll in collections:
        ref = db.collection(coll).document(STUDENT_EMAIL)
        doc = await ref.get()
        if doc.exists:
            await ref.update(reset_payload)
            print(f"   ✅ '{coll}/{STUDENT_EMAIL}' reset")
        else:
            print(f"   ⚠️  '{coll}/{STUDENT_EMAIL}' not found — creating minimal doc")
            # Create minimal doc so registration flow can find it
            min_payload = {
                "email": STUDENT_EMAIL,
                "role": "student",
                "account_status": "PENDING_REGISTRATION",
                "is_registered": False,
                "created_at": datetime.utcnow(),
                "updated_at": datetime.utcnow(),
            }
            await ref.set(min_payload)
            print(f"   ✅ '{coll}/{STUDENT_EMAIL}' created")


async def cleanup_otps():
    """Delete any OTP records for this user"""
    doc_id = f"{ROLL_NUMBER}_registration"
    doc_id_email = f"{STUDENT_EMAIL}_registration".lower()
    for oid in [doc_id, doc_id_email]:
        ref = db.collection("otps").document(oid)
        if (await ref.get()).exists:
            await ref.delete()
            print(f"   🗑️  OTP '{oid}' deleted")

    # Also scan for any other OTPs with this user's email
    otp_query = db.collection("otps").where("email", "==", STUDENT_EMAIL).stream()
    count = 0
    async for doc in otp_query:
        await doc.reference.delete()
        count += 1
    if count:
        print(f"   🗑️  Deleted {count} additional OTP records")


async def main():
    print("🔧 STUDENT RESET FOR TESTING")
    print(f"   Target: {STUDENT_EMAIL}")

    # Phase 1: Inspect
    uid = await inspect_user()

    # Phase 2: Delete Firebase Auth user
    print(f"\n{'='*60}")
    print("PHASE 1: Delete Firebase Auth User")
    print(f"{'='*60}")
    await delete_firebase_user()

    # Phase 3: Reset Firestore
    print(f"\n{'='*60}")
    print("PHASE 2: Reset Firestore Records")
    print(f"{'='*60}")
    await reset_firestore()

    # Phase 4: Cleanup OTPs
    print(f"\n{'='*60}")
    print("PHASE 3: Cleanup OTP Records")
    print(f"{'='*60}")
    await cleanup_otps()

    # Phase 5: Final inspection
    print(f"\n{'='*60}")
    print("FINAL STATE:")
    print(f"{'='*60}")
    await inspect_user()

    print(f"\n{'='*60}")
    print("✅ RESET COMPLETE")
    print("The student 23n31a6645@mrcet.ac.in is now ready for:")
    print("   1. Fresh login → needs_registration: true")
    print("   2. POST /student/register/initiate  (OTP)")
    print("   3. POST /student/register/verify    (PIN)")
    print("   4. POST /student/register/complete  (device bind)")
    print(f"{'='*60}")


if __name__ == "__main__":
    asyncio.run(main())
