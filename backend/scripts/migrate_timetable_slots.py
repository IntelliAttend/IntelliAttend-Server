"""
Migration Script: timetable_slots → slot_definitions + timetable_assignments

Reads all existing timetable_slots documents and migrates them to the
new normalized schema:

  timetable_slots (OLD)          →  slot_definitions/{institution} (NEW)
                                  + timetable_assignments/{docId} (NEW)

Migration is additive — old timetable_slots collection is preserved
intact for rollback. Only the new collections are created.

Usage:
    python -m scripts.migrate_timetable_slots [--institution INSTITUTION_ID]

Output:
    - slot_definitions/{institution}: Universal time grid
    - timetable_assignments/{old_doc_id}: Per-section assignments
    - Prints summary of what was migrated
"""

import asyncio
import logging
import os
import sys
from collections import OrderedDict
from datetime import datetime

# Ensure backend is on the path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# Configure firebase early
# Default to emulator for local dev; skip when --production flag is passed
_PRODUCTION_MODE = "--production" in sys.argv
if not _PRODUCTION_MODE:
    os.environ.setdefault("FIRESTORE_EMULATOR_HOST", "localhost:8080")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("migration")

from google.cloud.firestore import FieldFilter

from app.core.firebase import db, SERVER_TIMESTAMP


def _time_to_minutes(t: str) -> int:
    parts = t.split(":")
    return int(parts[0]) * 60 + int(parts[1])


async def migrate(institution_id: str = "default", dry_run: bool = False):
    logger.info("=" * 60)
    logger.info("TIMETABLE SLOTS MIGRATION")
    logger.info("Institution: %s | Dry run: %s", institution_id, dry_run)
    logger.info("=" * 60)

    # ── Step 1: Scan all existing timetable_slots ─────────────────────────
    logger.info("Step 1: Scanning existing timetable_slots...")
    old_docs = []
    async for doc in db.collection("timetable_slots").stream():
        old_docs.append({"id": doc.id, **doc.to_dict()})

    logger.info("  Found %d existing timetable_slots documents.", len(old_docs))

    if not old_docs:
        logger.info("  Nothing to migrate. Exiting.")
        return

    # ── Step 2: Extract unique time pairs ─────────────────────────────────
    logger.info("Step 2: Extracting unique time blocks...")
    time_blocks: OrderedDict[tuple[int, int, bool], str] = OrderedDict()
    # Map from each old doc to the slot definition key
    doc_to_slot_key: dict[str, str] = {}

    for doc in old_docs:
        start = doc.get("start_time", "")
        end = doc.get("end_time", "")
        is_lab = doc.get("is_lab", False)
        if not start or not end:
            logger.warning("  Skipping doc %s: missing start_time or end_time", doc["id"])
            continue
        key = (_time_to_minutes(start), _time_to_minutes(end), bool(is_lab))
        if key not in time_blocks:
            # Generate human-readable ID: e.g. "P1", "P2", "L1" (lab)
            prefix = "L" if is_lab else "P"
            idx = len([k for k in time_blocks.keys() if (k[2] == is_lab)]) + 1
            time_blocks[key] = f"{prefix}{idx}"
        doc_to_slot_key[doc["id"]] = time_blocks[key]

    logger.info("  Found %d unique time blocks:", len(time_blocks))
    for (start_min, end_min, is_lab), slot_id in time_blocks.items():
        start_h, start_m = divmod(start_min, 60)
        end_h, end_m = divmod(end_min, 60)
        label = "Lab" if is_lab else "Period"
        logger.info(
            "    %s → %s (%02d:%02d - %02d:%02d)%s",
            slot_id, label, start_h, start_m, end_h, end_m,
            " [LAB]" if is_lab else "",
        )

    # ── Step 3: Create or update slot_definitions ─────────────────────────
    logger.info("Step 3: Creating/updating slot_definitions/%s...", institution_id)

    existing_defs = await db.collection("slot_definitions").document(institution_id).get()
    if existing_defs.exists:
        existing_slots = existing_defs.to_dict().get("slots", [])
        logger.info("  slot_definitions already exists with %d slots.", len(existing_slots))
        existing_map = {s["id"]: s for s in existing_slots}
        # Merge: keep existing, add any new slots not present
        new_slots = list(existing_slots)
        new_ids = set(existing_map.keys())
        for (start_min, end_min, is_lab), slot_id in time_blocks.items():
            if slot_id not in new_ids:
                start_h, start_m = divmod(start_min, 60)
                end_h, end_m = divmod(end_min, 60)
                new_slots.append({
                    "id": slot_id,
                    "label": "Lab Block" if is_lab else f"Period {slot_id[1:]}",
                    "start": f"{start_h:02d}:{start_m:02d}",
                    "end": f"{end_h:02d}:{end_m:02d}",
                    "isBreak": False,
                    "isLab": is_lab,
                })
                new_ids.add(slot_id)
        slots_data = {"slots": new_slots, "updated_at": SERVER_TIMESTAMP}
    else:
        new_slots = []
        for (start_min, end_min, is_lab), slot_id in time_blocks.items():
            start_h, start_m = divmod(start_min, 60)
            end_h, end_m = divmod(end_min, 60)
            new_slots.append({
                "id": slot_id,
                "label": "Lab Block" if is_lab else f"Period {slot_id[1:]}",
                "start": f"{start_h:02d}:{start_m:02d}",
                "end": f"{end_h:02d}:{end_m:02d}",
                "isBreak": False,
                "isLab": is_lab,
            })
        slots_data = {"slots": new_slots, "updated_at": SERVER_TIMESTAMP}

    if not dry_run:
        await db.collection("slot_definitions").document(institution_id).set(
            slots_data, merge=True
        )
        logger.info("  slot_definitions written with %d slots.", len(slots_data["slots"]))

    # ── Step 4: Create timetable_assignments ──────────────────────────────
    logger.info("Step 4: Creating timetable_assignments...")
    created = 0
    skipped = 0
    errors = 0

    for doc in old_docs:
        doc_id = doc["id"]
        slot_key = doc_to_slot_key.get(doc_id)
        if not slot_key:
            errors += 1
            continue

        # Check if assignment already exists
        existing_assignment = await db.collection("timetable_assignments").document(doc_id).get()
        if existing_assignment.exists:
            skipped += 1
            continue

        assignment_data = {
            "section_id": doc.get("section_id", ""),
            "day_of_week": doc.get("day_of_week", doc.get("day", "")),
            "slot_id": slot_key,
            "subject_id": doc.get("subject_id", ""),
            "subject_name": doc.get("subject_name", ""),
            "classroom_id": doc.get("classroom_id", ""),
            "faculty_emails": doc.get("faculty_emails", []),
            "faculty_id": doc.get("faculty_id", ""),
            "faculty_name": doc.get("faculty_name", ""),
            "class_type": "Lab" if doc.get("is_lab") else "Lecture",
            "is_lab": bool(doc.get("is_lab", False)),
            "created_at": SERVER_TIMESTAMP,
            "migrated_from": "timetable_slots",
            "migrated_at": SERVER_TIMESTAMP,
        }

        if not dry_run:
            try:
                await db.collection("timetable_assignments").document(doc_id).set(assignment_data)
                created += 1
            except Exception as e:
                logger.error("  Failed to create assignment %s: %s", doc_id, e)
                errors += 1
        else:
            created += 1

    logger.info("  Created: %d | Skipped (already exists): %d | Errors: %d", created, skipped, errors)

    # ── Summary ────────────────────────────────────────────────────────────
    logger.info("=" * 60)
    if dry_run:
        logger.info("DRY RUN COMPLETE. No data written.")
    else:
        logger.info("MIGRATION COMPLETE.")
    logger.info("  Old timetable_slots collection: UNCHANGED (%d docs)", len(old_docs))
    logger.info("  New slot_definitions/%s: %d slots", institution_id, len(slots_data["slots"]))
    logger.info("  New timetable_assignments: %d docs", created)
    logger.info("")
    logger.info("Next steps:")
    logger.info("  1. Verify data in slot_definitions/%s", institution_id)
    logger.info("  2. Add break slots (lunch, tea) to slot_definitions manually")
    logger.info("  3. Deploy backend code updates")
    logger.info("  4. After all clients updated, remove timetable_slots collection")
    logger.info("=" * 60)

    return {
        "institution": institution_id,
        "old_docs_found": len(old_docs),
        "unique_time_blocks": len(time_blocks),
        "assignments_created": created,
        "assignments_skipped": skipped,
        "errors": errors,
        "dry_run": dry_run,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Migrate timetable_slots to normalized schema")
    parser.add_argument("--institution", default="default", help="Institution ID")
    parser.add_argument("--dry-run", action="store_true", help="Scan only, don't write")
    parser.add_argument("--production", action="store_true", help="Run against production Firestore (not emulator)")
    args = parser.parse_args()

    result = asyncio.run(migrate(institution_id=args.institution, dry_run=args.dry_run))
    if result and result.get("dry_run"):
        print("\nRun without --dry-run to execute the migration.")
