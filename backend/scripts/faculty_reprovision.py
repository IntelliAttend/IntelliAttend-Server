"""
Faculty Re-provisioning Script
Creates a fresh Firebase Auth user + resets Firestore for re-registration.

Run: python3 scripts/faculty_reprovision.py
"""

import asyncio
import json
import os
import secrets
import string
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["GRPC_ENABLE_FORK_SUPPORT"] = "1"

from google.cloud.firestore import SERVER_TIMESTAMP
from app.core.firebase import db


async def reprovision_faculty(email: str, name: str):
    print(f"\n=== Re-provisioning {email} ===\n")

    import firebase_admin
    from firebase_admin import auth as firebase_auth

    # 1. Generate a strong random password
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*"
    password = "".join(secrets.choice(alphabet) for _ in range(16))

    # 2. Delete existing Firebase Auth user if exists
    try:
        existing = firebase_auth.get_user_by_email(email)
        uid = existing.uid
        firebase_auth.delete_user(uid)
        print(f"  🗑️  Deleted old Firebase user: {email} (uid={uid})")
    except firebase_auth.UserNotFoundError:
        print(f"  ℹ️  No existing Firebase user for {email}")
    except Exception as e:
        print(f"  ⚠️  Could not delete old user: {e}")

    # 3. Create new Firebase Auth user
    new_user = firebase_auth.create_user(
        email=email,
        password=password,
        display_name=name,
    )
    firebase_auth.set_custom_user_claims(new_user.uid, {"role": "faculty"})
    print(f"  ✅ Created new Firebase user: {email} (uid={new_user.uid})")

    # 4. Generate custom token for direct sign-in
    custom_token = firebase_auth.create_custom_token(new_user.uid).decode("utf-8")
    print(f"  ✅ Custom token generated")

    # 5. Reset Firestore documents
    payload = {
        "firebase_uid": new_user.uid,
        "email": email,
        "name": name,
        "role": "faculty",
        "is_registered": False,
        "account_status": "PENDING_REGISTRATION",
        "device_id": None,
        "device_fingerprint": None,
        "updated_at": SERVER_TIMESTAMP,
    }

    # 5a. users collection (server-side canonical lookup)
    for doc_id in [email, email.split("@")[0].upper()]:
        doc = await db.collection("users").document(doc_id).get()
        if doc.exists:
            await db.collection("users").document(doc_id).set(payload, merge=True)
            print(f"  ✅ Reset users/{doc_id}")
        else:
            print(f"  ⚠️  Skipped users/{doc_id} — not found")

    # 5b. faculties collection (mobile app reads this for registration routing)
    faculties_payload = payload | {"id": email}
    faculties_doc = await db.collection("faculties").document(email).get()
    if faculties_doc.exists:
        await db.collection("faculties").document(email).set(faculties_payload, merge=True)
        print(f"  ✅ Reset faculties/{email}")
    else:
        print(f"  ⚠️  Skipped faculties/{email} — not found")

    # 6. Print credentials
    print(f"\n{'='*60}")
    print(f"  FACULTY RE-PROVISIONING COMPLETE")
    print(f"{'='*60}")
    print(f"  Name:           {name}")
    print(f"  Email:          {email}")
    print(f"  Password:       {password}")
    print(f"  Firebase UID:   {new_user.uid}")
    print(f"  Custom Token:   {custom_token}")
    print(f"  is_registered:  False")
    print(f"{'='*60}")
    print(f"\nUse the email + password above to sign in and re-register.\n")


if __name__ == "__main__":
    email = os.environ.get("FACULTY_EMAIL", "fac03@mrcet.ac.in")
    name = os.environ.get("FACULTY_NAME", "DR GURUNADHAM")
    asyncio.run(reprovision_faculty(email, name))
