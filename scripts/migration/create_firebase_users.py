#!/usr/bin/env python3
"""Create replacement Firebase Auth users with NEW UIDs in the new project.

Input : matched-users.json exported from the old project (email, localId, ...)
Output: mapping JSON with {old_uid, new_uid, email, password} per created user.

The output file contains credentials: store it with mode 0600 outside the
repository and delete it after distribution. Requires firebase-admin.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import string
from pathlib import Path

import firebase_admin
from firebase_admin import auth, credentials


def strong_password() -> str:
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*"
    return "".join(secrets.choice(alphabet) for _ in range(20))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--matched", required=True, help="matched-users.json")
    parser.add_argument("--output", required=True, help="secure mapping JSON path")
    parser.add_argument("--credentials", required=True, help="service account JSON")
    parser.add_argument("--project", required=True, help="new Firebase project ID")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="adopt users that already exist by email and reset their password",
    )
    args = parser.parse_args()

    if firebase_admin._apps:
        raise SystemExit("Firebase Admin SDK already initialized in this process")
    cred = credentials.Certificate(args.credentials)
    firebase_admin.initialize_app(cred, {"projectId": args.project})

    users = json.loads(Path(args.matched).read_text())
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    mapping = json.loads(out.read_text()) if (args.resume and out.exists()) else []

    for user in users:
        email = (user.get("email") or "").strip().lower()
        if not email:
            continue
        password = strong_password()
        try:
            existing = auth.get_user_by_email(email) if args.resume else None
        except auth.UserNotFoundError:
            existing = None

        if existing:
            # Adopt a partially-created user and set a fresh known password.
            auth.update_user(existing.uid, password=password)
            new_uid = existing.uid
        else:
            kwargs = {
                "email": email,
                "password": password,
                "display_name": user.get("displayName"),
            }
            if user.get("disabled") is True:
                kwargs["disabled"] = True
            new_uid = auth.create_user(**kwargs).uid

        mapping.append(
            {
                "old_uid": user["localId"],
                "new_uid": new_uid,
                "email": email,
                "password": password,
            }
        )
        # Save progress so a timeout never loses the generated passwords.
        out.write_text(json.dumps(mapping, indent=2))
        os.chmod(out, 0o600)

    print(f"processed {len(mapping)} users in project {args.project}")
    print(f"secure mapping written to {out} (mode 0600) — do NOT commit or paste")


if __name__ == "__main__":
    main()
