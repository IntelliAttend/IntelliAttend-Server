"""
Factory reset a user to brand-new state for pilot re-testing.

Usage:
    python scripts/pilot_reset_user.py <roll_or_email> [--password <pw>]

What it does:
  1. Delete Firebase Auth user (so _ensure_firebase_uid creates fresh UID)
  2. Reset users/{email}, students/{email}, student_profiles/{email} to PENDING_REGISTRATION
  3. Clear device fields, pin_verified_at, all registration state
  4. Set password_hash to default (1234567890 unless overridden)
  5. Clear any OTP keys in Redis
  6. Show before/after state

Example:
    python scripts/pilot_reset_user.py 23n31a6645
    python scripts/pilot_reset_user.py 23n31a66q7 --password MyPass123
"""

import argparse
import asyncio
import os
import sys
from datetime import datetime

sys.path.append(os.getcwd())

from passlib.context import CryptContext
from app.core.firebase import db
from firebase_admin import auth as firebase_auth

pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")
DEFAULT_PASSWORD = "1234567890"


def normalize(identifier: str) -> tuple[str, str]:
    raw = identifier.strip().lower().replace("@mrcet.ac.in", "")
    email = f"{raw}@mrcet.ac.in"
    return raw, email


async def _print_user_state(label: str, email: str):
    print(f"\n  ── {label} ──")
    for coll in ("users", "students", "student_profiles"):
        doc = await db.collection(coll).document(email).get()
        if not doc.exists:
            print(f"    {coll}/{email}: <not found>")
            continue
        d = doc.to_dict()
        print(f"    {coll}/{email}:")
        print(f"      account_status:   {d.get('account_status')}")
        print(f"      is_registered:    {d.get('is_registered')}")
        print(f"      firebase_uid:     {d.get('firebase_uid')}")
        print(f"      device_id:        {d.get('device_id')}")
        print(f"      device_fingerprint: {d.get('device_fingerprint')}")
        print(f"      pin_verified_at:  {d.get('pin_verified_at')}")
        print(f"      has password_hash: {'Yes' if d.get('password_hash') else 'No'}")
    # Firebase Auth
    try:
        fb = firebase_auth.get_user_by_email(email)
        print(f"    Firebase Auth:    EXISTS (uid={fb.uid})")
    except firebase_auth.UserNotFoundError:
        print(f"    Firebase Auth:    <not found>")


async def reset_user(identifier: str, new_password: str) -> None:
    roll, email = normalize(identifier)
    password_hash = pwd_context.hash(new_password)

    print(f"\n{'='*60}")
    print(f"  RESETTING: {roll} ({email})")
    print(f"  Password:  {new_password}")
    print(f"{'='*60}")

    # Phase 1: Show current state
    await _print_user_state("BEFORE", email)

    # Phase 2: Delete Firebase Auth user
    print(f"\n  ── Deleting Firebase Auth user ──")
    try:
        fb = firebase_auth.get_user_by_email(email)
        firebase_auth.delete_user(fb.uid)
        print(f"    ✅ Deleted uid={fb.uid}")
    except firebase_auth.UserNotFoundError:
        print(f"    ℹ️  No Firebase Auth user to delete")
    except Exception as e:
        print(f"    ⚠️  Firebase delete failed: {e}")

    # Phase 3: Reset Firestore docs
    reset = {
        "device_id": None,
        "device_fingerprint": None,
        "device_brand": None,
        "device_model": None,
        "device_manufacturer": None,
        "os_version": None,
        "is_rooted": False,
        "biometrics_enabled": False,
        "firebase_uid": None,
        "pin_verified_at": None,
        "last_device_registration_at": None,
        "account_status": "PENDING_REGISTRATION",
        "is_registered": False,
        "password_hash": password_hash,
        "updated_at": datetime.utcnow(),
    }

    print(f"\n  ── Resetting Firestore docs ──")
    for coll in ("users", "students", "student_profiles"):
        ref = db.collection(coll).document(email)
        doc = await ref.get()
        if doc.exists:
            await ref.update(reset)
            print(f"    ✅ {coll}/{email} updated")
        else:
            payload = {
                "email": email,
                "role": "student",
                "created_at": datetime.utcnow(),
                **reset,
            }
            await ref.set(payload)
            print(f"    ✅ {coll}/{email} created")

    # Phase 4: Clear Redis OTPs
    print(f"\n  ── Clearing Redis OTPs ──")
    try:
        from app.core.redis import init_redis, redis_client
        await init_redis()
        if redis_client:
            keys = await redis_client.keys(f"otp:auth:*:{email}")
            if keys:
                await redis_client.delete(*keys)
                print(f"    ✅ Cleared {len(keys)} OTP keys")
            else:
                print(f"    ℹ️  No OTP keys found")
        else:
            print(f"    ⚠️  Redis not available")
    except Exception as e:
        print(f"    ⚠️  Redis cleanup: {e}")

    # Phase 5: Show final state
    await _print_user_state("AFTER", email)

    print(f"\n{'='*60}")
    print(f"  ✅ RESET COMPLETE — {roll} is ready for fresh registration")
    print(f"  Login with password: {new_password}")
    print(f"  Flow: login-or-onboard → initiate → verify → complete")
    print(f"{'='*60}")


def main():
    parser = argparse.ArgumentParser(
        description="Factory-reset a student to brand-new (PENDING_REGISTRATION) state"
    )
    parser.add_argument("identifier", help="Roll number (e.g. 23n31a6645) or full email")
    parser.add_argument("--password", default=DEFAULT_PASSWORD, help=f"New password (default: {DEFAULT_PASSWORD})")
    parser.add_argument("--force", action="store_true", help="Skip confirmation prompt")
    args = parser.parse_args()

    roll, email = normalize(args.identifier)
    print(f"\n  Target: {roll} ({email})")
    print(f"  This will:")
    print(f"    - Delete Firebase Auth user")
    print(f"    - Reset users, students, student_profiles docs")
    print(f"    - Clear all device bindings")
    print(f"    - Set password to: {args.password}")

    if not args.force:
        resp = input("\n  Proceed? [y/N] ").strip().lower()
        if resp != "y":
            print("  Aborted.")
            sys.exit(0)

    asyncio.run(reset_user(args.identifier, args.password))


if __name__ == "__main__":
    main()
