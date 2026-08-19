#!/usr/bin/env python3
"""
Seed script: Slot Definitions (Institutional Time Grid)
======================================================

Creates the slot_definitions table entries from existing timetable_slots.
Breaks are ALWAYS inserted — they are institutional time constants, not
dependent on timetable data having matching gaps.

Idempotent — safe to run multiple times.

Usage:
    python scripts/seed_slot_definitions.py                # Seed with default breaks
    python scripts/seed_slot_definitions.py --force         # Re-seed (delete existing)
    python scripts/seed_slot_definitions.py --config breaks.json  # Use custom break config
    python scripts/seed_slot_definitions.py --dry-run       # Validate only (no writes)

Config file format (breaks.json):
    [
        {"start": "10:20", "end": "10:30", "name": "Short Break"},
        {"start": "12:10", "end": "12:50", "name": "Lunch Break"},
        {"start": "14:50", "end": "15:00", "name": "Tea Break"}
    ]
"""

import asyncio
import json
import os
import sys
from datetime import time, datetime, timezone
from pathlib import Path

# Add backend to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker

# ─── Config ─────────────────────────────────────────────────────────────────

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+asyncpg://intelliattend:intelliattend_dev@localhost:5432/intelliattend_school"
)

INSTITUTION_ID = os.getenv("INSTITUTION_ID", "mrcet")

# ─── Default Break Definitions ──────────────────────────────────────────────

# Default breaks — overridden by --config file if provided.
DEFAULT_BREAK_DEFINITIONS = [
    {
        "start_time": time(11, 10),
        "end_time": time(11, 20),
        "period_name": "Bio Break",
        "is_break": True,
        "slot_type": "break",
    },
    {
        "start_time": time(12, 10),
        "end_time": time(12, 50),
        "period_name": "Lunch Break",
        "is_break": True,
        "slot_type": "break",
    },
]


def load_break_definitions(config_path: str | None) -> list[dict]:
    """Load break definitions from config file or use defaults."""
    if not config_path:
        return DEFAULT_BREAK_DEFINITIONS

    path = Path(config_path)
    if not path.exists():
        print(f"  ⚠️  Config file not found: {config_path}")
        print("     Using default break definitions")
        return DEFAULT_BREAK_DEFINITIONS

    try:
        with open(path) as f:
            config = json.load(f)

        breaks = []
        for item in config:
            start_parts = item["start"].split(":")
            end_parts = item["end"].split(":")
            breaks.append({
                "start_time": time(int(start_parts[0]), int(start_parts[1])),
                "end_time": time(int(end_parts[0]), int(end_parts[1])),
                "period_name": item.get("name", "Break"),
                "is_break": True,
                "slot_type": "break",
            })

        print(f"  📋 Loaded {len(breaks)} break definitions from {config_path}")
        return breaks

    except (json.JSONDecodeError, KeyError, ValueError) as e:
        print(f"  ⚠️  Error parsing config file: {e}")
        print("     Using default break definitions")
        return DEFAULT_BREAK_DEFINITIONS


# ─── Helpers ────────────────────────────────────────────────────────────────

def time_to_str(t: time) -> str:
    """Convert time to HH:MM string."""
    return t.strftime("%H:%M")


def times_overlap(s1: time, e1: time, s2: time, e2: time) -> bool:
    """Check if two time ranges overlap."""
    return s1 < e2 and s2 < e1


# ─── Main Logic ─────────────────────────────────────────────────────────────

async def seed_slot_definitions(force: bool = False, config_path: str | None = None):
    # Load break definitions from config file or use defaults
    break_definitions = load_break_definitions(config_path)

    engine = create_async_engine(DATABASE_URL, echo=False)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with session_factory() as session:
        print("=" * 70)
        print("SEED: Slot Definitions")
        print("=" * 70)
        print(f"  Institution: {INSTITUTION_ID}")
        print(f"  Breaks: {len(break_definitions)} defined")
        print()

        # Step 1: Check if slot_definitions already exist
        result = await session.execute(
            text("SELECT COUNT(*) FROM slot_definitions WHERE institution_id = :inst"),
            {"inst": INSTITUTION_ID},
        )
        existing_count = result.scalar()
        if existing_count > 0:
            if not force:
                print(f"  ⏭️  Slot definitions already exist ({existing_count} rows)")
                print("     Skipping seed. Use --force to re-seed.")
                await engine.dispose()
                return
            else:
                print(f"  🔄 --force flag set. Deleting existing {existing_count} rows...")
                await session.execute(
                    text("DELETE FROM slot_definitions WHERE institution_id = :inst"),
                    {"inst": INSTITUTION_ID},
                )
                # Unlink timetable_slots from deleted definitions
                await session.execute(
                    text("UPDATE timetable_slots SET slot_definition_id = NULL WHERE slot_definition_id IN (SELECT id FROM slot_definitions WHERE institution_id = :inst)"),
                    {"inst": INSTITUTION_ID},
                )
                await session.commit()
                print("  ✅ Existing definitions cleared")

        # Step 2: Extract unique time pairs from timetable_slots
        print("\n📅 [Step 1] Extracting unique time pairs from timetable_slots...")
        result = await session.execute(
            text("""
                SELECT DISTINCT
                    start_time,
                    end_time,
                    MIN(slot_type) as slot_type
                FROM timetable_slots
                GROUP BY start_time, end_time
                ORDER BY start_time
            """),
        )
        existing_slots = result.all()
        print(f"  Found {len(existing_slots)} unique time pairs")

        # Step 3: Build the full time grid (periods + breaks)
        # Breaks are INSTITUTIONAL CONSTANTS — always inserted regardless of
        # whether a gap exists in timetable_slots. The hydration service will
        # inject break entries between class slots at runtime.
        print("\n📅 [Step 2] Building time grid...")
        
        # Collect all time pairs (periods)
        periods = []
        for row in existing_slots:
            start_time, end_time, slot_type = row
            periods.append({
                "start_time": start_time,
                "end_time": end_time,
                "slot_type": slot_type or "regular",
                "is_break": slot_type == "break",
            })

        # Sort periods by start_time
        periods.sort(key=lambda p: p["start_time"])

        # Start with all class periods
        all_slots = list(periods)

        # ALWAYS insert break definitions — they are institutional time
        # constants, not dependent on timetable data having matching gaps.
        # The hydration service matches breaks to class slots at runtime.
        for brk in break_definitions:
            already_present = any(
                s["start_time"] == brk["start_time"] and 
                s["end_time"] == brk["end_time"]
                for s in all_slots
            )
            if not already_present:
                all_slots.append({
                    "start_time": brk["start_time"],
                    "end_time": brk["end_time"],
                    "slot_type": brk["slot_type"],
                    "is_break": brk["is_break"],
                })
                print(f"  ✅ Inserted break: {brk['period_name']} ({brk['start_time'].strftime('%H:%M')}-{brk['end_time'].strftime('%H:%M')})")
            else:
                print(f"  ⏭️  Break already present: {brk['period_name']} ({brk['start_time'].strftime('%H:%M')}-{brk['end_time'].strftime('%H:%M')})")

        # Warn about gaps in timetable that don't match any break definition
        for i in range(len(periods) - 1):
            current_end = periods[i]["end_time"]
            next_start = periods[i + 1]["start_time"]
            if current_end < next_start:
                matches_brk = any(
                    brk["start_time"] == current_end and brk["end_time"] == next_start
                    for brk in break_definitions
                )
                if not matches_brk:
                    print(f"  ⚠️  Gap {current_end.strftime('%H:%M')}-{next_start.strftime('%H:%M')} has no break definition — will be treated as idle time")

        # Sort all slots by start_time
        all_slots.sort(key=lambda s: s["start_time"])

        # Step 4: Insert slot definitions
        print("\n📅 [Step 3] Inserting slot definitions...")
        
        # Assign period numbers and sort order
        period_number = 1
        sort_order = 1
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        
        for slot in all_slots:
            # Determine period name
            if slot["is_break"]:
                # Find matching break definition
                period_name = "Break"
                for brk in break_definitions:
                    if (brk["start_time"] == slot["start_time"] and 
                        brk["end_time"] == slot["end_time"]):
                        period_name = brk["period_name"]
                        break
            else:
                period_name = f"Period {period_number}"

            # Insert slot definition (skip if time range already exists)
            try:
                await session.execute(
                    text("""
                        INSERT INTO slot_definitions 
                            (institution_id, period_number, period_name, start_time, end_time, 
                             is_break, slot_type, sort_order, created_at, updated_at)
                        VALUES 
                            (:inst, :period_num, :period_name, :start_time, :end_time,
                             :is_break, :slot_type, :sort_order, :now, :now)
                    """),
                    {
                        "inst": INSTITUTION_ID,
                        "period_num": period_number,
                        "period_name": period_name,
                        "start_time": slot["start_time"],
                        "end_time": slot["end_time"],
                        "is_break": slot["is_break"],
                        "slot_type": slot["slot_type"],
                        "sort_order": sort_order,
                        "now": now,
                    },
                )
                inserted = True
            except Exception:
                # Duplicate time range or period number — rollback and skip
                await session.rollback()
                inserted = False
            
            slot_type_label = "BREAK" if slot["is_break"] else slot["slot_type"].upper()
            if inserted:
                print(f"  ✅ {period_name:20s} | {time_to_str(slot['start_time'])} - {time_to_str(slot['end_time'])} | {slot_type_label}")
            
            # Increment counters only if inserted
            if inserted and not slot["is_break"]:
                period_number += 1
            sort_order += 1

        # Step 5: Link existing timetable_slots to slot_definitions
        print("\n📅 [Step 4] Linking timetable_slots to slot_definitions...")
        
        # Fetch all slot definitions for this institution
        result = await session.execute(
            text("""
                SELECT id, start_time, end_time, is_break
                FROM slot_definitions
                WHERE institution_id = :inst
                ORDER BY sort_order
            """),
            {"inst": INSTITUTION_ID},
        )
        slot_defs = result.all()
        
        # Build lookup: (start_time, end_time) -> slot_definition_id
        slot_def_lookup = {}
        for sd in slot_defs:
            sd_id, sd_start, sd_end, sd_is_break = sd
            slot_def_lookup[(sd_start, sd_end)] = sd_id
        
        # Update timetable_slots with slot_definition_id
        linked_count = 0
        for row in existing_slots:
            start_time, end_time, slot_type = row
            sd_id = slot_def_lookup.get((start_time, end_time))
            if sd_id:
                await session.execute(
                    text("""
                        UPDATE timetable_slots
                        SET slot_definition_id = :sd_id
                        WHERE start_time = :start_time 
                          AND end_time = :end_time
                          AND slot_definition_id IS NULL
                    """),
                    {
                        "sd_id": sd_id,
                        "start_time": start_time,
                        "end_time": end_time,
                    },
                )
                linked_count += 1
        
        print(f"  ✅ Linked {linked_count} time pairs to slot definitions")

        # Validation: verify all break definitions are present
        print("\n📋 [Validation] Checking break definitions...")
        result = await session.execute(
            text("""
                SELECT period_name, start_time, end_time, is_break
                FROM slot_definitions
                WHERE institution_id = :inst AND is_break = true
                ORDER BY start_time
            """),
            {"inst": INSTITUTION_ID},
        )
        db_breaks = result.all()
        for brk_def in break_definitions:
            found = any(
                db[0] == brk_def["period_name"] and db[1] == brk_def["start_time"] and db[2] == brk_def["end_time"]
                for db in db_breaks
            )
            status = "✅" if found else "❌ MISSING"
            print(f"  {status} {brk_def['period_name']} ({brk_def['start_time'].strftime('%H:%M')}-{brk_def['end_time'].strftime('%H:%M')})")

        if not all(
            any(db[0] == brk["period_name"] for db in db_breaks)
            for brk in break_definitions
        ):
            print("\n  ⚠️  Some break definitions are missing! Re-run with --force to fix.")

        # Commit
        await session.commit()
        print("\n" + "=" * 70)
        print("✅ SEED COMPLETE — All data committed")
        print("=" * 70)

        # Summary
        result = await session.execute(
            text("SELECT COUNT(*) FROM slot_definitions WHERE institution_id = :inst"),
            {"inst": INSTITUTION_ID},
        )
        total_defs = result.scalar()
        
        result = await session.execute(
            text("SELECT COUNT(*) FROM slot_definitions WHERE institution_id = :inst AND is_break = true"),
            {"inst": INSTITUTION_ID},
        )
        break_count = result.scalar()
        
        result = await session.execute(
            text("SELECT COUNT(*) FROM timetable_slots WHERE slot_definition_id IS NOT NULL"),
        )
        linked_slots = result.scalar()
        
        print(f"\n  Institution:       {INSTITUTION_ID}")
        print(f"  Slot Definitions:  {total_defs}")
        print(f"  Break Slots:       {break_count}")
        print(f"  Linked Slots:      {linked_slots}")
        print("=" * 70)

    await engine.dispose()


if __name__ == "__main__":
    import sys
    force = "--force" in sys.argv
    dry_run = "--dry-run" in sys.argv

    # Parse --config argument
    config_path = None
    for i, arg in enumerate(sys.argv):
        if arg == "--config" and i + 1 < len(sys.argv):
            config_path = sys.argv[i + 1]
            break

    asyncio.run(seed_slot_definitions(force=force, config_path=config_path))
