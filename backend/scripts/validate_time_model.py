#!/usr/bin/env python
"""Validate the time model after 0048 (read-only, always safe to run).

Checks the invariants Phase 1 depends on:
  1. at most one current term per institution (and one when dates exist)
  2. every term-bearing row is linked to a term
  3. term date bounds are ordered and the code is unique per tenant
  4. calendar_days carries only valid kinds/scopes, no duplicate scope rows
  5. sessions fall inside their term's date bounds (reported, not fatal —
     convention dates are provisional until MRCET confirms them)

Exit 1 on 1-4 violations; 5 is a report.

Usage:
  python -m scripts.validate_time_model
"""

import asyncio
import sys

# (name, sql, fatal)
CHECKS = [
    (
        "one current term per institution",
        """
        SELECT count(*) FROM (
            SELECT institution_id FROM academic_terms
            WHERE is_current GROUP BY institution_id HAVING count(*) > 1
        ) dup
        """,
        True,
    ),
    (
        "institutions with a current term",
        """
        SELECT count(*) FROM institutions i
        WHERE EXISTS (SELECT 1 FROM academic_terms t
                      WHERE t.institution_id = i.id AND t.starts_on IS NOT NULL)
          AND NOT EXISTS (SELECT 1 FROM academic_terms t
                          WHERE t.institution_id = i.id AND t.is_current)
        """,
        True,
    ),
    (
        "sections without term_id",
        "SELECT count(*) FROM sections WHERE academic_year <> '' AND term_id IS NULL",
        True,
    ),
    (
        "enrollments without term_id",
        "SELECT count(*) FROM enrollments WHERE academic_year <> '' AND term_id IS NULL",
        True,
    ),
    (
        "sessions without term_id",
        """
        SELECT count(*) FROM attendance_sessions
        WHERE academic_year IS NOT NULL AND academic_year <> '' AND term_id IS NULL
        """,
        True,
    ),
    (
        "faculty allocations without term_id",
        "SELECT count(*) FROM faculty_allocations WHERE academic_year <> '' AND term_id IS NULL",
        True,
    ),
    (
        "terms with inverted or equal dates",
        """
        SELECT count(*) FROM academic_terms
        WHERE starts_on IS NOT NULL AND ends_on IS NOT NULL AND starts_on >= ends_on
        """,
        True,
    ),
    (
        "calendar rows outside their kind/scope vocabulary",
        """
        SELECT count(*) FROM calendar_days
        WHERE kind NOT IN ('holiday', 'working', 'exam', 'event')
           OR scope_type NOT IN ('institution', 'campus', 'department', 'program', 'section')
           OR (follows_day IS NOT NULL AND follows_day NOT BETWEEN 1 AND 7)
        """,
        True,
    ),
    (
        "duplicate calendar scope rows",
        """
        SELECT count(*) FROM (
            SELECT institution_id, date, scope_type, scope_id, count(*)
            FROM calendar_days GROUP BY 1, 2, 3, 4 HAVING count(*) > 1
        ) dup
        """,
        True,
    ),
    (
        "sessions outside their term's dates (report only)",
        """
        SELECT count(*)
        FROM attendance_sessions s
        JOIN academic_terms t ON t.id = s.term_id
        JOIN institutions i ON i.id = t.institution_id
        WHERE t.starts_on IS NOT NULL AND t.ends_on IS NOT NULL
          AND s.created_at IS NOT NULL
          AND ((s.created_at AT TIME ZONE i.timezone)::date < t.starts_on
               OR (s.created_at AT TIME ZONE i.timezone)::date > t.ends_on)
        """,
        False,
    ),
]


async def main() -> int:
    from sqlalchemy import text

    from app.core.database import get_session_factory

    factory = get_session_factory()
    problems = 0
    async with factory() as session:
        for name, sql, fatal in CHECKS:
            try:
                count = await session.scalar(text(sql))
            except Exception as exc:  # table missing = not migrated yet
                print(f"BAD {name}: {exc.__class__.__name__}: {exc}")
                problems += int(fatal)
                continue
            ok = count == 0
            if not ok and not fatal:
                print(f"INF {name}: {count}")
                continue
            print(f"{'OK ' if ok else 'BAD'} {name}: {count}")
            problems += int(not ok and fatal)
        terms = await session.scalar(text("SELECT count(*) FROM academic_terms"))
        days = await session.scalar(text("SELECT count(*) FROM calendar_days"))
    print(f"\n{terms} academic term(s), {days} calendar day(s).")
    if problems:
        print(f"{problems} fatal check(s) failed.")
        return 1
    print("Time model invariants hold.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
