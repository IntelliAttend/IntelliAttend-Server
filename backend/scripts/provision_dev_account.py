"""
Provision a dedicated developer staging account.

Creates (a) a Firebase Auth user and (b) a matching `users` row in the
PostgreSQL staging database, so the developer can log in to the AdminPanel
with their own email + password.

SAFETY MODEL (read this before running)
----------------------------------------
* The database target is taken from DATABASE_URL and MUST contain the string
  "staging" in the database name. The script aborts otherwise, so it cannot
  write to the production database by accident.
* The Firebase project is shared with production. A Firebase user created here
  exists globally, but production login still requires a matching `users` row
  in the PRODUCTION database, which this script never writes to. A developer
  account therefore cannot log into production.
* Rows are created with is_test_account=True so they are identifiable in
  staging data and can be revoked in one step.
* `--dry-run` is the default. Pass `--apply` to actually write.

Usage
-----
    python scripts/provision_dev_account.py \
        --email dev.teja@mrcet.intelliattend.com \
        --name "Teja" \
        --role faculty \
        --password 'StrongPass!2026'

Then run it inside the api-staging container (it needs the service account
key and the staging DATABASE_URL):

    docker cp backend/scripts/provision_dev_account.py intelliattend-api-staging:/tmp/
    docker exec -e DEV_ACCT_PASSWORD='...' intelliattend-api-staging \
        python /tmp/provision_dev_account.py --email ... --apply
"""

import argparse
import asyncio
import os
import re
import secrets
import string
import sys

import firebase_admin
from firebase_admin import auth as firebase_auth
from firebase_admin import credentials
from sqlalchemy import select

from app.core.database import get_session_factory
from app.models.user import User

# Role values allowed by the ck_users_role CHECK constraint.
VALID_ROLES = {
    "student",
    "faculty",
    "admin",
    "super_admin",
    "hod",
    "principal",
    "board",
    "watchman",
    "infrastructure_admin",
}

# Roles the AdminPanel login screen accepts (Login.tsx).
PANEL_ROLES = {"admin", "super_admin", "faculty", "student", "hod", "principal"}

# Clearance axis assigned per role; "academic" for teaching roles, "infra"
# for administrative roles. Mirrors the DB-role override in
# app/core/rbac/clearance.py so tokens work even without custom claims.
ACADEMIC_ROLES = {"student", "faculty", "hod", "principal"}
INFRA_ROLES = {"admin", "super_admin", "infrastructure_admin"}


def _fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(1)


def validate_database_target() -> str:
    """Abort unless DATABASE_URL points at a staging database."""
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        _fail("DATABASE_URL is not set. Run this inside the api-staging container.")

    # Extract the database name (last path segment of the URL).
    db_name = url.rsplit("/", 1)[-1].split("?", 1)[0]
    if "staging" not in db_name.lower():
        _fail(
            f"REFUSING TO WRITE: DATABASE_URL points at '{db_name}', "
            "which does not look like a staging database. "
            "This script must never touch production."
        )
    return db_name


def generate_password() -> str:
    """Generate a password satisfying validate_password_strength()."""
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*"
    while True:
        candidate = "".join(secrets.choice(alphabet) for _ in range(16))
        if (
            len(candidate) >= 8
            and re.search(r"[A-Z]", candidate)
            and re.search(r"[a-z]", candidate)
            and re.search(r"\d", candidate)
            and re.search(r"[!@#$%^&*]", candidate)
        ):
            return candidate


def init_firebase() -> None:
    cred_path = (
        os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
        or "/app/hostbackend/serviceAccountKey.json"
    )
    if not os.path.isfile(cred_path):
        _fail(f"Firebase service account key not found at {cred_path}")
    if not firebase_admin._apps:
        firebase_admin.initialize_app(credentials.Certificate(cred_path))


async def find_existing_user(email: str):
    factory = get_session_factory()
    async with factory() as session:
        result = await session.execute(select(User).where(User.email == email))
        return result.scalar_one_or_none()


async def upsert_user_row(
    email: str,
    name: str,
    role: str,
    institution_id: str | None,
    department_id: str | None,
    firebase_uid: str,
) -> str:
    """Create or update the users row for this developer. Returns 'created' or 'updated'."""
    factory = get_session_factory()
    async with factory() as session:
        result = await session.execute(select(User).where(User.email == email))
        user = result.scalar_one_or_none()

        if user is not None:
            # Existing staging account - update it in place so re-running the
            # script is idempotent (the users.id primary key is the email).
            user.name = name
            user.role = role
            user.firebase_uid = firebase_uid
            user.auth_status = "active"
            user.is_test_account = True
            user.is_active = True
            if institution_id is not None:
                user.institution_id = institution_id
            if department_id is not None:
                user.department_id = department_id
            action = "updated"
        else:
            # users.id follows the repo convention of using the email as the id.
            user = User(
                id=email,
                email=email,
                name=name,
                role=role,
                firebase_uid=firebase_uid,
                auth_status="active",
                first_login_completed=False,
                is_test_account=True,
                is_active=True,
                institution_id=institution_id,
                department_id=department_id,
            )
            session.add(user)
            action = "created"

        await session.commit()
        return action


async def main() -> None:
    parser = argparse.ArgumentParser(description="Provision a developer staging account.")
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument(
        "--role",
        required=True,
        choices=sorted(VALID_ROLES),
        help="Role stored in the users table (drives RBAC permissions).",
    )
    parser.add_argument("--institution-id", default="mrcet")
    parser.add_argument("--department-id", default=None)
    parser.add_argument(
        "--password",
        default=None,
        help="Initial password. Generated automatically if omitted.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually write. Without this flag the script only prints a plan.",
    )
    args = parser.parse_args()

    email = args.email.strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        _fail(f"Invalid email address: {email}")
    if args.role not in PANEL_ROLES:
        print(
            f"WARNING: role '{args.role}' is valid in the database but the AdminPanel "
            "login screen only accepts admin, super_admin, faculty, student, hod, principal.",
        )

    db_name = validate_database_target()
    init_firebase()

    password = args.password or generate_password()
    if len(password) < 8:
        _fail("Password must be at least 8 characters.")

    print("=" * 72)
    print("DEVELOPER ACCOUNT PROVISIONING PLAN")
    print("=" * 72)
    print(f"  target database : {db_name}")
    print(f"  email           : {email}")
    print(f"  name            : {args.name}")
    print(f"  role            : {args.role}")
    print(f"  institution     : {args.institution_id}")
    print(f"  department      : {args.department_id or '(none)'}")
    print("  test account    : True")
    print(f"  mode            : {'APPLY' if args.apply else 'DRY RUN (no writes)'}")

    existing = await find_existing_user(email)
    if existing:
        if existing.is_test_account:
            print(f"\n  NOTE: an existing developer test account was found (id={existing.id}).")
            print("        It will be updated in place (idempotent re-run).")
        else:
            print(
                f"\n  NOTE: a NON-test users row already exists for this email (id={existing.id})."
            )
            print("        It is a real account - it will NOT be modified.")
            _fail(
                f"REFUSING TO MODIFY the existing real account {existing.id}. "
                "Use a dedicated dev address (for example "
                "dev.<name>@mrcet.intelliattend.com)."
            )

    if not args.apply:
        print("\nDRY RUN complete - nothing was written. Re-run with --apply to provision.")
        return

    # ---- Firebase Auth user ----
    try:
        fb_user = firebase_auth.get_user_by_email(email)
        # SAFETY: the Firebase project is shared with production, so this email
        # may already belong to a real person's account. Only take over an
        # account that this script itself provisioned, i.e. one whose staging
        # users row is flagged is_test_account. Never reset the password of a
        # real (non-test) account.
        if existing is None or not existing.is_test_account:
            _fail(
                f"REFUSING TO TOUCH an existing Firebase account for {email} "
                f"(uid={fb_user.uid}). It is not a developer test account, so it "
                "may belong to a real person in the shared Firebase project. "
                "Use a dedicated dev address (for example "
                "dev.<name>@mrcet.intelliattend.com)."
            )
        if existing.firebase_uid != fb_user.uid:
            _fail(
                f"REFUSING TO TOUCH {email}: the Firebase account (uid={fb_user.uid}) "
                f"does not match the uid recorded on the staging users row "
                f"({existing.firebase_uid})."
            )
        print(f"\n[1/2] Firebase user exists ({fb_user.uid}); updating password.")
        firebase_auth.update_user(fb_user.uid, password=password, display_name=args.name)
        firebase_uid = fb_user.uid
    except firebase_auth.UserNotFoundError:
        print(f"\n[1/2] Creating Firebase Auth user for {email} ...")
        fb_user = firebase_auth.create_user(
            email=email,
            password=password,
            display_name=args.name,
            email_verified=True,
        )
        firebase_uid = fb_user.uid

    # Custom claims so the token carries role/clearance even before the
    # first request resolves them from the database.
    if args.role in INFRA_ROLES:
        axis, level = "infra", 2
    else:
        axis, level = "academic", 1
    firebase_auth.set_custom_user_claims(
        firebase_uid,
        {
            "name": args.name,
            "role": args.role,
            "clearance_axis": axis,
            "clearance": level,
            "scopes": ["*"],
            "is_staff": args.role != "student",
            "email": email,
            "email_verified": True,
        },
    )

    # ---- PostgreSQL users row ----
    print(f"\n[2/2] Writing users row to {db_name} ...")
    action = await upsert_user_row(
        email=email,
        name=args.name,
        role=args.role,
        institution_id=args.institution_id,
        department_id=args.department_id,
        firebase_uid=firebase_uid,
    )

    print("\n" + "=" * 72)
    print("PROVISIONED OK")
    print("=" * 72)
    print(f"  firebase_uid : {firebase_uid}")
    print(f"  email        : {email}")
    print(f"  role         : {args.role}")
    print(f"  users row    : {action}")
    print(f"  password     : {password}")
    print(
        "\n  Hand the password to the developer through the password manager "
        "(never chat/email). They can change it after first login."
    )
    print(
        "  Production access: NONE - this account has no row in the production "
        "database, so production login returns 401."
    )


if __name__ == "__main__":
    asyncio.run(main())
