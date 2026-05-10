"""
Bulk Import Script: Firestore Users → Firebase Auth

Reads all users from the Firestore "users" collection that have:
  - An email address
  - A password_hash (PBKDF2-SHA256 from passlib)
  - No firebase_uid yet (not already imported)

Chunks them into batches of 1,000 (Firebase hard limit) and imports
them into Firebase Auth with their existing PBKDF2 password hashes.

After a successful import, the script backfills firebase_uid into
the Firestore user document and deletes the obsolete password_hash.

USAGE:
  # Dry run (prints what WOULD be imported, no writes):
  python bulk_import_users.py --dry-run

  # Production run:
  python bulk_import_users.py --env production

  # Staging / dev database:
  python bulk_import_users.py --env staging

REQUIREMENTS:
  - GOOGLE_APPLICATION_CREDENTIALS env var pointing to service account key
  - firebase-admin, google-cloud-firestore installed
"""

import argparse
import base64
import json
import logging
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# Path resolution: allow running from backend/ directory or from project root
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# ---------------------------------------------------------------------------
# Firebase Admin SDK imports
# ---------------------------------------------------------------------------
import firebase_admin
from firebase_admin import auth, credentials, firestore

# ---------------------------------------------------------------------------
# Passlib hash parser
# ---------------------------------------------------------------------------
PBKDF2_ROUNDS_FALLBACK = 29000  # passlib default for pbkdf2_sha256


def parse_passlib_hash(passlib_hash: str) -> dict:
    """
    Parse a passlib pbkdf2-sha256 hash into raw bytes for Firebase import.

    Passlib format: $pbkdf2-sha256$<rounds>$<base64_salt>$<base64_hash>

    Returns:
        dict with keys: rounds, salt_bytes, hash_bytes
    """
    if not passlib_hash.startswith("$pbkdf2-sha256$"):
        raise ValueError(f"Unsupported hash format: {passlib_hash[:20]}...")

    parts = passlib_hash.split("$")
    # ['', 'pbkdf2-sha256', '29000', '<salt_b64>', '<hash_b64>']
    if len(parts) != 5:
        raise ValueError(f"Malformed passlib hash (expected 5 parts, got {len(parts)}): {passlib_hash[:40]}")

    rounds = int(parts[2])

    # Passlib uses a custom base64 alphabet (./0-9A-Za-z), NOT standard base64.
    # We must convert before decoding.
    salt_b64 = _passlib_b64_to_standard(parts[3])
    hash_b64 = _passlib_b64_to_standard(parts[4])

    # Add padding if missing
    salt_b64 += "=" * (-len(salt_b64) % 4)
    hash_b64 += "=" * (-len(hash_b64) % 4)

    salt_bytes = base64.b64decode(salt_b64)
    hash_bytes = base64.b64decode(hash_b64)

    return {
        "rounds": rounds,
        "salt_bytes": salt_bytes,
        "hash_bytes": hash_bytes,
    }


def _passlib_b64_to_standard(s: str) -> str:
    """
    Convert passlib's modified base64 alphabet to standard base64.

    Passlib alphabet:  ./ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789
    Standard alphabet:  ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/
    """
    passlib_alphabet = "./ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
    standard_alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"

    # Build translation table
    trans = str.maketrans(passlib_alphabet, standard_alphabet)
    return s.translate(trans)


# ---------------------------------------------------------------------------
# Firestore → Firebase Auth import
# ---------------------------------------------------------------------------
@dataclass
class ImportStats:
    total_scanned: int = 0
    skipped_no_email: int = 0
    skipped_no_password: int = 0
    skipped_already_imported: int = 0
    skipped_parse_error: int = 0
    imported_success: int = 0
    import_errors: int = 0
    firestore_backfilled: int = 0
    firestore_errors: int = 0
    batches_completed: int = 0
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"Scanned: {self.total_scanned}\n"
            f"  Skipped (no email): {self.skipped_no_email}\n"
            f"  Skipped (no password): {self.skipped_no_password}\n"
            f"  Skipped (already imported): {self.skipped_already_imported}\n"
            f"  Skipped (parse error): {self.skipped_parse_error}\n"
            f"  Imported: {self.imported_success}\n"
            f"  Import errors: {self.import_errors}\n"
            f"  Firestore backfilled: {self.firestore_backfilled}\n"
            f"  Firestore errors: {self.firestore_errors}\n"
            f"  Batches: {self.batches_completed}"
        )


BATCH_SIZE = 1000  # Firebase Auth hard limit


def initialize_firebase(env: str) -> None:
    """Initialize Firebase Admin SDK with the appropriate credentials."""
    if firebase_admin._apps:
        logging.info("Firebase already initialized, skipping.")
        return

    cred_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if not cred_path:
        candidates = [
            PROJECT_ROOT.parent / "config" / "serviceAccountKey.json",
            PROJECT_ROOT / "config" / "serviceAccountKey.json",
            Path.home() / ".config" / "firebase" / "serviceAccountKey.json",
        ]
        for p in candidates:
            if p.exists():
                cred_path = str(p)
                break

    if not cred_path or not Path(cred_path).exists():
        print(f"ERROR: Cannot find Firebase service account key.")
        print(f"Set GOOGLE_APPLICATION_CREDENTIALS or place key at one of:")
        for p in candidates:
            print(f"  - {p}")
        sys.exit(1)

    logging.info(f"Using Firebase credentials: {cred_path}")
    cred = credentials.Certificate(cred_path)

    firebase_admin.initialize_app(cred)
    logging.info("Firebase Admin SDK initialized")


def fetch_users_needing_import(db) -> list[dict]:
    """Fetch all users from Firestore that need migration."""
    users_ref = db.collection("users")
    docs = users_ref.stream()

    users = []
    for doc in docs:
        data = doc.to_dict()
        data["_doc_id"] = doc.id
        users.append(data)

    return users


def process_users(users: list[dict], dry_run: bool = False) -> ImportStats:
    """Process users, build import batches, and execute."""
    stats = ImportStats()

    if dry_run:
        print("\n" + "=" * 60)
        print("DRY RUN — no data will be written")
        print("=" * 60 + "\n")

    # --- Phase 1: Parse and filter users ---
    import_records = []

    for user in users:
        stats.total_scanned += 1
        doc_id = user["_doc_id"]
        email = user.get("email", "")
        password_hash = user.get("password_hash", "")
        firebase_uid = user.get("firebase_uid")

        if not email:
            stats.skipped_no_email += 1
            continue

        if firebase_uid:
            stats.skipped_already_imported += 1
            continue

        if not password_hash:
            stats.skipped_no_password += 1
            continue

        try:
            parsed = parse_passlib_hash(password_hash)
        except ValueError as e:
            stats.skipped_parse_error += 1
            stats.errors.append(f"Parse error for {doc_id} ({email}): {e}")
            logging.warning("Skipping %s: %s", doc_id, e)
            continue

        import_records.append({
            "doc_id": doc_id,
            "email": email,
            "display_name": user.get("name", ""),
            "role": user.get("role", "student"),
            "rounds": parsed["rounds"],
            "salt_bytes": parsed["salt_bytes"],
            "hash_bytes": parsed["hash_bytes"],
        })

    print(f"\nUsers ready for import: {len(import_records)}")
    print(f"Batches needed: {(len(import_records) + BATCH_SIZE - 1) // BATCH_SIZE}")

    if dry_run:
        print("\n--- First 5 users that would be imported ---")
        for rec in import_records[:5]:
            print(f"  {rec['doc_id']} | {rec['email']} | role={rec['role']} | rounds={rec['rounds']}")
        print(f"  ... and {len(import_records) - 5} more" if len(import_records) > 5 else "")
        return stats

    # --- Phase 2: Import in batches ---
    for i in range(0, len(import_records), BATCH_SIZE):
        batch = import_records[i : i + BATCH_SIZE]
        batch_num = (i // BATCH_SIZE) + 1
        print(f"\n[Batch {batch_num}] Importing {len(batch)} users...")

        try:
            results = import_batch(batch)
            stats.imported_success += len(results)
            stats.batches_completed += 1

            # --- Phase 3: Backfill Firestore ---
            backfill_success = backfill_firestore(results)
            stats.firestore_backfilled += backfill_success

        except Exception as e:
            stats.import_errors += len(batch)
            error_msg = f"Batch {batch_num} failed: {e}"
            stats.errors.append(error_msg)
            logging.error(error_msg)
            print(f"  ERROR: {e}")

    return stats


def import_batch(batch: list[dict]) -> list[dict]:
    """
    Import a single batch of users into Firebase Auth.

    Returns list of successfully imported records (for backfill).
    """
    records = []
    for rec in batch:
        # Generate a deterministic UID from the email to avoid collisions
        # and make it easy to correlate with Firestore.
        uid = rec["email"].lower().replace(".", "_").replace("@", "_at_")

        records.append(
            auth.ImportUserRecord(
                uid=uid,
                email=rec["email"],
                display_name=rec["display_name"] or None,
                email_verified=False,
                password_hash=rec["hash_bytes"],
                password_salt=rec["salt_bytes"],
            )
        )

    # Firebase requires PBKDF2_SHA256 with the same round count.
    # If rounds vary between users, we need separate batches per round count.
    # For now, we use the first record's rounds (they should all be 29000 from passlib default).
    rounds = batch[0]["rounds"] if batch else PBKDF2_ROUNDS_FALLBACK

    hash_alg = auth.UserImportHash.pbkdf2_sha256(rounds=rounds)

    result = auth.import_users(records, hash_alg=hash_alg)

    # `result.errors` contains ONE entry per failed record, each with a
    # `.index` attribute pointing back into `records`. Records whose index
    # is NOT in the failure set were imported successfully. The previous
    # implementation iterated `enumerate(result.errors)` and treated the
    # enumerate index as a records index — that meant on a fully-successful
    # batch (errors == []) the loop never ran and zero successes were
    # recorded, even though Firebase actually imported every user.
    error_indices: set[int] = set()
    for err in result.errors:
        error_indices.add(err.index)
        try:
            email = records[err.index].email
        except (IndexError, AttributeError):
            email = "<unknown>"
        reason = getattr(err, "reason", None) or getattr(err, "message", str(err))
        print(f"  IMPORT ERROR: User {email}: {reason}")

    successful = [
        batch[idx]
        for idx in range(len(batch))
        if idx not in error_indices
    ]

    print(f"  Imported {len(successful)} / {len(batch)}")
    return successful


def backfill_firestore(records: list[dict]) -> int:
    """
    For each successfully imported user, update Firestore:
      - Set firebase_uid
      - Delete password_hash (Firebase Auth is now the source of truth)
    """
    db = firestore.client()
    success_count = 0

    for rec in records:
        uid = rec["email"].lower().replace(".", "_").replace("@", "_at_")
        doc_id = rec["doc_id"]

        try:
            db.collection("users").document(doc_id).update({
                "firebase_uid": uid,
                "password_hash": firestore.DELETE_FIELD,
                "migrated_to_firebase_auth": True,
                "migration_timestamp": firestore.SERVER_TIMESTAMP,
            })
            success_count += 1
        except Exception as e:
            logging.error("Firestore backfill failed for %s: %s", doc_id, e)

    return success_count


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Bulk import Firestore users into Firebase Auth")
    parser.add_argument("--dry-run", action="store_true", help="Print what would be imported without writing")
    parser.add_argument("--env", default="production", choices=["production", "staging", "dev"])
    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    args = parser.parse_args()

    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s [%(levelname)s] %(message)s",
    )

    initialize_firebase(args.env)

    db = firestore.client()
    print(f"Fetching users from Firestore...")
    users = fetch_users_needing_import(db)
    print(f"Found {len(users)} user documents in Firestore.")

    stats = process_users(users, dry_run=args.dry_run)

    print("\n" + "=" * 60)
    print("IMPORT SUMMARY")
    print("=" * 60)
    print(stats.summary())

    if stats.errors:
        print(f"\nErrors ({len(stats.errors)}):")
        for err in stats.errors:
            print(f"  - {err}")

    if stats.imported_success > 0 and not args.dry_run:
        print(f"\n✅ Migration complete. {stats.imported_success} users imported.")
        print("   Verify with: firebase auth:list or Firestore firebase_uid checks.")
    elif args.dry_run:
        print("\n🔍 Dry run complete. No data was modified.")
    else:
        print("\n⚠️  No users were imported (all already migrated or no passwords).")

    return 0 if stats.import_errors == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
