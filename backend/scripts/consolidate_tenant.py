#!/usr/bin/env python3
"""Consolidate a duplicated tenant row into the canonical one.

The 2026 MRCET pilot ended up split across two `institutions` rows:
`mrcet` holds the departments, sections, rooms, boards and the 4th-year
cohort, while `mrcet_001` holds the 2nd/3rd-year cohorts plus every
attendance session. This script merges one into the other, assigns the
rows that have no tenant, and removes the inert test tenants.

It is a dry run unless `--execute` is passed. The dry run performs every
mutation inside a transaction and rolls back, so a unique violation or a
failed invariant aborts before anything is written.

Usage:
    DATABASE_URL=postgresql://intelliattend_owner:<pw>@localhost:5432/intelliattend_dev \
        python -m scripts.consolidate_tenant --source mrcet_001 --target mrcet \
        --delete-test-tenants --execute

The DSN comes from --dsn, then CONSOLIDATE_DSN, then DATABASE_URL. Credentials
are never stored in this file. Guard: refuses to run against a database whose
name is not `intelliattend_dev` / `intelliattend_test` unless --allow-non-dev
is given.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter

try:
    import psycopg
except ImportError:  # older hosts only have psycopg2
    import psycopg2 as psycopg

DEFAULT_DSN = os.environ.get("CONSOLIDATE_DSN") or os.environ.get("DATABASE_URL")
SAFE_DATABASES = {"intelliattend_dev", "intelliattend_test"}
TEST_PREFIXES = (
    "test_inst_",
    "e2e_inst_",
    "g2_inst_",
    "g3_inst_",
    "c_inst_",
    "debug_inst",
)


def normalise_dsn(raw: str) -> str:
    """Strip SQLAlchemy driver suffixes: postgresql+asyncpg:// -> postgresql://."""
    for prefix in ("postgresql+asyncpg://", "postgresql+psycopg://", "postgresql+psycopg2://"):
        if raw.startswith(prefix):
            return "postgresql://" + raw[len(prefix):]
    return raw


def tenant_tables(cur) -> list[str]:
    cur.execute(
        """
        select table_name from information_schema.columns
        where table_schema = 'public' and column_name = 'institution_id'
        order by 1
        """
    )
    return [r[0] for r in cur.fetchall()]


def scalar(cur, sql: str, params=()):
    cur.execute(sql, params)
    row = cur.fetchone()
    return row[0] if row else None


def table_count(cur, table: str, where: str = "", params=()) -> int:
    sql = f'select count(*) from public."{table}"'
    if where:
        sql += f" where {where}"
    return scalar(cur, sql, params)


def verify(cur, target: str) -> list[str]:
    """Return a list of failed invariant descriptions."""
    failures: list[str] = []

    inst_count = scalar(cur, "select count(*) from institutions")
    if inst_count != 1:
        failures.append(f"institutions count is {inst_count}, expected 1")

    stray = scalar(
        cur,
        "select count(*) from users where institution_id is distinct from %s",
        (target,),
    )
    if stray:
        failures.append(f"{stray} users do not belong to {target}")

    for table in tenant_tables(cur):
        nulls = table_count(cur, table, "institution_id is null")
        foreign = table_count(cur, table, "institution_id is distinct from %s", (target,))
        if nulls:
            failures.append(f"{table}: {nulls} rows with NULL institution_id")
        if foreign:
            failures.append(f"{table}: {foreign} rows outside {target}")

    # Cross-tenant attendance: the student and the session must agree.
    cross = scalar(
        cur,
        """
        select count(*)
        from attendance_records ar
        join users su on su.id = ar.student_id
        join attendance_sessions s on s.id = ar.session_id
        join users fu on fu.id = s.faculty_id
        where su.institution_id is distinct from fu.institution_id
        """,
    )
    if cross:
        failures.append(f"{cross} attendance records cross tenants")

    # Section ownership: every student section must sit in the same tenant tree.
    orphan_sections = scalar(
        cur,
        """
        select count(*)
        from student_profiles sp
        join users u on u.id = sp.user_id
        join sections s on s.id = sp.section_id
        join programs p on p.id = s.program_id
        join departments d on d.id = p.department_id
        where u.institution_id is distinct from d.institution_id
        """,
    )
    if orphan_sections:
        failures.append(f"{orphan_sections} students use another tenant's section")

    return failures


def report(cur, title: str, target: str) -> None:
    print(f"\n=== {title} ===")
    cur.execute("select id from institutions order by 1")
    print("institutions:", [r[0] for r in cur.fetchall()])
    cur.execute(
        "select coalesce(institution_id,'(null)'), count(*) from users group by 1 order by 1"
    )
    print("users by tenant:", list(cur.fetchall()))
    print("live students:", scalar(
        cur,
        "select count(*) from student_profiles sp join users u on u.id=sp.user_id "
        "where u.deleted_at is null",
    ))
    for table in ("attendance_sessions", "attendance_records", "board_profiles", "board_configs"):
        print(f"{table}:", table_count(cur, table))
    print("cross-tenant records:", scalar(
        cur,
        """
        select count(*)
        from attendance_records ar
        join users su on su.id = ar.student_id
        join attendance_sessions s on s.id = ar.session_id
        join users fu on fu.id = s.faculty_id
        where su.institution_id is distinct from fu.institution_id
        """,
    ))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="mrcet_001", help="tenant row to absorb")
    parser.add_argument("--target", default="mrcet", help="tenant row to keep")
    parser.add_argument("--target-name", default=None, help="new display name for the target")
    parser.add_argument("--delete-test-tenants", action="store_true")
    parser.add_argument("--execute", action="store_true", help="commit; default is rollback")
    parser.add_argument("--allow-non-dev", action="store_true")
    parser.add_argument("--dsn", default=DEFAULT_DSN)
    args = parser.parse_args()

    if not args.dsn:
        print("set CONSOLIDATE_DSN or DATABASE_URL, or pass --dsn", file=sys.stderr)
        return 2

    dsn = normalise_dsn(args.dsn)
    dbname = dsn.rsplit("/", 1)[-1].split("?", 1)[0]
    if dbname not in SAFE_DATABASES and not args.allow_non_dev:
        print(f"refusing to run against database {dbname!r}; pass --allow-non-dev", file=sys.stderr)
        return 2

    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        print(f"database: {dbname}  ({'EXECUTE' if args.execute else 'DRY RUN'})")
        print(f"merge: {args.source} -> {args.target}")

        report(cur, "before", args.target)

        cur.execute("select id from institutions where id = %s", (args.target,))
        if cur.fetchone() is None:
            print(f"target institution {args.target!r} does not exist", file=sys.stderr)
            return 2

        cur.execute("select id from institutions where id = %s", (args.source,))
        source_exists = cur.fetchone() is not None

        tables = tenant_tables(cur)
        reassigned: Counter[str] = Counter()

        # Tables that point at academic_terms. A source tenant may hold the
        # same (year, semester) term as the target; the unique index forbids
        # moving both rows, so repoint references and drop the duplicate first.
        term_ref_tables = (
            "attendance_sessions",
            "enrollments",
            "exam_cycles",
            "faculty_allocations",
            "sections",
        )

        if source_exists:
            cur.execute(
                """
                select s.id, t.id
                from academic_terms s
                join academic_terms t
                  on t.institution_id = %s
                 and (
                        t.code = s.code
                     or (t.academic_year = s.academic_year and t.semester = s.semester)
                 )
                where s.institution_id = %s
                """,
                (args.target, args.source),
            )
            pairs = cur.fetchall()
            collisions: dict[str, str] = {}
            for source_term, target_term in pairs:
                collisions[source_term] = target_term
            cur.execute(
                "select table_name from information_schema.tables where table_schema = 'public'"
            )
            existing_tables = {row[0] for row in cur.fetchall()}
            for source_term, target_term in collisions.items():
                for ref_table in term_ref_tables:
                    if ref_table not in existing_tables:
                        continue
                    cur.execute(
                        f'update public."{ref_table}" set term_id = %s where term_id = %s',
                        (target_term, source_term),
                    )
                cur.execute("delete from academic_terms where id = %s", (source_term,))
            print(f"\nacademic term collisions merged: {len(collisions)}")

            # institution_domains allows only one primary per institution. The
            # target keeps its primary; the source's default domain is demoted
            # so the reassign does not violate uq_institution_domains_primary.
            cur.execute(
                "select 1 from institution_domains where institution_id = %s and is_primary limit 1",
                (args.target,),
            )
            if cur.fetchone():
                cur.execute(
                    "update institution_domains set is_primary = false "
                    "where institution_id = %s and is_primary",
                    (args.source,),
                )
                print("demoted source primary domain(s)")

            # 1. Move every tenant-scoped row onto the target.
            for table in tables:
                cur.execute(
                    f'update public."{table}" set institution_id = %s where institution_id = %s',
                    (args.target, args.source),
                )
                reassigned[table] = cur.rowcount

            # 2. Remove the now-empty source row.
            cur.execute("delete from institutions where id = %s", (args.source,))
            print(f"\ndeleted institution {args.source!r}")

        print("\nrows reassigned to target:")
        for table, n in sorted(reassigned.items()):
            if n:
                print(f"  {table:32} {n}")

        # 3. Rows with no tenant.
        cur.execute(
            """
            update users u
            set institution_id = %s
            where u.institution_id is null
            """,
            (args.target,),
        )
        print(f"\nusers without a tenant assigned: {cur.rowcount}")

        # Tenant-less sections are pre-multitenancy orphans (e.g. snapshot
        # rows created before institution_id was mandatory). They break the
        # 0048 academic-term backfill's no-unlinked-rows guard, so assign
        # them to the target like users above.
        cur.execute(
            """
            update sections u
            set institution_id = %s
            where u.institution_id is null
            """,
            (args.target,),
        )
        print(f"sections without a tenant assigned: {cur.rowcount}")

        cur.execute(
            """
            update attendance_sessions s
            set institution_id = coalesce(
                (select u.institution_id from users u where u.id = s.faculty_id),
                (select u.institution_id from users u
                   join board_profiles b on b.user_id = u.id
                  where b.user_id = s.board_id
                  limit 1),
                %s
            )
            where s.institution_id is null
            """,
            (args.target,),
        )
        print(f"attendance_sessions without a tenant assigned: {cur.rowcount}")

        cur.execute(
            """
            update board_configs c
            set institution_id = coalesce(
                (select u.institution_id from users u where u.id = c.board_id),
                %s
            )
            where c.institution_id is null
            """,
            (args.target,),
        )
        print(f"board_configs without a tenant assigned: {cur.rowcount}")

        # 4. Delete the inert test tenants.
        if args.delete_test_tenants:
            cur.execute("select id from institutions where id <> %s order by 1", (args.target,))
            candidates = [r[0] for r in cur.fetchall()]
            doomed = [i for i in candidates if i.startswith(TEST_PREFIXES)]
            unexpected = [i for i in candidates if i not in doomed]
            if unexpected:
                print(f"refusing to guess about non-test tenants: {unexpected}", file=sys.stderr)
                return 2

            for inst in doomed:
                cur.execute("select count(*) from users where institution_id = %s", (inst,))
                n_users = cur.fetchone()[0]
                if n_users:
                    # Fail loudly rather than cascade-delete dependent records.
                    cur.execute(
                        "select count(*) from attendance_records ar join users u on u.id = ar.student_id "
                        "where u.institution_id = %s",
                        (inst,),
                    )
                    if cur.fetchone()[0]:
                        print(f"test tenant {inst!r} has attendance records; refusing", file=sys.stderr)
                        return 2
                cur.execute("delete from users where institution_id = %s", (inst,))
            cur.execute(
                "delete from institutions where id = any(%s)",
                (doomed,),
            )
            print(f"\ntest tenants deleted: {len(doomed)} ({', '.join(doomed) if doomed else '-'})")

        # 4b. Any remaining tenant-owned NULLs (boards, heartbeats, update
        # logs, stored notifications) belong to the one surviving tenant.
        for table in tables:
            cur.execute(
                f'update public."{table}" set institution_id = %s where institution_id is null',
                (args.target,),
            )
            if cur.rowcount:
                print(f"assigned {cur.rowcount} null institution_id rows in {table}")

        # 5. Rename the surviving tenant.
        if args.target_name:
            cur.execute(
                "update institutions set name = %s, updated_at = now() where id = %s",
                (args.target_name, args.target),
            )
            print(f"renamed {args.target!r} to {args.target_name!r}")

        failures = verify(cur, args.target)
        report(cur, "after", args.target)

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
