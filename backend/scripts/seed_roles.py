"""
Seed test users for all roles — Firebase Auth + PostgreSQL.

Usage:
    cd backend
    python scripts/seed_roles.py

Creates Firebase Auth users with custom claims and PostgreSQL User records.
Idempotent: re-running updates existing users instead of failing.
"""

import asyncio
import os
import sys

# ── Ensure backend/ is on sys.path so `app.*` imports resolve ──────────────
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# ── Bootstrap Firebase + DB before app imports ──────────────────────────────
# Initialize Firebase Admin SDK
import firebase_admin
from firebase_admin import auth as firebase_auth, credentials

creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "serviceAccountKey.json")
if not firebase_admin._apps:
    cred = credentials.Certificate(creds_path)
    firebase_admin.initialize_app(cred)
    print(f"✅ Firebase Admin SDK initialized ({creds_path})")

# ── Users to create ────────────────────────────────────────────────────────
USERS = [
    {
        "email": "admin@mrcet.ac.in",
        "password": "Admin@123456",
        "name": "System Admin",
        "role": "admin",
        "institution_id": "mrcet",
        "claims": {
            "role": "admin",
            "clearance_axis": "academic",
            "scopes": ["*"],
            "clearance": 2,
            "is_staff": True,
        },
    },
    {
        "email": "superadmin@mrcet.ac.in",
        "password": "SuperAdmin@123456",
        "name": "Super Admin",
        "role": "super_admin",
        "institution_id": "mrcet",
        "claims": {
            "role": "super_admin",
            "clearance_axis": "infra",
            "scopes": ["*"],
            "clearance": 2,
            "is_staff": True,
        },
    },
    {
        "email": "hod@mrcet.ac.in",
        "password": "Hod@123456",
        "name": "Dr. Ramesh Kumar",
        "role": "hod",
        "institution_id": "mrcet",
        "department_id": "dept_ci_001",
        "designation": "Head of Department",
        "claims": {
            "role": "hod",
            "clearance_axis": "hod",
            "scopes": ["students:read", "faculty:read", "allocations:read", "sessions:read"],
            "clearance": 1,
            "is_staff": True,
        },
    },
    {
        "email": "principal@mrcet.ac.in",
        "password": "Principal@123456",
        "name": "Dr. Sunita Reddy",
        "role": "principal",
        "institution_id": "mrcet",
        "claims": {
            "role": "principal",
            "clearance_axis": "oversight",
            "scopes": ["*"],
            "clearance": 2,
            "is_staff": True,
        },
    },
    {
        "email": "faculty@mrcet.ac.in",
        "password": "Faculty@123456",
        "name": "Prof. Anil Sharma",
        "role": "faculty",
        "institution_id": "mrcet",
        "claims": {
            "role": "faculty",
            "clearance_axis": "faculty",
            "scopes": [],
            "clearance": 0,
            "is_staff": False,
        },
    },
    {
        "email": "student@mrcet.ac.in",
        "password": "Student@123456",
        "name": "Priya Nair",
        "role": "student",
        "institution_id": "mrcet",
        "claims": {
            "role": "student",
            "clearance_axis": "student",
            "scopes": [],
            "clearance": 0,
            "is_staff": False,
        },
    },
    {
        "email": "hod_aiml@mrcet.intelliattend.com",
        "password": "HodAiml@123456",
        "name": "Dr. Ramesh Kumar",
        "role": "hod",
        "institution_id": "mrcet",
        "department_id": "dept_ci_001",
        "designation": "Head of Department",
        "claims": {
            "role": "hod",
            "clearance_axis": "hod",
            "scopes": ["students:read", "faculty:read", "allocations:read", "sessions:read"],
            "clearance": 1,
            "is_staff": True,
        },
    },
    {
        "email": "principal@mrcet.intelliattend.com",
        "password": "Principal@123456",
        "name": "Dr. Sunita Reddy",
        "role": "principal",
        "institution_id": "mrcet",
        "claims": {
            "role": "principal",
            "clearance_axis": "oversight",
            "scopes": ["*"],
            "clearance": 2,
            "is_staff": True,
        },
    },
]


def create_or_update_firebase_user(user_data: dict) -> str:
    """Create or update Firebase Auth user. Returns firebase_uid."""
    email = user_data["email"]
    password = user_data["password"]
    name = user_data["name"]
    claims = user_data["claims"]

    try:
        fb_user = firebase_auth.get_user_by_email(email)
        # Update password and display name
        firebase_auth.update_user(fb_user.uid, password=password, display_name=name)
        uid = fb_user.uid
        print(f"  ↻ Firebase user updated: {email} ({uid[:12]}...)")
    except firebase_auth.UserNotFoundError:
        fb_user = firebase_auth.create_user(
            email=email,
            password=password,
            display_name=name,
        )
        uid = fb_user.uid
        print(f"  ✓ Firebase user created: {email} ({uid[:12]}...)")

    # Set custom claims
    firebase_auth.set_custom_user_claims(uid, claims)
    print(f"  ✓ Custom claims set: role={claims['role']}, axis={claims['clearance_axis']}")

    return uid


async def create_db_user(user_data: dict, firebase_uid: str):
    """Create or update PostgreSQL User + role-specific profile (faculty_profiles for HOD)."""
    from app.core.database import get_session_factory
    from app.models.user import User
    from sqlalchemy import text, select

    factory = get_session_factory()
    async with factory() as session:
        user_id = user_data["email"].split("@")[0]
        institution_id = user_data.get("institution_id")

        # Check if user exists by id OR by firebase_uid
        existing = await session.get(User, user_id)
        if not existing:
            result = await session.execute(select(User).where(User.firebase_uid == firebase_uid))
            existing = result.scalar_one_or_none()

        if existing:
            existing.firebase_uid = firebase_uid
            existing.role = user_data["role"]
            existing.name = user_data["name"]
            existing.email = user_data["email"]
            existing.auth_status = "active"
            existing.is_active = True
            existing.first_login_completed = True
            if institution_id:
                existing.institution_id = institution_id
            print(f"  ↻ DB user updated: {existing.id} (role={user_data['role']})")
        else:
            user = User(
                id=user_id,
                email=user_data["email"],
                role=user_data["role"],
                name=user_data["name"],
                firebase_uid=firebase_uid,
                institution_id=institution_id,
                auth_status="active",
                first_login_completed=True,
                is_test_account=True,
                is_active=True,
            )
            session.add(user)
            print(f"  ✓ DB user created: {user_id} (role={user_data['role']})")

        await session.commit()

        # Create faculty_profiles for HOD users so department scoping works
        if user_data["role"] == "hod" and user_data.get("department_id"):
            await _ensure_faculty_profile(session, user_id, user_data)


async def _ensure_faculty_profile(session, user_id: str, user_data: dict):
    """Create faculty_profiles row for HOD users so _build_auth_context sets department_id."""
    from sqlalchemy import text

    department_id = user_data["department_id"]
    designation = user_data.get("designation", "Head of Department")
    employee_id = user_id.upper().replace("@", "_AT_").replace(".", "_")

    # Check if profile already exists
    result = await session.execute(
        text("SELECT id FROM faculty_profiles WHERE user_id = :uid"), {"uid": user_id}
    )
    if result.fetchone():
        # Update department_id if missing
        await session.execute(
            text(
                "UPDATE faculty_profiles SET department_id = :did, designation = :desig, updated_at = NOW() "
                "WHERE user_id = :uid AND (department_id IS NULL OR department_id != :did)"
            ),
            {"uid": user_id, "did": department_id, "desig": designation},
        )
        print(f"  ↻ Faculty profile updated for {user_id} (dept={department_id})")
    else:
        await session.execute(
            text(
                "INSERT INTO faculty_profiles (user_id, employee_id, department_id, designation, created_at, updated_at) "
                "VALUES (:uid, :eid, :did, :desig, NOW(), NOW())"
            ),
            {"uid": user_id, "eid": employee_id, "did": department_id, "desig": designation},
        )
        print(f"  ✓ Faculty profile created for {user_id} (dept={department_id}, designation={designation})")

    await session.commit()


async def main():
    print("\n" + "=" * 60)
    print("  IntelliAttend — Role Seed Script")
    print("=" * 60 + "\n")

    for user_data in USERS:
        print(f"── {user_data['role'].upper():<15} {user_data['email']} ──")
        try:
            firebase_uid = create_or_update_firebase_user(user_data)
            await create_db_user(user_data, firebase_uid)
        except Exception as e:
            print(f"  ❌ Error: {e}")
        print()

    print("=" * 60)
    print("  Done! Login credentials:")
    print("=" * 60)
    print(f"  {'Role':<15} {'Email':<30} {'Password'}")
    print(f"  {'-'*15} {'-'*30} {'-'*20}")
    for u in USERS:
        print(f"  {u['role']:<15} {u['email']:<30} {u['password']}")
    print()


if __name__ == "__main__":
    asyncio.run(main())
