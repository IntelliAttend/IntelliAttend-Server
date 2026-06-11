"""
Custom Claims Provisioning Utility — Phase 2: Backend Security Gateway.

Reads administrative users from Firestore and maps their roles to Firebase
Custom Claims with clearance_axis, scopes, and clearance level.

Usage:
    cd backend && python -m scripts.provision_admin_claims
    cd backend && python -m scripts.provision_admin_claims --uid <specific-uid>
    cd backend && python -m scripts.provision_admin_claims --dry-run

Axis mapping:
    super_admin           → infra    (clearance=3, all scopes)
    admin                 → academic (clearance=2, academic+read scopes)
    security_admin        → security (clearance=3, security scopes)
    infrastructure_admin  → infra    (clearance=2, infra scopes)
    hod                   → academic (clearance=2, academic scopes)
    faculty               → academic (clearance=1, readonly scopes)
"""

import argparse
import asyncio
import logging
import sys

from firebase_admin import auth as firebase_auth
from google.cloud.firestore import FieldFilter

from app.core.firebase import db, initialize_firebase

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger("claims_provisioner")

# ── Clearance axis:scopes mappings ─────────────────────────────────────────

AXIS_CONFIG = {
    "infra": {
        "clearance": 3,
        "scopes": [
            "rooms:read",
            "rooms:write",
            "timetable:read",
            "timetable:write",
            "students:read",
            "faculty:read",
            "sessions:read",
            "attendance:read",
            "attendance:approve",
            "settings:read",
            "settings:write",
        ],
    },
    "security": {
        "clearance": 3,
        "scopes": [
            "sessions:read",
            "attendance:read",
            "attendance:approve",
            "settings:read",
        ],
    },
    "academic_full": {
        "clearance": 2,
        "scopes": [
            "students:read",
            "faculty:read",
            "sessions:read",
            "attendance:read",
            "attendance:approve",
            "settings:read",
            "timetable:read",
        ],
    },
    "academic_readonly": {
        "clearance": 1,
        "scopes": [
            "students:read",
            "faculty:read",
            "sessions:read",
            "attendance:read",
            "timetable:read",
        ],
    },
}

# Role → clearance axis mapping
ROLE_MAP = {
    "super_admin": ("infra", "infra"),
    "infrastructure_admin": ("infra", "infra"),
    "security_admin": ("security", "security"),
    "admin": ("academic", "academic_full"),
    "hod": ("academic", "academic_full"),
    "faculty": ("academic", "academic_readonly"),
}


def build_claims(role: str) -> dict | None:
    """Build Custom Claims payload for a given role.

    Returns None if the role is not an administrative role.
    """
    axis_config = ROLE_MAP.get(role)
    if axis_config is None:
        return None

    axis_name, config_key = axis_config
    config = AXIS_CONFIG[config_key]

    return {
        "clearance_axis": axis_name,
        "is_staff": True,
        "clearance": config["clearance"],
        "scopes": config["scopes"],
    }


async def provision_user(uid: str, email: str, role: str, dry_run: bool = False) -> bool:
    """Set Custom Claims for a single user.

    Returns True if claims were set, False if skipped.
    """
    claims = build_claims(role)
    if claims is None:
        logger.info("  SKIP %s (%s) — non-admin role '%s'", email, uid, role)
        return False

    if dry_run:
        logger.info(
            "  [DRY-RUN] WOULD SET claims for %s (%s): "
            "axis=%s clearance=%d scopes=%d",
            email, uid, claims["clearance_axis"], claims["clearance"], len(claims["scopes"]),
        )
        return True

    try:
        firebase_auth.set_custom_user_claims(uid, claims)
        logger.info(
            "  ✅ SET claims for %s (%s): axis=%s clearance=%d scopes=%d",
            email, uid, claims["clearance_axis"], claims["clearance"], len(claims["scopes"]),
        )
        return True
    except Exception as e:
        logger.error("  ❌ FAILED to set claims for %s (%s): %s", email, uid, e)
        return False


async def provision_admins(dry_run: bool = False, specific_uid: str | None = None):
    """Query Firestore for admin users and provision Custom Claims."""
    initialize_firebase()

    if specific_uid:
        # Provision a single user by UID
        try:
            fb_user = firebase_auth.get_user(specific_uid)
            uid = fb_user.uid
            email = fb_user.email or "unknown"
        except Exception as e:
            logger.error("Firebase user lookup failed for uid=%s: %s", specific_uid, e)
            return

        # Look up their role from Firestore
        user_query = (
            db.collection("users")
            .where(filter=FieldFilter("firebase_uid", "==", uid))
            .limit(1)
            .stream()
        )
        role = None
        async for doc in user_query:
            role = doc.to_dict().get("role", "")
            break

        if not role:
            # Try direct doc lookup by ID (for students where ID = roll number)
            user_doc = await db.collection("users").document(uid).get()
            if user_doc.exists:
                role = user_doc.to_dict().get("role", "")
            else:
                role = "student"

        await provision_user(uid, email, role, dry_run)
        return

    # Batch provision: query all users with admin roles
    admin_roles = list(ROLE_MAP.keys())
    total = 0
    success = 0
    skipped = 0

    for role in admin_roles:
        query = (
            db.collection("users")
            .where(filter=FieldFilter("role", "==", role))
            .stream()
        )
        async for doc in query:
            total += 1
            user_data = doc.to_dict()
            uid = user_data.get("firebase_uid") or doc.id
            email = user_data.get("email", "unknown")

            # Validate that it's a real Firebase Auth user before setting claims
            try:
                firebase_auth.get_user(uid)
            except firebase_auth.UserNotFoundError:
                logger.warning("  ⚠️  SKIP %s (%s) — no Firebase Auth user found", email, uid)
                skipped += 1
                continue
            except Exception as e:
                logger.warning("  ⚠️  SKIP %s (%s) — lookup error: %s", email, uid, e)
                skipped += 1
                continue

            if await provision_user(uid, email, role, dry_run):
                success += 1

    logger.info(
        "─── Summary: %d processed, %d succeeded, %d skipped (dry_run=%s) ───",
        total, success, skipped, dry_run,
    )


def main():
    parser = argparse.ArgumentParser(description="Provision Firebase Custom Claims for admin users")
    parser.add_argument("--uid", type=str, help="Provision a single user by Firebase UID")
    parser.add_argument("--dry-run", action="store_true", help="Print what would be done without executing")
    args = parser.parse_args()

    asyncio.run(provision_admins(dry_run=args.dry_run, specific_uid=args.uid))


if __name__ == "__main__":
    main()
