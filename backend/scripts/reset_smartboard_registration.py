#!/usr/bin/env python3
"""
SmartBoard Registration Reset Script
=====================================
Resets IASB-4208 to factory state:
  1. Reads current smart_boards doc
  2. Reads current users doc
  3. Creates FRESH Firebase Auth user (email + password)
  4. Updates users doc with new Firebase UID
  5. Resets smart_boards doc: is_registered=False, clears hardware binding
  6. Outputs new credentials for firmware team

Usage:
  cd backend && python scripts/reset_smartboard_registration.py
"""

import asyncio
import logging
import os
import secrets
import sys

sys.path.insert(0, os.getcwd())

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("reset_smartboard")

BOARD_ID = "IASB-4208"
BOARD_EMAIL = "iasb-4208@smartboard.intelliattend.com"
BOARD_PASSWORD = "1234567890"
COLLECTION = "smart_boards"
USERS_COLLECTION = "users"


async def run():
    from firebase_admin import auth as firebase_auth

    print(f"\n{'='*60}")
    print(f"  SmartBoard Registration Reset: {BOARD_ID}")
    print(f"{'='*60}\n")

    # ── Step 1: Read current smart_boards doc ──
    print("[1/6] Reading smart_boards collection...")
    query = (
    )
    board_doc_id = None
    board_data = None
    async for doc in query:
        board_doc_id = doc.id
        board_data = doc.to_dict()
        break

    if not board_data:
        print(f"  ⚠️  Board {BOARD_ID} not found in smart_boards collection.")
        print("  Creating fresh provisioning document...")
        board_data = {"board_id": BOARD_ID, "is_registered": False}

    print(f"  Doc ID: {board_doc_id}")

    # ── Step 2: Read current users doc ──
    print(f"\n[2/6] Reading users collection for {BOARD_EMAIL}...")
    user_data = user_doc.to_dict() if user_doc.exists else None

    if user_data:
        print(f"  User found: {BOARD_EMAIL}")
    else:
        print(f"  User {BOARD_EMAIL} not found in users collection. Will create.")

    # Clean up old stale users doc from wrong email
    OLD_WRONG_EMAIL = "board_4211_b@mrcet.ac.in"
    if OLD_WRONG_EMAIL != BOARD_EMAIL:
        if old_doc.exists:
            print(f"  🧹 Cleaned up stale users doc: {OLD_WRONG_EMAIL}")

    # ── Step 3: Create/Update Firebase Auth user ──
    print(f"\n[3/6] Setting up Firebase Auth user: {BOARD_EMAIL}...")
    new_password = BOARD_PASSWORD
    try:
        # Check if user already exists
        existing_user = firebase_auth.get_user_by_email(BOARD_EMAIL)
        # Update password only — keep existing UID
        firebase_auth.update_user(existing_user.uid, password=new_password)
        new_uid = existing_user.uid
        print(f"  ✅ Updated existing Firebase user (password changed)")
        print(f"     UID: {new_uid}")
        print(f"     Email: {BOARD_EMAIL}")
    except firebase_auth.UserNotFoundError:
        # Create new user
        new_firebase_user = firebase_auth.create_user(
            email=BOARD_EMAIL,
            password=new_password,
            display_name=f"SmartBoard {BOARD_ID}",
            disabled=False,
        )
        new_uid = new_firebase_user.uid
        print(f"  ✅ New Firebase user created!")
        print(f"     UID: {new_uid}")
        print(f"     Email: {BOARD_EMAIL}")
    except Exception as e:
        print(f"  ❌ Failed to set up Firebase user: {e}")
        sys.exit(1)

    # ── Step 4: Update users doc with new Firebase UID ──
    print(f"\n[4/6] Updating users collection with new firebase_uid...")
    user_update = {
        "email": BOARD_EMAIL,
        "role": "board",
        "board_id": BOARD_ID,
        "firebase_uid": new_uid,
        "is_registered": False,
        "is_active": True,
        "password_hash": None,  # Firebase manages password
    }
    print(f"  ✅ Users doc updated with new firebase_uid: {new_uid[:8]}...")

    # ── Step 5: Reset smart_boards doc ──
    print(f"\n[5/6] Resetting smart_boards document...")
    reset_payload = {
        "board_id": BOARD_ID,
        "email": BOARD_EMAIL,
        "firebase_uid": new_uid,
        "is_registered": False,
        "status": "PENDING_REGISTRATION",
        "hardware_id": None,
        "fingerprint": None,
        "hardware_details": None,
        "registered_at": None,
        "setup_password_hash": None,
    }
    print(f"  ✅ Board {BOARD_ID} reset: is_registered=False, hardware binding cleared")

    # ── Step 6: Print summary ──
    print(f"\n{'='*60}")
    print(f"  RESET COMPLETE — New Board Credentials")
    print(f"{'='*60}")
    print(f"")
    print(f"  Board ID:     {BOARD_ID}")
    print(f"  Email:        {BOARD_EMAIL}")
    print(f"  Password:     {new_password}")
    print(f"  Firebase UID: {new_uid}")
    print(f"")
    print(f"  is_registered: false")
    print(f"  status:        PENDING_REGISTRATION")
    print(f"")
    print(f"  Next steps:")
    print(f"  1. Give these credentials to the firmware team")
    print(f"  2. Board signs in with email + password via Firebase Auth")
    print(f"  3. Board hits POST /device/register/login → OTP triggered")
    print(f"  4. IT Admin verifies OTP → POST /device/register/verify")
    print(f"  5. Board completes → POST /device/register/complete")
    print(f"  6. Board receives custom_token → signs in via signInWithCustomToken")
    print(f"  7. All endpoints return 200 ✅")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    asyncio.run(run())
