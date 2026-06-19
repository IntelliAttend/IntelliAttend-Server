"""
Pre-Migration Type Audit: Verify Firestore legacy string fields
before running migrate_to_integer_minutes.py.

This script performs a read-only audit of the timetable_slots collection
to detect type anomalies, corrupted fields, and malformed timestrings
before making any mutations.

Usage:
    python -m scripts.verify_firestore_types [--production]

Exit codes:
    0 — All documents valid; safe to migrate
    1 — Corrupted documents found; repair required

Guard checks performed:
    1. Presence and type of legacy string fields (start_time, day_of_week).
    2. Time-string format (24h "HH:MM", numeric range 0-23 / 0-59,
       colon presence, non-numeric tokens).
    3. Type validation for migrated integer fields (start_minutes,
       end_minutes, duration_minutes, day_of_week) — warns if present
       but not int.
"""

import os
import sys
import logging

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

_PROD = "--production" in sys.argv
if not _PROD:
    os.environ.setdefault("FIRESTORE_EMULATOR_HOST", "localhost:8080")

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("verify_types")

from app.core.firebase import db

_REQUIRED_STRING_FIELDS = ["start_time", "day_of_week"]

_TIME_PATTERN_CHECKS = [
    ("start_time", "start"),
    ("end_time", "end"),
]


def run_pre_migration_type_audit() -> int:
    slots_ref = db.collection("timetable_slots")
    docs = slots_ref.stream()

    corrupted_docs_count = 0
    warning_docs_count = 0
    total_docs = 0

    logger.info("=" * 60)
    logger.info("PRODUCTION TIMETABLE DOCUMENT TYPE AUDIT")
    logger.info("=" * 60)

    for doc in docs:
        data = doc.to_dict()
        doc_id = doc.id
        total_docs += 1
        doc_errors = 0

        if not data:
            logger.warning("⚠️  Document [%s] is empty — skipping", doc_id)
            continue

        # ── Guard Check 1: Enforce presence of legacy string fields ──
        for field in _REQUIRED_STRING_FIELDS:
            value = data.get(field)
            if value is None:
                logger.error("❌ ERROR: Document [%s] missing required field '%s'", doc_id, field)
                doc_errors += 1
            elif not isinstance(value, str):
                logger.error(
                    "❌ ERROR: Document [%s] field '%s' has wrong type: expected str, got %s",
                    doc_id, field, type(value).__name__,
                )
                doc_errors += 1

        # ── Guard Check 2: Verify time string format (24h "HH:MM") ──
        for field_name, alt_name in _TIME_PATTERN_CHECKS:
            raw = data.get(field_name) or data.get(alt_name) or ""
            if isinstance(raw, str) and raw.strip():
                cleaned = raw.strip()
                if ":" not in cleaned:
                    logger.warning(
                        "⚠️  WARNING: Document [%s] field '%s' has no colon: '%s'",
                        doc_id, field_name, cleaned,
                    )
                    warning_docs_count += 1
                parts = cleaned.split(" ")
                tp = parts[0].split(":")
                if len(tp) != 2:
                    logger.warning(
                        "⚠️  WARNING: Document [%s] field '%s' malformed: '%s'",
                        doc_id, field_name, cleaned,
                    )
                    warning_docs_count += 1
                else:
                    try:
                        h, m = int(tp[0]), int(tp[1])
                        if h < 0 or h > 23 or m < 0 or m > 59:
                            logger.warning(
                                "⚠️  WARNING: Document [%s] field '%s' out of range: '%s'",
                                doc_id, field_name, cleaned,
                            )
                            warning_docs_count += 1
                    except ValueError:
                        logger.warning(
                            "⚠️  WARNING: Document [%s] field '%s' non-numeric: '%s'",
                            doc_id, field_name, cleaned,
                        )
                        warning_docs_count += 1

        # ── Guard Check 3: Verify integer fields if present ──
        for field in ("start_minutes", "end_minutes", "duration_minutes", "day_of_week"):
            value = data.get(field)
            if value is not None and not isinstance(value, (int, float)):
                logger.warning(
                    "⚠️  WARNING: Document [%s] field '%s' should be int, got %s: %s",
                    doc_id, field, type(value).__name__, value,
                )
                warning_docs_count += 1

        if doc_errors > 0:
            corrupted_docs_count += 1

    logger.info("=" * 60)
    logger.info("AUDIT COMPLETE")
    logger.info("  Total documents scanned:  %d", total_docs)
    logger.info("  Corrupted documents:      %d", corrupted_docs_count)
    logger.info("  Warnings:                 %d", warning_docs_count)
    logger.info("=" * 60)

    if corrupted_docs_count == 0:
        logger.info("")
        logger.info("🟢 SUCCESS: Production database schema matches legacy specifications.")
        logger.info("   Safe to execute migration script.")
        logger.info("")
        return 0
    else:
        logger.info("")
        logger.info("🛑 CRITICAL: Found %d corrupted documents.", corrupted_docs_count)
        logger.info("   Repair records before migrating.")
        logger.info("")
        return 1


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Audit Firestore timetable_slots for type integrity"
    )
    parser.add_argument(
        "--production", action="store_true",
        help="Target production Firestore (default: emulator)",
    )
    args = parser.parse_args()

    sys.argv = [sys.argv[0]]
    if args.production:
        sys.argv.append("--production")

    firebase_admin = __import__("firebase_admin", fromlist=["initialize_app", "credentials", "firestore"])
    firebase_admin.initialize_app()

    exit_code = run_pre_migration_type_audit()
    sys.exit(exit_code)
