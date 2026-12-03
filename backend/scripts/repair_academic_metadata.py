#!/usr/bin/env python3
"""Repair academic metadata drift in a copy of the MRCET database.

The pilot data has four deterministic defects. None of them needs a product
decision, so this script corrects them and verifies the result:

1. `student_profiles.enrollment_year` was filled with a graduation year for
   most students (2nd year -> 2029, 3rd year -> 2028). The admission year is
   `academic_year_start - (year - 1)`.
2. Five live students have a NULL `program_id` / `department_id` even though
   their section has both.
3. A handful of attendance sessions use `2026` / `Fall` or an empty term.
   Term is derived from `started_at`: July-December is `I-Sem`, January-June
   is `II-Sem`, and the academic year starts in July.
4. `courses.regulation_code` is NULL for 108 rows and `R24A` for 18. The code
   prefix is the regulation (`R22...` -> `R22`, `R24...` -> `R24`); LIB/OVE/TUT
   are non-regulation and stay NULL.

It also fills `timetable_slots.slot_definition_id` where the start/end time
exactly matches the tenant's grid, and `rooms.floor` where the room number
encodes it (40xx ground, 41xx first, 42xx second).

Dry run by default. Every mutation runs in one transaction; the script rolls
back unless `--execute` is passed and all invariants hold.

Usage:
    DATABASE_URL=postgresql://intelliattend_owner:<pw>@localhost:5432/intelliattend_dev \
        python -m scripts.repair_academic_metadata [--execute]
"""

from __future__ import annotations

import argparse
import os
import sys

try:
    import psycopg
except ImportError:  # older hosts only have psycopg2
    import psycopg2 as psycopg

SAFE_DATABASES = {"intelliattend_dev", "intelliattend_test"}
DEFAULT_DSN = os.environ.get("METADATA_DSN") or os.environ.get("DATABASE_URL")


def normalise_dsn(raw: str) -> str:
    for prefix in (
        "postgresql+asyncpg://",
        "postgresql+psycopg://",
        "postgresql+psycopg2://",
    ):
        if raw.startswith(prefix):
            return "postgresql://" + raw[len(prefix):]
    return raw


def scalar(cur, sql: str, params=()):
    if params:
        cur.execute(sql, params)
    else:
        cur.execute(sql)
    row = cur.fetchone()
    return row[0] if row else None


def snapshot(cur, label: str) -> None:
    print(f"\n=== {label} ===")
    print(
        "students with wrong enrollment_year:",
        scalar(
            cur,
            """
            select count(*) from student_profiles sp
            join sections s on s.id = sp.section_id
            where s.academic_year ~ '^[0-9]{4}'
              and sp.year between 1 and 5
              and sp.enrollment_year is distinct from
                  (left(s.academic_year, 4)::int - (sp.year - 1))
            """,
        ),
    )
    print(
        "live students missing program/department:",
        scalar(
            cur,
            """
            select count(*) from student_profiles sp
            join users u on u.id = sp.user_id
            where u.deleted_at is null
              and (sp.program_id is null or sp.department_id is null)
            """,
        ),
    )
    print(
        "sessions with an invalid term:",
        scalar(
            cur,
            """
            select count(*) from attendance_sessions
            where academic_year is null or academic_year !~ '^[0-9]{4}-[0-9]{2}$'
               or semester is null or semester not in ('I-Sem', 'II-Sem')
            """,
        ),
    )
    print(
        "courses whose regulation_code disagrees with the code:",
        scalar(
            cur,
            """
            select count(*) from courses
            where (code like 'R22%' and regulation_code is distinct from 'R22')
               or (code like 'R24%' and regulation_code is distinct from 'R24')
            """,
        ),
    )
    print(
        "timetable slots missing a derivable slot_definition:",
        scalar(
            cur,
            """
            select count(*) from timetable_slots ts
            join sections s on s.id = ts.section_id
            join programs p on p.id = s.program_id
            join departments d on d.id = p.department_id
            join slot_definitions sd
              on sd.institution_id = d.institution_id
             and sd.start_time = ts.start_time
             and sd.end_time = ts.end_time
            where ts.slot_definition_id is null
            """,
        ),
    )
    print(
        "rooms missing a derivable floor:",
        scalar(
            cur,
            """
            select count(*) from rooms
            where floor is null and left(room_number, 2) in ('40', '41', '42')
            """,
        ),
    )


def verify(cur) -> list[str]:
    failures: list[str] = []

    def check(label: str, sql: str) -> None:
        n = scalar(cur, sql)
        if n:
            failures.append(f"{label}: {n}")

    check(
        "students still have a wrong enrollment_year",
        """
        select count(*) from student_profiles sp
        join sections s on s.id = sp.section_id
        where s.academic_year ~ '^[0-9]{4}'
          and sp.year between 1 and 5
          and sp.enrollment_year is distinct from
              (left(s.academic_year, 4)::int - (sp.year - 1))
        """,
    )
    check(
        "live students still miss program/department",
        """
        select count(*) from student_profiles sp
        join users u on u.id = sp.user_id
        where u.deleted_at is null
          and (sp.program_id is null or sp.department_id is null)
        """,
    )
    check(
        "sessions still have an invalid term",
        """
        select count(*) from attendance_sessions
        where academic_year is null or academic_year !~ '^[0-9]{4}-[0-9]{2}$'
           or semester is null or semester not in ('I-Sem', 'II-Sem')
        """,
    )
    check(
        "courses still disagree with their regulation prefix",
        """
        select count(*) from courses
        where (code like 'R22%' and regulation_code is distinct from 'R22')
           or (code like 'R24%' and regulation_code is distinct from 'R24')
        """,
    )
    check(
        "timetable slots still miss a derivable slot_definition",
        """
        select count(*) from timetable_slots ts
        join sections s on s.id = ts.section_id
        join programs p on p.id = s.program_id
        join departments d on d.id = p.department_id
        join slot_definitions sd
          on sd.institution_id = d.institution_id
         and sd.start_time = ts.start_time
         and sd.end_time = ts.end_time
        where ts.slot_definition_id is null
        """,
    )
    check(
        "rooms still miss a derivable floor",
        "select count(*) from rooms where floor is null "
        "and left(room_number, 2) in ('40', '41', '42')",
    )

    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="commit; default is rollback")
    parser.add_argument("--allow-non-dev", action="store_true")
    parser.add_argument("--dsn", default=DEFAULT_DSN)
    args = parser.parse_args()

    if not args.dsn:
        print("set METADATA_DSN or DATABASE_URL, or pass --dsn", file=sys.stderr)
        return 2

    dsn = normalise_dsn(args.dsn)
    dbname = dsn.rsplit("/", 1)[-1].split("?", 1)[0]
    if dbname not in SAFE_DATABASES and not args.allow_non_dev:
        print(f"refusing to run against {dbname!r}; pass --allow-non-dev", file=sys.stderr)
        return 2

    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        print(f"database: {dbname}  ({'EXECUTE' if args.execute else 'DRY RUN'})")
        snapshot(cur, "before")

        # 1. Admission year, not graduation year.
        cur.execute(
            """
            update student_profiles sp
            set enrollment_year = left(s.academic_year, 4)::int - (sp.year - 1),
                updated_at = now()
            from sections s
            where s.id = sp.section_id
              and s.academic_year ~ '^[0-9]{4}'
              and sp.year between 1 and 5
              and sp.enrollment_year is distinct from
                  (left(s.academic_year, 4)::int - (sp.year - 1))
            """
        )
        print(f"\nenrollment_year corrected: {cur.rowcount}")

        # 2. Fill the five students from their section.
        cur.execute(
            """
            update student_profiles sp
            set program_id = coalesce(sp.program_id, s.program_id),
                department_id = coalesce(sp.department_id, p.department_id),
                updated_at = now()
            from sections s
            join programs p on p.id = s.program_id
            where sp.section_id = s.id
              and (sp.program_id is null or sp.department_id is null)
            """
        )
        print(f"students relinked to program/department: {cur.rowcount}")

        # 3. Term from the session clock, not from a test label.
        cur.execute(
            """
            update attendance_sessions
            set academic_year = case
                    when extract(month from started_at) >= 7
                        then extract(year from started_at)::int || '-' ||
                             right((extract(year from started_at)::int + 1)::text, 2)
                    else (extract(year from started_at)::int - 1) || '-' ||
                         right(extract(year from started_at)::int::text, 2)
                end,
                semester = case
                    when extract(month from started_at) between 7 and 12 then 'I-Sem'
                    else 'II-Sem'
                end,
                updated_at = now()
            where started_at is not null
              and (
                  academic_year is null or academic_year !~ '^[0-9]{4}-[0-9]{2}$'
                  or semester is null or semester not in ('I-Sem', 'II-Sem')
              )
            """
        )
        print(f"sessions re-termed: {cur.rowcount}")

        # 4. Regulation from the course-code prefix.
        cur.execute(
            """
            update courses
            set regulation_code = case
                    when code like 'R22%' then 'R22'
                    when code like 'R24%' then 'R24'
                    else regulation_code
                end,
                updated_at = now()
            where (code like 'R22%' and regulation_code is distinct from 'R22')
               or (code like 'R24%' and regulation_code is distinct from 'R24')
            """
        )
        print(f"course regulations corrected: {cur.rowcount}")

        # 5. Timetable slot -> grid, by exact time.
        cur.execute(
            """
            update timetable_slots ts
            set slot_definition_id = sd.id,
                updated_at = now()
            from sections s, programs p, departments d, slot_definitions sd
            where s.id = ts.section_id
              and p.id = s.program_id
              and d.id = p.department_id
              and sd.institution_id = d.institution_id
              and sd.start_time = ts.start_time
              and sd.end_time = ts.end_time
              and ts.slot_definition_id is null
            """
        )
        print(f"timetable slots linked to the grid: {cur.rowcount}")

        # 6. Floor from the room number (40xx / 41xx / 42xx).
        cur.execute(
            """
            update rooms
            set floor = case left(room_number, 2)
                    when '40' then 'Ground Floor'
                    when '41' then 'First Floor'
                    when '42' then 'Second Floor'
                end,
                updated_at = now()
            where floor is null and left(room_number, 2) in ('40', '41', '42')
            """
        )
        print(f"room floors filled: {cur.rowcount}")

        snapshot(cur, "after")
        failures = verify(cur)
        if failures:
            print("\nINVARIANT FAILURES:")
            for f in failures:
                print(f"  - {f}")
            conn.rollback()
            print("\nrolled back")
            return 1

        if args.execute:
            conn.commit()
            print("\ncommitted")
        else:
            conn.rollback()
            print("\ninvariants hold; rolled back (dry run). pass --execute to commit")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
