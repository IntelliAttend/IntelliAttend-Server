import asyncio
import sys
from datetime import datetime, UTC

sys.path.insert(0, "backend")

from app.core.firebase import auth, db

FACULTY = [
    {"email": "fac01@mrcet.ac.in", "name": "DR A SAI HANUMAN"},
    {"email": "fac02@mrcet.ac.in", "name": "DR B RAMESH"},
    {"email": "fac03@mrcet.ac.in", "name": "DR GURUNADHAM"},
    {"email": "fac04@mrcet.ac.in", "name": "DR C DIVYA"},
    {"email": "fac05@mrcet.ac.in", "name": "DR D SRINIVAS"},
    {"email": "fac06@mrcet.ac.in", "name": "DR E PREM KUMAR"},
    {"email": "fac07@mrcet.ac.in", "name": "DR F SARITHA"},
    {"email": "fac08@mrcet.ac.in", "name": "DR G NAGESH"},
    {"email": "fac09@mrcet.ac.in", "name": "DR H MADHAVI"},
]

PASSWORD = "password123"


async def seed():
    print("=" * 60)
    print("SEEDING 9 FACULTY ACCOUNTS (Firebase auto-generates UIDs)")
    print("=" * 60)

    for fac in FACULTY:
        email = fac["email"]
        name = fac["name"]
        print(f"\n{name} ({email})")

        # 1. Delete existing Firebase Auth user by email (clean slate)
        try:
            old = auth.get_user_by_email(email)
            auth.delete_user(old.uid)
            print(f"   🗑️  Deleted old auth user (uid={old.uid})")
        except Exception:
            pass

        # 2. Create Firebase Auth user — NO uid specified, Firebase auto-generates
        user = auth.create_user(
            email=email,
            password=PASSWORD,
            display_name=name,
        )
        firebase_uid = user.uid
        print(f"   ✅ Firebase Auth user created (auto-generated uid={firebase_uid})")

        # 3. Set custom claims on the auto-generated UID
        auth.set_custom_user_claims(firebase_uid, {"role": "faculty"})
        print(f"   👑 Custom claims set: role=faculty")

        # 4. Write to Firestore: users/{email} — store the auto-generated UID
        user_doc = {
            "id": email,
            "firebase_uid": firebase_uid,
            "email": email,
            "name": name,
            "role": "faculty",
            "status": "active",
            "account_status": "ACTIVE",
            "is_registered": True,
            "created_at": datetime.now(UTC),
            "pin_verified_at": datetime.now(UTC),
        }
        await db.collection("users").document(email).set(user_doc, merge=True)
        print(f"   ✅ users/{email} → firebase_uid={firebase_uid}")

        # 5. Write to Firestore: faculties/{email}
        fac_doc = {
            "email": email,
            "name": name,
            "is_registered": True,
            "account_status": "ACTIVE",
            "firebase_uid": firebase_uid,
            "updated_at": datetime.now(UTC),
        }
        await db.collection("faculties").document(email).set(fac_doc, merge=True)
        print(f"   ✅ faculties/{email} → firebase_uid={firebase_uid}")

    print("\n" + "=" * 60)
    print("ALL 9 FACULTY ACCOUNTS SEEDED SUCCESSFULLY!")
    print("=" * 60)
    print(f"\nDefault password for all: {PASSWORD}")
    print("Firebase UIDs are auto-generated (random)")
    print("Firestore doc IDs: facXX@mrcet.ac.in (in 'users' and 'faculties')")


if __name__ == "__main__":
    asyncio.run(seed())
