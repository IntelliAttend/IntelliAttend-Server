#!/usr/bin/env python
"""Create or repair a local test **faculty** account.

For local/e2e testing only. It creates (or updates) a Firebase Auth user on the
configured emulator and the matching tenant-scoped `users` + `faculty_profiles`
rows, active and ready to sign in. Nothing here touches production: run it with
`FIREBASE_AUTH_EMULATOR_HOST` set and the local database selected.

Usage (from `backend/`):

    FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:9099 \
        SEED_INSTITUTION_ID=mrcet \
        venv/bin/python -m scripts.seed_test_faculty \
        --email test_faculty@mrcet.intelliattend.com \
        --password 'Test-Faculty-2026' \
        --name 'Test Faculty' \
        --department-id dept_cse \
        --employee-id TFAC-001

Idempotent: re-running resets the password and re-activates the same account.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logger = logging.getLogger("seed_test_faculty")


async def seed(
    *,
    institution_id: str,
    email: str,
    password: str,
    name: str,
    employee_id: str | None,
    department_id: str | None,
    designation: str | None,
) -> tuple[str, str]:
    from firebase_admin import auth as firebase_auth
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.core.firebase import initialize_firebase
    from app.core.tenancy.context import tenant_scope
    from app.core.tenancy.repository import scope_select
    from app.models.faculty_profile import FacultyProfile
    from app.models.user import User

    initialize_firebase()

    try:
        fb_user = firebase_auth.get_user_by_email(email)
        firebase_auth.update_user(
            fb_user.uid, password=password, display_name=name, disabled=False
        )
        firebase_action = "updated"
    except firebase_auth.UserNotFoundError:
        fb_user = firebase_auth.create_user(
            email=email, password=password, display_name=name
        )
        firebase_action = "created"

    now = datetime.now(UTC)
    factory = get_session_factory()
    with tenant_scope(institution_id, role="admin", status="active"):
        async with factory() as session:
            user = (
                await session.execute(
                    scope_select(select(User).where(User.email == email), User)
                )
            ).scalar_one_or_none()
            if user is None:
                user = User(
                    id=email,
                    institution_id=institution_id,
                    email=email,
                    name=name,
                    role="faculty",
                    firebase_uid=fb_user.uid,
                    auth_status="active",
                    is_active=True,
                    created_at=now,
                    updated_at=now,
                )
                session.add(user)
            else:
                user.institution_id = institution_id
                user.role = "faculty"
                user.name = name
                user.firebase_uid = fb_user.uid
                user.auth_status = "active"
                user.is_active = True
                user.deleted_at = None
                user.updated_at = now

            profile = (
                await session.execute(
                    scope_select(
                        select(FacultyProfile).where(FacultyProfile.user_id == user.id),
                        FacultyProfile,
                    )
                )
            ).scalar_one_or_none()
            if profile is None:
                session.add(
                    FacultyProfile(
                        institution_id=institution_id,
                        user_id=user.id,
                        employee_id=employee_id,
                        department_id=department_id,
                        designation=designation,
                        created_at=now,
                        updated_at=now,
                    )
                )
            else:
                profile.institution_id = institution_id
                profile.employee_id = employee_id
                profile.department_id = department_id
                profile.designation = designation
                profile.deleted_at = None
                profile.updated_at = now

            await session.commit()

    return firebase_action, fb_user.uid


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--institution",
        default=os.environ.get("SEED_INSTITUTION_ID", "mrcet"),
        help="institution id (default: SEED_INSTITUTION_ID or mrcet)",
    )
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--name", default="Test Faculty")
    parser.add_argument("--employee-id", default=None)
    parser.add_argument("--department-id", default=None)
    parser.add_argument("--designation", default="Assistant Professor")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    action, uid = asyncio.run(
        seed(
            institution_id=args.institution,
            email=args.email,
            password=args.password,
            name=args.name,
            employee_id=args.employee_id,
            department_id=args.department_id,
            designation=args.designation,
        )
    )
    print(
        f"Faculty {action}: {args.email} uid={uid} institution={args.institution} "
        f"(role=faculty, auth_status=active)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
