#!/usr/bin/env python
"""Create a platform operator (super admin) — the ONLY supported path.

Usage:
  python -m scripts.create_platform_admin --email ops@intelliattend.com --name "Platform Ops"

Creates, in order:
  1. a `platform_admins` row (separate store, no institution_id column)
  2. a Firebase user with the claim `platform_admin: true`

Fails closed if the email already exists in the school `users` table —
a person cannot be a school identity and a platform identity at once.
There is no API that calls this; it is run manually with owner credentials.
"""

import argparse
import asyncio
import getpass
import uuid

from app.core.database import get_session_factory
from app.core.firebase import initialize_firebase


async def main_async(email: str, name: str, password: str | None) -> None:
    from sqlalchemy import select

    from app.models.platform_admin import PlatformAdmin
    from app.models.user import User

    factory = get_session_factory()
    async with factory() as session:
        clash = (await session.execute(select(User.id).where(User.email == email))).scalar_one_or_none()
        if clash is not None:
            raise SystemExit(f"Refusing: {email} already exists in the school users table.")

        existing = (await session.execute(select(PlatformAdmin).where(PlatformAdmin.email == email))).scalar_one_or_none()
        if existing is not None:
            raise SystemExit(f"Refusing: {email} already has a platform_admins row.")

        initialize_firebase()
        from firebase_admin import auth as firebase_auth

        try:
            fb_user = firebase_auth.get_user_by_email(email)
        except Exception:
            fb_user = firebase_auth.create_user(
                email=email,
                password=password or uuid.uuid4().hex[:16] + "Aa1!",
                display_name=name,
            )
        firebase_auth.set_custom_user_claims(fb_user.uid, {"platform_admin": True, "role": "super_admin"})

        row = PlatformAdmin(
            id=f"pa_{uuid.uuid4().hex[:16]}",
            email=email,
            firebase_uid=fb_user.uid,
            name=name,
            status="active",
        )
        session.add(row)
        await session.commit()
    print(f"Platform admin created: {email} (claim platform_admin=true). "
          "The operator now signs in normally and lands on the Platform console.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--password", default=None, help="defaults to a generated secret (printed below)")
    args = parser.parse_args()
    asyncio.run(main_async(args.email, args.name, args.password))


if __name__ == "__main__":
    main()
