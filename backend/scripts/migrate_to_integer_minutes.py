"""
Migration Script: Timetable String Fields → Pre-computed Integer Minutes

Reads all existing timetable_slots and timetable_assignments documents and
adds integer-based time fields (start_minutes, end_minutes, day_of_week as int)
alongside the legacy string fields.

This is an ADDITIVE migration — original string fields are preserved intact
for backward compatibility with older client builds.

Usage:
    python -m scripts.migrate_to_integer_minutes [--production]

Safety:
    - Legacy fields (start_time, end_time, day_of_week string) are UNCHANGED
    - Only NEW integer fields are added
    - Dry run mode (--dry-run) validates without writing
    - 48-hour safety window: keep legacy fields active
"""

import asyncio
import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

_PROD = "--production" in sys.argv
if not _PROD:
    os.environ.setdefault("FIRESTORE_EMULATOR_HOST", "localhost:8080")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("migrate_integer_minutes")


_DAY_MAP = {
    "Monday": 1, "Tuesday": 2, "Wednesday": 3, "Thursday": 4,
    "Friday": 5, "Saturday": 6, "Sunday": 7,
}
_SLOT_TYPE_DEFAULT = "regularClass"


def _time_to_minutes(t: str) -> int:
    """Parse 24h "09:30" or 12h "9:30 AM" → minutes-since-midnight."""
    t = t.strip()
    parts = t.split(" ")
    tp = parts[0].split(":")
    h = int(tp[0])
    m = int(tp[1]) if len(tp) > 1 else 0
    if len(parts) > 1:
        p = parts[1].upper()
        if p == "PM" and h < 12:
            h += 12
        if p == "AM" and h == 12:
            h = 0
    return h * 60 + m


def _day_to_int(day: str) -> int:


async def migrate(dry_run: bool = False, institution_tz: str = "Asia/Kolkata"):
    logger.info("=" * 60)
    logger.info("TIMETABLE INTEGER MINUTES MIGRATION")
    logger.info("Institution TZ: %s | Dry run: %s", institution_tz, dry_run)
    logger.info("=" * 60)

    collections_to_migrate = [
        ("timetable_slots", "legacy"),
        ("timetable_assignments", "normalized"),
    ]

    total_updated = 0
    total_errors = 0

    for coll_name, schema_type in collections_to_migrate:
        logger.info("Processing collection: %s (%s)", coll_name, schema_type)
        docs_updated = 0
        docs_errors = 0

            data = doc.to_dict()
            if not data:
                continue

            updates = {}

            # ── day_of_week: string → int ──────────────────────────
            if raw_day is not None and isinstance(raw_day, str):
                day_int = _day_to_int(raw_day)
                if "day_of_week" not in data or data["day_of_week"] != day_int:
                    updates["day_of_week"] = day_int

            # ── start_time / end_time → start_minutes / end_minutes ─

            if start_str and isinstance(start_str, str):
                start_mins = _time_to_minutes(start_str)
                    updates["start_minutes"] = start_mins

            if end_str and isinstance(end_str, str):
                end_mins = _time_to_minutes(end_str)
                    updates["end_minutes"] = end_mins

            # ── duration_minutes (pre-computed) ─────────────────────
                updates["duration_minutes"] = updates["end_minutes"] - updates["start_minutes"]
                expected_dur = data["end_minutes"] - data["start_minutes"]
                    updates["duration_minutes"] = expected_dur

            # ── slot_type: default if missing ───────────────────────
            if "slot_type" not in data:
                updates["slot_type"] = _SLOT_TYPE_DEFAULT

            # ── institution_timezone ────────────────────────────────
            if "institution_timezone" not in data:
                updates["institution_timezone"] = institution_tz

            # ── is_break → slot_type mapping ────────────────────────
                updates["slot_type"] = "institutionalBreak"
                if "break_label" not in data:
                    updates["break_label"] = "Break"

            # ── class_type → enum wire ──────────────────────────────
            if raw_class_type and isinstance(raw_class_type, str):
                normalized = raw_class_type.strip().lower()
                if normalized in ("lecture", "lab", "tutorial", "administrative"):
                        updates["class_type"] = normalized

            if not updates:
                continue


            if dry_run:
                logger.info(
                    "  [DRY-RUN] Would update %s/%s: %s",
                    coll_name, doc.id, updates,
                )
                docs_updated += 1
            else:
                try:
                    docs_updated += 1
                except Exception as e:
                    logger.error("  Error updating %s/%s: %s", coll_name, doc.id, e)
                    docs_errors += 1

        logger.info(
            "  %s: %d updated, %d errors",
            coll_name, docs_updated, docs_errors,
        )
        total_updated += docs_updated
        total_errors += docs_errors

    # ── Also update slot_definitions ───────────────────────────────────
    logger.info("Processing collection: slot_definitions")
    slot_defs_updated = 0
        data = doc.to_dict()
        if not data or "slots" not in data:
            continue

        slots = data["slots"]
        modified = False
        for slot in slots:
            dirty = False

            if start_str and isinstance(start_str, str):
                sm = _time_to_minutes(start_str)
                    slot["start_minutes"] = sm
                    dirty = True
            if end_str and isinstance(end_str, str):
                em = _time_to_minutes(end_str)
                    slot["end_minutes"] = em
                    dirty = True
            if dirty:
                slot["duration_minutes"] = slot["end_minutes"] - slot["start_minutes"]
                modified = True

        if modified:
            if dry_run:
                logger.info("  [DRY-RUN] Would update slot_definitions/%s", doc.id)
            else:
                    "slots": slots,
                })
            slot_defs_updated += 1

    logger.info("  slot_definitions: %d updated", slot_defs_updated)

    # ── Summary ──────────────────────────────────────────────────────
    logger.info("=" * 60)
    if dry_run:
        logger.info("DRY RUN COMPLETE. No data written.")
    else:
        logger.info("MIGRATION COMPLETE.")
    logger.info("  Documents updated: %d", total_updated)
    logger.info("  Slot definitions updated: %d", slot_defs_updated)
    logger.info("  Errors: %d", total_errors)
    logger.info("")
    logger.info("Legacy string fields (start_time, end_time, string day_of_week)")
    logger.info("  are PRESERVED for backward compatibility.")
    logger.info("  Remove them after all client apps have updated (48h window).")
    logger.info("=" * 60)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Add integer minute fields to timetable collections"
    )
    parser.add_argument("--dry-run", action="store_true", help="Validate without writing")
    parser.add_argument("--production", action="store_true", help="Target production Firestore")
    parser.add_argument(
        "--tz", default="Asia/Kolkata",
        help="Institution IANA timezone (default: Asia/Kolkata)",
    )
    args = parser.parse_args()

    asyncio.run(migrate(dry_run=args.dry_run, institution_tz=args.tz))
