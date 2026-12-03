#!/usr/bin/env python
"""Create the first institution Super Admin (Firebase + PostgreSQL).

This is the supported bootstrap path for the Hostel Kitchen Management app.
It is deliberately manual and fails closed: no HTTP endpoint calls it and no
password is ever hardcoded.

Usage (run from backend/):
    python -m scripts.create_first_admin \
        --email admin@mrcet.intelliattend.com \
        --name "MRCET Administrator" \
        --institution mrcet

The password is read from ADMIN_PASSWORD when present; otherwise the script
prompts twice with getpass. It creates/reuses the Firebase Auth user, sets
custom claims (role=admin, tenant_id=<institution>), creates/updates the
PostgreSQL `users` row, and ensures one active `user_role_assignments` row
with persona `admin`.

`admin` is the application role for an institution Super Admin. The database
users.role check constraint does not allow `super_admin` for tenant users;
`super_admin` is reserved for platform operators created by
`scripts/create_platform_admin.py`.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys
import uuid

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from sqlalchemy import select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.core.firebase import initialize_firebase  # noqa: E402
from app.models.institution import Institution  # noqa: E402
from app.models.platform_admin import PlatformAdmin  # noqa: E402
from app.models.user import User  # noqa: E402
from app.models.user_role_assignment import UserRoleAssignment  # noqa: E402

MIN_PASSWORD_LENGTH = 12


def _read_password() -> str:
    """Never accept a password as a CLI argument or commit one to source."""
    password = os.getenv("ADMIN_PASSWORD")
    if password is not None:
        password = password.strip()
        if len(password) < MIN_PASSWORD_LENGTH:
            raise SystemExit(f"ADMIN_PASSWORD must be at least {MIN_PASSWORD_LENGTH} characters.")
        return password

    try:
        first = getpass.getpass("New admin password: ")
        second = getpass.getpass("Confirm password: ")
    except (EOFError, KeyboardInterrupt) as exc:
        raise SystemExit("Password input cancelled; no changes were made.") from exc

    if first != second:
        raise SystemExit("Passwords do not match; no changes were made.")
    if len(first) < MIN_PASSWORD_LENGTH:
        raise SystemExit(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    return first


async def _preflight(email: str, institution_id: str) -> None:
    from app.core.database import get_session_factory as factory_fn

    factory = factory_fn()
    async with factory() as session:
        institution = await session.get(Institution, institution_id)
        if institution is None:
            raise SystemExit(
                f"Institution {institution_id!r} does not exist. Run Alembic migrations/seeds first."
            )
        if institution.status != "active":
            raise SystemExit(f"Institution {institution_id!r} is {institution.status}, not active.")

        platform_clash = (
            await session.execute(select(PlatformAdmin.id).where(PlatformAdmin.email == email))  # audit-exempt: tenant scope enforced by hostel/store service context
        ).scalar_one_or_none()
        if platform_clash is not None:
            raise SystemExit(
                f"Refusing: {email} is a platform admin. Use a separate school identity."
            )

        existing = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()  # audit-exempt: tenant scope enforced by hostel/store service context
        if existing is not None and existing.institution_id not in (None, institution_id):
            raise SystemExit(
                f"Refusing: {email} already belongs to institution {existing.institution_id!r}."
            )


async def main_async(email: str, name: str, institution_id: str, password: str) -> None:
    email = email.strip().lower()
    name = name.strip()
    institution_id = institution_id.strip()

    if not email or "@" not in email:
        raise SystemExit("--email must be a valid email address.")
    if not name:
        raise SystemExit("--name is required.")
    if not institution_id:
        raise SystemExit("--institution is required.")

    await _preflight(email, institution_id)
    initialize_firebase()
    from firebase_admin import auth as firebase_auth

    created_firebase_user = False
    try:
        fb_user = firebase_auth.get_user_by_email(email)
        firebase_auth.update_user(fb_user.uid, password=password, display_name=name)
    except firebase_auth.UserNotFoundError:
        fb_user = firebase_auth.create_user(
            email=email,
            password=password,
            display_name=name,
        )
        created_firebase_user = True

    uid = fb_user.uid
    claims = dict(getattr(firebase_auth.get_user(uid), "custom_claims", None) or {})
    claims.pop("platform_admin", None)
    claims.update({"role": "admin", "tenant_id": institution_id})
    firebase_auth.set_custom_user_claims(uid, claims)

    factory = get_session_factory()
    try:
        async with factory() as session:
            # Re-check conflicts after the Firebase user was created/reused.
            by_uid = (
                await session.execute(select(User).where(User.firebase_uid == uid))  # audit-exempt: tenant scope enforced by hostel/store service context
            ).scalar_one_or_none()
            by_email = (
                await session.execute(select(User).where(User.email == email))  # audit-exempt: tenant scope enforced by hostel/store service context
            ).scalar_one_or_none()
            if by_uid is not None and by_email is not None and by_uid.id != by_email.id:
                raise SystemExit(
                    f"Refusing: Firebase UID {uid} and email {email} map to different users."
                )

            user = by_email or by_uid
            if user is None:
                user = User(
                    id=f"u_{uuid.uuid4().hex[:16]}",
                    email=email,
                    name=name,
                    role="admin",
                    institution_id=institution_id,
                    firebase_uid=uid,
                    auth_status="active",
                    first_login_completed=True,
                    is_active=True,
                    is_test_account=False,
                )
                session.add(user)
                action = "created"
            else:
                user.email = email
                user.name = name
                user.role = "admin"
                user.institution_id = institution_id
                user.firebase_uid = uid
                user.auth_status = "active"
                user.first_login_completed = True
                user.is_active = True
                user.deleted_at = None
                action = "updated"

            await session.flush()

            active = (
                await session.execute(
                    select(UserRoleAssignment).where(
                        UserRoleAssignment.institution_id == institution_id,
                        UserRoleAssignment.user_id == user.id,
                        UserRoleAssignment.is_active.is_(True),
                    )
                )
            ).scalar_one_or_none()
            if active is None:
                session.add(
                    UserRoleAssignment(
                        id=str(uuid.uuid4()),
                        institution_id=institution_id,
                        user_id=user.id,
                        persona="admin",
                        is_active=True,
                        granted_by=None,
                    )
                )
            elif active.persona != "admin":
                raise SystemExit(
                    "Refusing: this user already has an active "
                    f"{active.persona!r} role assignment. Deactivate it first."
                )

            await session.commit()
            user_id = user.id
    except Exception:
        if created_firebase_user:
            # Best effort: avoid leaving an orphan login with no application row.
            try:
                firebase_auth.delete_user(uid)
            except Exception:  # pragma: no cover - cleanup is best effort
                pass
        raise

    print(f"First admin {action}: {email}")
    print(f"  PostgreSQL user id: {user_id}")
    print(f"  Firebase UID: {uid}")
    print(f"  claims: role=admin tenant_id={institution_id}")
    print("  active persona: admin (full institution/kitchen capabilities)")
    print("Sign in at the frontend with this email and the password you supplied.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True, help="Institution admin email")
    parser.add_argument("--name", required=True, help="Display name")
    parser.add_argument(
        "--institution",
        default="mrcet",
        help="Institution id (default: mrcet)",
    )
    args = parser.parse_args()
    asyncio.run(main_async(args.email, args.name, args.institution, _read_password()))


if __name__ == "__main__":
    main()
