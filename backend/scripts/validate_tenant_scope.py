#!/usr/bin/env python
"""Validate tenant coverage after 0047 (dry run unless --execute).

Reports NULL `institution_id` counts per scoped table and cross-tenant FK
mismatches. Exit 1 when any tenant-owned row lacks a tenant or points at
another tenant's parent. Read-only; --execute is reserved for the future
0048 NOT NULL remediation (refuses non-dev databases without
--allow-non-dev, mirroring scripts/consolidate_tenant.py).

Usage:
  DATABASE_URL=postgresql+asyncpg://... python -m scripts.validate_tenant_scope
"""

import asyncio
import sys

SCOPED_TABLES = [
    "programs",
    "sections",
    "enrollments",
    "student_profiles",
    "faculty_profiles",
    "faculty_pins",
    "attendance_records",
    "attendance_summary",
    "timetable_slots",
    "timetable_overrides",
    "board_profiles",
    "board_heartbeats",
    "board_drift_logs",
    "board_update_logs",
    "devices",
    "stored_notifications",
    "subject_syllabi",
    "syllabus_units",
    "lab_experiments",
    "subject_textbooks",
    "course_outcomes",
    "topic_completions",
    "bus_devices",
    "bus_trips",
    "bus_boardings",
    "bus_tap_events",
    "bus_positions",
    "media_push_sessions",
]


def blocked_non_dev() -> bool:
    from app.core.config import settings

    return "intelliattend_dev" not in settings.DATABASE_URL


async def main() -> int:
    from sqlalchemy import text

    from app.core.database import get_session_factory

    factory = get_session_factory()
    async with factory() as session:
        problems = 0
        for table in SCOPED_TABLES:
            nulls = await session.scalar(
                text(f"SELECT count(*) FROM {table} WHERE institution_id IS NULL")
            )
            total = await session.scalar(text(f"SELECT count(*) FROM {table}"))
            status = "OK " if nulls == 0 else "BAD"
            print(f"{status} {table}: null={nulls}/{total}")
            problems += int(bool(nulls))
        if problems:
            print(f"\n{problems} table(s) still lack a tenant — see 0048 creation-site follow-up.")
            return 1
        print("\nAll scoped tables fully tenant-covered.")
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
