"""
Bulk provision Firebase Auth accounts for all users in PostgreSQL.

Uses psql subprocess (instead of psycopg2) because the remote PostgreSQL
host is reachable via psql but not Python socket directly.

For each user:
  1. Create Firebase Auth account (email + random password)
  2. If already exists, update password
  3. Capture auto-generated Firebase UID
  4. Send password reset email
  5. Update PostgreSQL with real Firebase UID
  6. Set auth_status = 'pending'

Outputs: provisioning_report.csv with credentials.
"""

import argparse
import asyncio
import csv
import logging
import os
import secrets
import string
import subprocess

import firebase_admin
from firebase_admin import auth as firebase_auth
from firebase_admin import credentials

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

PSQL = "/opt/homebrew/bin/psql"
PSQL_ENV = {
    "PGPASSWORD": "intelliattend_dev",
    "PGHOST": "192.168.0.11",
    "PGPORT": "5432",
    "PGUSER": "intelliattend",
    "PGDATABASE": "intelliattend",
}


def psql(command: str) -> list[list[str]]:
    """Run a SQL command via psql and return rows as a list of lists."""
    result = subprocess.run(
        [PSQL, "-A", "-t", "-F", "|", "-c", command],
        capture_output=True, text=True, timeout=30, env=PSQL_ENV,
    )
    if result.returncode != 0:
        raise RuntimeError(f"psql error: {result.stderr}")
    lines = [l.strip() for l in result.stdout.strip().split("\n") if l.strip()]
    return [l.split("|") for l in lines]


def psql_execute(command: str) -> int:
    """Execute a SQL command and return number of affected rows."""
    result = subprocess.run(
        [PSQL, "-c", command],
        capture_output=True, text=True, timeout=30, env=PSQL_ENV,
    )
    if result.returncode != 0:
        raise RuntimeError(f"psql error: {result.stderr}")
    # Parse "UPDATE 1" or "DELETE 5" from output
    for line in result.stdout.strip().split("\n"):
        line = line.strip()
        parts = line.split()
        if len(parts) == 2 and parts[0].upper() in ("UPDATE", "DELETE", "INSERT"):
            return int(parts[1])
    return 0


def generate_password(length: int = 16) -> str:
    """Generate a cryptographically random password."""
    alphabet = string.ascii_letters + string.digits + "!@#$%"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def init_firebase() -> None:
    """Initialize Firebase Admin SDK."""
    key_path = os.getenv(
        "FIREBASE_KEY_PATH",
        os.path.join(os.path.dirname(__file__), "..", "serviceAccountKey.json"),
    )
    abs_path = os.path.abspath(key_path)
    if not os.path.exists(abs_path):
        raise FileNotFoundError(f"serviceAccountKey.json not found at {abs_path}")
    cred = credentials.Certificate(abs_path)
    firebase_admin.initialize_app(cred)
    logger.info("Firebase Admin SDK initialized")


def get_all_users() -> list[dict]:
    """Fetch all users from PostgreSQL via psql."""
    rows = psql("SELECT id, email, name, role, COALESCE(firebase_uid, '') FROM users ORDER BY id")
    users = [
        {
            "id": row[0],
            "email": row[1],
            "name": row[2] or "",
            "role": row[3],
            "firebase_uid": row[4] or "",
        }
        for row in rows
    ]
    logger.info("Fetched %d users from PostgreSQL", len(users))
    return users


def is_placeholder_uid(uid: str) -> bool:
    """Detect if a Firebase UID is an old placeholder like '23n31a6604_at_mrcet_ac_in'."""
    return "_at_" in uid or uid.startswith("dry_run")


def provision_user(email: str, name: str, password: str, old_firebase_uid: str = "") -> tuple[str, str]:
    """Create or update Firebase Auth user. Returns (firebase_uid, password_reset_link).

    If the user already exists in Firebase with a placeholder UID (like
    23n31a6604_at_mrcet_ac_in), delete and recreate to get a real auto-generated UID.
    """
    try:
        user = firebase_auth.create_user(email=email, password=password, display_name=name)
        logger.info("Created Firebase user: %s (UID: %s)", email, user.uid)
        firebase_uid = user.uid
    except firebase_auth.EmailAlreadyExistsError:
        existing = firebase_auth.get_user_by_email(email)
        if is_placeholder_uid(existing.uid) or is_placeholder_uid(old_firebase_uid):
            logger.info("Deleting placeholder user %s (UID: %s) to get real UID", email, existing.uid)
            firebase_auth.delete_user(existing.uid)
            user = firebase_auth.create_user(email=email, password=password, display_name=name)
            logger.info("Recreated Firebase user: %s (NEW UID: %s)", email, user.uid)
            firebase_uid = user.uid
        else:
            firebase_auth.update_user(existing.uid, password=password, display_name=name)
            logger.info("Updated Firebase user: %s (UID: %s)", email, existing.uid)
            firebase_uid = existing.uid
    except Exception as e:
        logger.error("Failed to provision %s: %s", email, e)
        raise

    try:
        reset_link = firebase_auth.generate_password_reset_link(email)
    except Exception as e:
        logger.warning("Failed to generate reset link for %s: %s", email, e)
        reset_link = ""

    return firebase_uid, reset_link


def update_user_in_db(user_id: str, firebase_uid: str) -> None:
    """Update firebase_uid and reset auth_status in PostgreSQL via psql."""
    psql_execute(
        f"UPDATE users SET firebase_uid = '{firebase_uid}', "
        f"auth_status = 'pending', first_login_completed = false "
        f"WHERE id = '{user_id}'"
    )


def clear_devices() -> None:
    """Delete all device records so everyone re-registers."""
    count = psql_execute("DELETE FROM devices")
    logger.info("Deleted %d device records", count)


async def main():
    parser = argparse.ArgumentParser(description="Bulk provision Firebase users")
    parser.add_argument("--csv", default="provisioning_report.csv", help="Output CSV path")
    parser.add_argument("--dry-run", action="store_true", help="Don't write to DB or Firebase")
    parser.add_argument("--clear-devices", action="store_true", default=True, help="Clear devices table")
    args = parser.parse_args()

    if args.dry_run:
        logger.info("DRY RUN MODE — no changes will be made")

    if not args.dry_run:
        init_firebase()

    users = get_all_users()
    logger.info("Total users to provision: %d", len(users))

    report_rows = []
    success_count = 0
    error_count = 0

    for i, user in enumerate(users, 1):
        email = user["email"]
        name = user["name"]
        user_id = user["id"]
        old_firebase_uid = user["firebase_uid"]

        logger.info("[%d/%d] Processing %s (%s)", i, len(users), email, user["role"])

        if args.dry_run:
            password = "DRY_RUN"
            firebase_uid = "dry_run_uid"
            reset_link = "dry_run_link"
        else:
            password = generate_password()
            try:
                firebase_uid, reset_link = provision_user(email, name, password, old_firebase_uid)
            except Exception as e:
                report_rows.append({
                    "user_id": user_id, "email": email, "role": user["role"],
                    "temporary_password": "ERROR", "firebase_uid": old_firebase_uid,
                    "password_reset_link": "", "status": f"error: {e}",
                })
                error_count += 1
                continue

        if not args.dry_run:
            update_user_in_db(user_id, firebase_uid)

        report_rows.append({
            "user_id": user_id, "email": email, "role": user["role"],
            "temporary_password": password if not args.dry_run else "DRY_RUN",
            "firebase_uid": firebase_uid if not args.dry_run else old_firebase_uid,
            "password_reset_link": reset_link if not args.dry_run else "",
            "status": "provisioned",
        })
        success_count += 1

        logger.info("  → UID: %s... | Password: set | Reset: %s",
                     firebase_uid[:16] if not args.dry_run else "dry",
                     "✓" if reset_link and not args.dry_run else "✗")

    if not args.dry_run and args.clear_devices:
        clear_devices()

    csv_path = os.path.abspath(args.csv)
    with open(csv_path, "w", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "user_id", "email", "role", "temporary_password",
                "firebase_uid", "password_reset_link", "status",
            ],
        )
        writer.writeheader()
        writer.writerows(report_rows)

    logger.info("=" * 60)
    logger.info("PROVISIONING COMPLETE")
    logger.info("  Success: %d", success_count)
    logger.info("  Errors:  %d", error_count)
    logger.info("  CSV:     %s", csv_path)
    logger.info("=" * 60)

    # Print first 5 and last 5 as summary
    logger.info("Sample entries (first 3):")
    for row in report_rows[:3]:
        logger.info("  %s | %s | %s", row["email"], row["role"], row["status"])
    logger.info("Sample entries (last 3):")
    for row in report_rows[-3:]:
        logger.info("  %s | %s | %s", row["email"], row["role"], row["status"])


if __name__ == "__main__":
    asyncio.run(main())
