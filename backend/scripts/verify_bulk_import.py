#!/usr/bin/env python3
"""
Post-import verification.

Picks 5 random users from Firestore that the bulk import script claimed it
migrated, and asserts:
  1. firebase_uid is now populated and is a non-empty string
  2. password_hash field is gone from the Firestore document
  3. migrated_to_firebase_auth is True
  4. The corresponding Firebase Auth account actually exists with that UID
  5. The Firebase Auth email matches the Firestore email

Usage:
    GOOGLE_APPLICATION_CREDENTIALS=".../serviceAccountKey.json" \
    python3 scripts/verify_bulk_import.py [--sample 5]

Exit code 0 if all sampled users pass; non-zero otherwise.
"""

from __future__ import annotations

import argparse
import os
import random
import sys
from typing import Any

import firebase_admin
from firebase_admin import auth as firebase_auth
from firebase_admin import credentials, firestore


def _init_firebase() -> firestore.Client:
    if not firebase_admin._apps:
        cred_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
        if not cred_path or not os.path.exists(cred_path):
            print(
                "❌ GOOGLE_APPLICATION_CREDENTIALS not set or file missing",
                file=sys.stderr,
            )
            sys.exit(2)
        firebase_admin.initialize_app(credentials.Certificate(cred_path))
    return firestore.client()


def _check_user(db: firestore.Client, doc_id: str, data: dict[str, Any]) -> list[str]:
    """Return list of failure reasons; empty list = pass."""
    failures: list[str] = []

    # 1. firebase_uid populated
    fb_uid = data.get("firebase_uid")
    if not fb_uid or not isinstance(fb_uid, str):
        failures.append(f"firebase_uid missing or not a string (got {fb_uid!r})")

    # 2. password_hash deleted
    if "password_hash" in data:
        failures.append("password_hash still present in Firestore")

    # 3. migrated flag set
    if not data.get("migrated_to_firebase_auth"):
        failures.append("migrated_to_firebase_auth flag is not True")

    # 4 + 5. Firebase Auth side
    if fb_uid:
        try:
            fb_user = firebase_auth.get_user(fb_uid)
        except firebase_auth.UserNotFoundError:
            failures.append(f"Firebase Auth has no user for uid={fb_uid}")
            return failures
        except Exception as e:  # noqa: BLE001
            failures.append(f"Firebase Auth lookup failed: {e}")
            return failures

        firestore_email = (data.get("email") or "").lower().strip()
        firebase_email = (fb_user.email or "").lower().strip()
        if firestore_email and firebase_email and firestore_email != firebase_email:
            failures.append(
                f"Email mismatch: Firestore={firestore_email!r} vs "
                f"Firebase={firebase_email!r}"
            )

    return failures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--sample",
        type=int,
        default=5,
        help="Number of migrated users to randomly sample (default: 5)",
    )
    args = parser.parse_args()

    db = _init_firebase()

    # Pull only docs that the import script touched.
    print("📥 Fetching migrated users from Firestore...")
    query = db.collection("users").where("migrated_to_firebase_auth", "==", True)
    migrated = [doc for doc in query.stream()]
    print(f"   Found {len(migrated)} migrated users in Firestore")

    if not migrated:
        print("⚠️  No migrated users found. Either the import hasn't run, or "
              "the migrated_to_firebase_auth flag wasn't written.")
        return 1

    sample_size = min(args.sample, len(migrated))
    sample = random.sample(migrated, sample_size)

    print(f"\n🔎 Verifying {sample_size} random sample(s)...\n")

    total_failures = 0
    for doc in sample:
        data = doc.to_dict() or {}
        email = data.get("email", "<no email>")
        failures = _check_user(db, doc.id, data)

        if not failures:
            print(f"  ✅ {doc.id} ({email}) — OK")
            print(f"      firebase_uid = {data.get('firebase_uid')}")
        else:
            total_failures += 1
            print(f"  ❌ {doc.id} ({email})")
            for f in failures:
                print(f"      • {f}")

    print()
    if total_failures == 0:
        print(f"✅ All {sample_size} sampled users verified successfully.")
        return 0
    print(f"❌ {total_failures}/{sample_size} sampled users FAILED verification.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
