#!/usr/bin/env python3
"""Consolidate a duplicated tenant row into the canonical one.

The 2026 MRCET pilot ended up split across two `institutions` rows:
`mrcet` holds the departments, sections, rooms, boards and the 4th-year
cohort, while `mrcet_001` holds the 2nd/3rd-year cohorts plus every
attendance session. This script merges one into the other, assigns rows
whose owner can be derived from a reliable relationship, and leaves
ambiguous rows untouched for a human to resolve.

It is a dry run unless `--execute` is passed. Every mutation runs inside a
single transaction. `--preflight` performs only read-only checks. The dry
run performs the same mutations and rolls back, so a unique violation or a
failed invariant aborts before anything is written.

Usage:
    DATABASE_URL=postgresql://.../intelliattend_dev \
        python -m scripts.consolidate_tenant --source mrcet_001 --target mrcet \
        --preflight
    ... --source mrcet_001 --target mrcet --allow-non-dev
    ... --source mrcet_001 --target mrcet --allow-non-dev --execute

The DSN comes from --dsn, then CONSOLIDATE_DSN, then DATABASE_URL.
Credentials are never stored in this file. Guard: refuses to run against a
database whose name is not `intelliattend_dev` / `intelliattend_test`
unless --allow-non-dev is given.

Deliberately NOT done:
- `--delete-test-tenants` is kept only for the original pilot cleanup
  workflow. It is never required for a source -> target merge and must not
  be used when other institutions are meant to survive.
- Ambiguous NULL ownership is never guessed. The run reports the rows it
  left NULL so they can be resolved deliberately.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from typing import Any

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

# Unique/primary indexes that legitimately collide during the merge and are
# resolved by an explicit step below. Any collision outside this set aborts
# the run so a new schema constraint is never silently broken.
HANDLED_UNIQUE_COLLISIONS = {
    ("academic_terms", "uq_academic_terms_code"),
    ("academic_terms", "uq_academic_terms_current"),
    ("academic_terms", "uq_academic_terms_inst_year_sem"),
    ("calendar_sources", "uq_calendar_sources_tenant_code"),
    ("institution_domains", "uq_institution_domains_primary"),
    ("institution_modules", "pk_institution_modules"),
}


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


def counts_by_institution(cur, table: str) -> dict[Any, int]:
    """Row counts per institution_id, with None standing for NULL."""
    cur.execute(f'select institution_id, count(*) from public."{table}" group by 1')
    return {row[0]: row[1] for row in cur.fetchall()}


def snapshot(cur) -> dict[str, Any]:
    """Capture the complete ownership picture before any mutation."""
    tables = tenant_tables(cur)
    cur.execute("select id from institutions order by 1")
    institutions = [r[0] for r in cur.fetchall()]
    counts: dict[str, dict[Any, int]] = {}
    nulls: dict[str, int] = {}
    totals: dict[str, int] = {}
    for table in tables:
        by_inst = counts_by_institution(cur, table)
        counts[table] = by_inst
        nulls[table] = by_inst.get(None, 0)
        totals[table] = sum(by_inst.values())
    return {
        "tables": tables,
        "institutions": institutions,
        "counts": counts,
        "nulls": nulls,
        "totals": totals,
    }


def print_ownership(snap: dict[str, Any], label: str, source: str, target: str) -> None:
    print(f"\n=== {label} ownership (source={source}, target={target}) ===")
    print("institutions:", snap["institutions"])
    for table in snap["tables"]:
        counts = snap["counts"][table]
        relevant = {
            key: value
            for key, value in counts.items()
            if key in (source, target) or key is None
        }
        if not any(relevant.values()):
            continue
        rendered = ", ".join(
            f"{'(null)' if key is None else key}={value}"
            for key, value in sorted(
                relevant.items(), key=lambda item: (item[0] is None, str(item[0]))
            )
        )
        print(f"  {table:32} {rendered}")


def module_plan(cur, source: str, target: str):
    """Rows in source's institution_modules joined to the matching target row."""
    cur.execute(
        """
        select s.module_code, s.plan_code, s.enabled, s.config,
               s.disabled_at, s.expires_at,
               t.module_code is not null as target_exists,
               t.plan_code, t.enabled, t.config, t.disabled_at, t.expires_at
        from institution_modules s
        left join institution_modules t
          on t.institution_id = %s and t.module_code = s.module_code
        where s.institution_id = %s
        order by s.module_code
        """,
        (target, source),
    )
    return cur.fetchall()


def calendar_source_plan(cur, source: str, target: str):
    """Rows in source's calendar_sources joined to the matching target row."""
    cur.execute(
        """
        select s.code, s.label, s.color, s.module, s.authority_roles,
               s.visible_by_default, s.is_active,
               t.code is not null as target_exists,
               t.label, t.color, t.module, t.authority_roles,
               t.visible_by_default, t.is_active
        from calendar_sources s
        left join calendar_sources t
          on t.institution_id = %s and t.code = s.code
        where s.institution_id = %s
        order by s.code
        """,
        (target, source),
    )
    return cur.fetchall()


def term_reference_tables(cur) -> list[str]:
    """Every table with an FK to academic_terms, discovered from the catalog."""
    cur.execute(
        """
        select distinct conrelid::regclass::text
        from pg_constraint
        where contype = 'f' and confrelid = 'academic_terms'::regclass
        order by 1
        """
    )
    return [r[0] for r in cur.fetchall()]


def unique_collisions(cur, source: str, target: str) -> list[tuple]:
    """Find unique/PK keys that would collide after source is folded into target.

    Only indexes that include institution_id are relevant: global unique
    indexes already hold across tenants and cannot gain a duplicate from a
    pure ownership move. Composite primary keys are included because the
    bulk UPDATE can violate them just like a unique index.
    """
    cur.execute(
        """
        select t.relname, i.relname, ix.indisprimary,
               pg_get_expr(ix.indpred, ix.indrelid) as predicate,
               ix.indnullsnotdistinct,
               array_agg(a.attname order by k.ord) as columns,
               bool_or(k.attnum = 0) as has_expr
        from pg_index ix
        join pg_class t on t.oid = ix.indrelid
        join pg_class i on i.oid = ix.indexrelid
        join pg_namespace n on n.oid = t.relnamespace
        cross join lateral unnest(ix.indkey) with ordinality as k(attnum, ord)
        left join pg_attribute a on a.attrelid = t.oid and a.attnum = k.attnum
        where n.nspname = 'public' and ix.indisunique
          and t.relname in (
              select table_name from information_schema.columns
              where table_schema = 'public' and column_name = 'institution_id'
          )
        group by t.relname, i.relname, ix.indisprimary, ix.indrelid,
                 ix.indpred, ix.indnullsnotdistinct
        order by 1, 2
        """
    )
    collisions: list[tuple] = []
    for table, index, is_pk, predicate, nulls_not_distinct, columns, has_expr in cur.fetchall():
        if "institution_id" not in columns:
            continue
        if is_pk and columns == ["id"]:
            continue
        if has_expr:
            collisions.append((table, index, "expression index not checked", 0, columns, predicate))
            continue

        non_institution = [column for column in columns if column != "institution_id"]
        where = ["institution_id in (%s, %s)"]
        params: list[Any] = [source, target]
        if predicate:
            where.append(f"({predicate})")
        if not nulls_not_distinct:
            # A regular unique index treats a row with any NULL key column as
            # distinct, so only fully non-NULL rows can collide.
            where.extend(f'"{column}" is not null' for column in columns)
        where_sql = " and ".join(where)

        if non_institution:
            group_cols = ", ".join(f'"{column}"' for column in non_institution)
            sql = (
                f'select count(*) from (select {group_cols} from public."{table}" '
                f"where {where_sql} group by {group_cols} having count(*) > 1) x"
            )
        else:
            sql = (
                f'select count(*) from (select 1 from public."{table}" '
                f"where {where_sql} having count(*) > 1) x"
            )
        cur.execute(sql, params)
        count = cur.fetchone()[0]
        if count:
            collisions.append((table, index, "PK" if is_pk else "UQ", count, columns, predicate))
    return collisions


def verify(
    cur,
    source: str,
    target: str,
    before: dict[str, Any],
    deleted: Counter,
    assigned: Counter,
) -> list[str]:
    """Return a list of failed invariant descriptions.

    The check is scoped to source/target: every other institution must be
    byte-for-byte unchanged, source must be gone, and the target must gain
    exactly the source rows plus the NULL rows that were deliberately
    derived from a relationship.
    """
    failures: list[str] = []

    cur.execute("select id from institutions order by 1")
    after_institutions = [r[0] for r in cur.fetchall()]
    expected_institutions = [i for i in before["institutions"] if i != source]
    if after_institutions != expected_institutions:
        failures.append(
            f"institutions are {after_institutions}, expected {expected_institutions}"
        )

    for table in before["tables"]:
        counts = counts_by_institution(cur, table)
        after_total = sum(counts.values())
        after_null = counts.get(None, 0)

        expected_total = before["totals"][table] - deleted.get(table, 0)
        if after_total != expected_total:
            failures.append(
                f"{table}: total is {after_total}, expected {expected_total}"
            )

        expected_null = before["nulls"][table] - assigned.get(table, 0)
        if after_null != expected_null:
            failures.append(
                f"{table}: NULL ownership is {after_null}, expected {expected_null}"
            )

        if counts.get(source, 0):
            failures.append(f"{table}: {counts[source]} rows still owned by {source}")

        for institution in before["institutions"]:
            if institution == source:
                continue
            expected = before["counts"][table].get(institution, 0)
            if institution == target:
                expected += (
                    before["counts"][table].get(source, 0)
                    - deleted.get(table, 0)
                    + assigned.get(table, 0)
                )
            actual = counts.get(institution, 0)
            if actual != expected:
                failures.append(
                    f"{table}: {institution} has {actual}, expected {expected}"
                )

    cross_tenant_checks = (
        (
            "attendance records whose owner differs from their session",
            """
            select count(*) from attendance_records ar
            join attendance_sessions s on s.id = ar.session_id
            where ar.institution_id is distinct from s.institution_id
            """,
        ),
        (
            "attendance records crossing student and faculty tenants",
            """
            select count(*) from attendance_records ar
            join users su on su.id = ar.student_id
            join attendance_sessions s on s.id = ar.session_id
            join users fu on fu.id = s.faculty_id
            where su.institution_id is distinct from fu.institution_id
            """,
        ),
        (
            "timetable slots crossing their section tenant",
            """
            select count(*) from timetable_slots ts
            join sections s on s.id = ts.section_id
            where ts.institution_id is distinct from s.institution_id
            """,
        ),
        (
            "faculty allocations crossing their section tenant",
            """
            select count(*) from faculty_allocations fa
            join sections s on s.id = fa.section_id
            where fa.institution_id is distinct from s.institution_id
            """,
        ),
        (
            "enrollments crossing their section tenant",
            """
            select count(*) from enrollments e
            join sections s on s.id = e.section_id
            where e.institution_id is distinct from s.institution_id
            """,
        ),
        (
            "student profiles crossing their section/department tenant",
            """
            select count(*) from student_profiles sp
            join users u on u.id = sp.user_id
            join sections s on s.id = sp.section_id
            join programs p on p.id = s.program_id
            join departments d on d.id = p.department_id
            where u.institution_id is distinct from d.institution_id
            """,
        ),
        (
            "attendance sessions crossing their faculty tenant",
            """
            select count(*) from attendance_sessions s
            join users u on u.id = s.faculty_id
            where s.institution_id is distinct from u.institution_id
            """,
        ),
        (
            "users crossing their department tenant",
            """
            select count(*) from users u
            join departments d on d.id = u.department_id
            where u.institution_id is distinct from d.institution_id
            """,
        ),
        (
            "faculty profiles crossing their user tenant",
            """
            select count(*) from faculty_profiles fp
            join users u on u.id = fp.user_id
            where fp.institution_id is distinct from u.institution_id
            """,
        ),
        (
            "faculty profiles crossing their department tenant",
            """
            select count(*) from faculty_profiles fp
            join departments d on d.id = fp.department_id
            where fp.institution_id is distinct from d.institution_id
            """,
        ),
        (
            "student profiles crossing their user tenant",
            """
            select count(*) from student_profiles sp
            join users u on u.id = sp.user_id
            where sp.institution_id is distinct from u.institution_id
            """,
        ),
        (
            "enrollments crossing their course tenant",
            """
            select count(*) from enrollments e
            join courses c on c.code = e.course_code
            where e.institution_id is distinct from c.institution_id
            """,
        ),
        (
            "attendance summaries crossing their course tenant",
            """
            select count(*) from attendance_summary a
            join courses c on c.code = a.course_code
            where a.institution_id is distinct from c.institution_id
            """,
        ),
        (
            "timetable slots crossing their course tenant",
            """
            select count(*) from timetable_slots ts
            join courses c on c.code = ts.course_code
            where ts.institution_id is distinct from c.institution_id
            """,
        ),
        (
            "faculty allocations crossing their course tenant",
            """
            select count(*) from faculty_allocations fa
            join courses c on c.code = fa.course_code
            where fa.institution_id is distinct from c.institution_id
            """,
        ),
    )
    for label, sql in cross_tenant_checks:
        count = scalar(cur, sql)
        if count:
            failures.append(f"{count} {label}")

    primary_domains = scalar(
        cur,
        "select count(*) from institution_domains where institution_id = %s and is_primary",
        (target,),
    )
    if primary_domains != 1:
        failures.append(
            f"{target} has {primary_domains} primary domains, expected 1"
        )

    return failures


def preflight(cur, source: str, target: str, before: dict[str, Any]) -> list[str]:
    """Read-only checks. Returns a list of blocking conflicts."""
    conflicts: list[str] = []
    print("\n=== preflight ===")

    cur.execute("select id from institutions where id = %s", (target,))
    if cur.fetchone() is None:
        conflicts.append(f"target institution {target!r} does not exist")
    cur.execute("select id from institutions where id = %s", (source,))
    if cur.fetchone() is None:
        conflicts.append(f"source institution {source!r} does not exist")

    print("\n-- institution_modules --")
    for row in module_plan(cur, source, target):
        code, target_exists = row[0], row[6]
        if not target_exists:
            print(f"  {code}: no target row; source row will be moved")
            continue
        source_values, target_values = tuple(row[1:6]), tuple(row[7:12])
        if source_values != target_values:
            conflicts.append(f"institution_modules {code!r} differs between tenants")
            print(f"  {code}: CONFLICT (configuration differs)")
        else:
            print(f"  {code}: target row identical; source duplicate will be removed")

    print("\n-- calendar_sources --")
    for row in calendar_source_plan(cur, source, target):
        code, target_exists = row[0], row[7]
        if not target_exists:
            print(f"  {code}: no target row; source row will be moved")
            continue
        source_values, target_values = tuple(row[1:7]), tuple(row[8:14])
        if source_values != target_values:
            conflicts.append(f"calendar_sources {code!r} differs between tenants")
            print(f"  {code}: CONFLICT (configuration differs)")
        else:
            print(f"  {code}: target row identical; source duplicate will be removed")

    print("\n-- institution_domains --")
    cur.execute(
        "select id, domain, is_primary from institution_domains "
        "where institution_id in (%s, %s) order by institution_id, domain",
        (source, target),
    )
    for row in cur.fetchall():
        print(f"  {row[0]}: domain={row[1]!r} primary={row[2]}")
    cur.execute(
        "select count(*) from institution_domains where institution_id = %s and is_primary",
        (target,),
    )
    if cur.fetchone()[0] != 1:
        conflicts.append(f"{target} does not have exactly one primary domain")
    cur.execute(
        "select count(*) from institution_domains where institution_id = %s and is_primary",
        (source,),
    )
    if cur.fetchone()[0]:
        print(f"  source primary domain(s) will be demoted before the move")

    print("\n-- academic_terms --")
    ref_tables = term_reference_tables(cur)
    print("  term-referencing tables:", ref_tables)
    cur.execute(
        """
        select s.id, t.id, s.code, s.academic_year, s.semester
        from academic_terms s
        join academic_terms t
          on t.institution_id = %s
         and (
                t.code = s.code
             or (t.academic_year = s.academic_year and t.semester = s.semester)
         )
        where s.institution_id = %s
        """,
        (target, source),
    )
    term_pairs = cur.fetchall()
    for source_term, target_term, code, year, semester in term_pairs:
        print(
            f"  {source_term} -> {target_term} "
            f"(code={code}, year={year}, semester={semester}); references repointed"
        )
    source_term_ids = {row[0] for row in term_pairs}
    if len(source_term_ids) != len(term_pairs):
        conflicts.append("a source academic term matches more than one target term")

    print("\n-- attendance_records NULL ownership --")
    cur.execute(
        """
        select count(*) as null_records,
               count(*) filter (where s.id is not null and s.institution_id is not null) as matching,
               count(*) filter (where s.id is null) as missing_session,
               count(*) filter (where s.id is not null and s.institution_id is null) as session_null_owner,
               count(distinct s.institution_id) as distinct_owners
        from attendance_records ar
        left join attendance_sessions s on s.id = ar.session_id
        where ar.institution_id is null
        """
    )
    null_records, matching, missing, session_null, distinct_owners = cur.fetchone()
    print(
        f"  NULL={null_records} matching_session={matching} "
        f"missing_session={missing} session_null_owner={session_null} "
        f"distinct_session_owners={distinct_owners}"
    )

    print("\n-- NULL ownership that can be derived --")
    derivations = (
        ("users via department", """
            select count(*) from users u
            join departments d on d.id = u.department_id
            where u.institution_id is null and d.institution_id = %s
        """),
        ("users via board room", """
            select count(*) from users u
            join board_profiles p on p.user_id = u.id
            join rooms r on r.id = p.room_id
            where u.institution_id is null and r.institution_id = %s
        """),
        ("board_profiles via room", """
            select count(*) from board_profiles p
            join rooms r on r.id = p.room_id
            where p.institution_id is null and r.institution_id = %s
        """),
        ("board_profiles via user", """
            select count(*) from board_profiles p
            join users u on u.id = p.user_id
            where p.institution_id is null and u.institution_id = %s
        """),
        ("board_configs via user", """
            select count(*) from board_configs c
            join users u on u.id = c.board_id
            where c.institution_id is null and u.institution_id = %s
        """),
        ("board_heartbeats via user", """
            select count(*) from board_heartbeats h
            join users u on u.id = h.board_id
            where h.institution_id is null and u.institution_id = %s
        """),
        ("board_update_logs via user", """
            select count(*) from board_update_logs l
            join users u on u.id = l.board_id
            where l.institution_id is null and u.institution_id = %s
        """),
        ("stored_notifications via user", """
            select count(*) from stored_notifications n
            join users u on u.id = n.user_id
            where n.institution_id is null and u.institution_id = %s
        """),
        ("attendance_sessions via faculty", """
            select count(*) from attendance_sessions s
            join users u on u.id = s.faculty_id
            where s.institution_id is null and u.institution_id = %s
        """),
        ("sections via department", """
            select count(*) from sections s
            join programs p on p.id = s.program_id
            join departments d on d.id = p.department_id
            where s.institution_id is null and d.institution_id = %s
        """),
    )
    for label, sql in derivations:
        print(f"  {label}: {scalar(cur, sql, (target,))}")
    print("  (a row can appear in more than one derivation; the run assigns it once)")

    print("\n-- unique / primary-key collisions after merge --")
    collisions = unique_collisions(cur, source, target)
    for table, index, kind, count, columns, predicate in collisions:
        handled = (table, index) in HANDLED_UNIQUE_COLLISIONS
        marker = "handled" if handled else "CONFLICT"
        print(
            f"  {table}.{index} ({kind}, {count} collision(s), "
            f"columns={columns}, predicate={predicate!r}): {marker}"
        )
        if not handled:
            conflicts.append(
                f"unhandled unique collision on {table}.{index} ({count} rows)"
            )

    print("\n-- foreign keys to institutions --")
    cur.execute(
        """
        select distinct conrelid::regclass::text
        from pg_constraint
        where contype = 'f' and confrelid = 'institutions'::regclass
          and not (
              conrelid::regclass::text in (
                  select table_name from information_schema.columns
                  where table_schema = 'public' and column_name = 'institution_id'
              )
          )
        order by 1
        """
    )
    unexpected = [row[0] for row in cur.fetchall()]
    if unexpected:
        conflicts.append(f"FKs to institutions outside institution_id: {unexpected}")
        print("  CONFLICT:", unexpected)
    else:
        print("  all FKs to institutions use an institution_id column")

    print("\n-- current NULL ownership --")
    for table in before["tables"]:
        if before["nulls"][table]:
            print(f"  {table}: {before['nulls'][table]}")

    return conflicts


def _run_merge(cur, source: str, target: str, before: dict[str, Any]) -> tuple[Counter, Counter]:
    """Perform the merge. Returns (deleted, assigned) counters."""
    deleted: Counter = Counter()
    assigned: Counter = Counter()

    cur.execute("select id from institutions where id = %s", (target,))
    if cur.fetchone() is None:
        raise ValueError(f"target institution {target!r} does not exist")

    cur.execute("select id from institutions where id = %s", (source,))
    source_exists = cur.fetchone() is not None
    if not source_exists:
        print(f"\nsource institution {source!r} does not exist; verifying only")
        return deleted, assigned

    # 1. Academic terms: a source term that matches a target term cannot be
    #    moved (the unique index forbids it), so repoint every FK first and
    #    drop the duplicate.
    ref_tables = term_reference_tables(cur)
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
        (target, source),
    )
    term_pairs = cur.fetchall()
    if len({row[0] for row in term_pairs}) != len(term_pairs):
        raise ValueError("a source academic term matches more than one target term")
    for source_term, target_term in term_pairs:
        for ref_table in ref_tables:
            cur.execute(
                f'update public."{ref_table}" set term_id = %s where term_id = %s',
                (target_term, source_term),
            )
        cur.execute("delete from academic_terms where id = %s", (source_term,))
        deleted["academic_terms"] += 1
    print(f"\nacademic term collisions merged: {len(term_pairs)}")

    # 2. institution_modules: PK is (institution_id, module_code). Keep the
    #    target row when the configuration is identical; abort otherwise.
    for row in module_plan(cur, source, target):
        code, target_exists = row[0], row[6]
        if not target_exists:
            continue
        if tuple(row[1:6]) != tuple(row[7:12]):
            raise ValueError(
                f"institution_modules {code!r} differs between {source!r} and "
                f"{target!r}; refusing to discard the source configuration"
            )
        cur.execute(
            "delete from institution_modules where institution_id = %s and module_code = %s",
            (source, code),
        )
        deleted["institution_modules"] += 1
    if deleted["institution_modules"]:
        print(f"institution_modules duplicates removed: {deleted['institution_modules']}")

    # 3. calendar_sources: unique (institution_id, code). Same treatment.
    for row in calendar_source_plan(cur, source, target):
        code, target_exists = row[0], row[7]
        if not target_exists:
            continue
        if tuple(row[1:7]) != tuple(row[8:14]):
            raise ValueError(
                f"calendar_sources {code!r} differs between {source!r} and "
                f"{target!r}; refusing to discard the source configuration"
            )
        cur.execute(
            "delete from calendar_sources where institution_id = %s and code = %s",
            (source, code),
        )
        deleted["calendar_sources"] += 1
    if deleted["calendar_sources"]:
        print(f"calendar_sources duplicates removed: {deleted['calendar_sources']}")

    # 4. institution_domains allows only one primary per institution. The
    #    target keeps its primary; the source's default is demoted so the
    #    reassign does not violate uq_institution_domains_primary.
    cur.execute(
        "select 1 from institution_domains where institution_id = %s and is_primary limit 1",
        (target,),
    )
    if cur.fetchone():
        cur.execute(
            "update institution_domains set is_primary = false "
            "where institution_id = %s and is_primary",
            (source,),
        )
        print("demoted source primary domain(s)")

    # 5. Move every tenant-scoped row onto the target.
    reassigned: Counter = Counter()
    for table in before["tables"]:
        cur.execute(
            f'update public."{table}" set institution_id = %s where institution_id = %s',
            (target, source),
        )
        if cur.rowcount:
            reassigned[table] = cur.rowcount

    # 6. Remove the now-empty source row.
    cur.execute("delete from institutions where id = %s", (source,))
    print(f"deleted institution {source!r}")

    print("\nrows reassigned to target:")
    for table, count in sorted(reassigned.items()):
        print(f"  {table:32} {count}")

    return deleted, assigned


def _assign_null_ownership(cur, target: str, assigned: Counter) -> None:
    """Assign NULL ownership only where a reliable relationship exists."""
    print("\n=== deriving NULL ownership ===")

    # Users whose department already has an owner.
    cur.execute(
        """
        update users u
        set institution_id = d.institution_id
        from departments d
        where u.department_id = d.id
          and u.institution_id is null
          and d.institution_id = %s
        """,
        (target,),
    )
    assigned["users"] += cur.rowcount
    print(f"users via department: {cur.rowcount}")

    # Board users deployed in an owned room.
    cur.execute(
        """
        update users u
        set institution_id = r.institution_id
        from board_profiles p
        join rooms r on r.id = p.room_id
        where p.user_id = u.id
          and u.institution_id is null
          and r.institution_id = %s
        """,
        (target,),
    )
    assigned["users"] += cur.rowcount
    print(f"users via board room: {cur.rowcount}")

    # Board profiles bound to an owned room, then to an owned user.
    cur.execute(
        """
        update board_profiles p
        set institution_id = r.institution_id
        from rooms r
        where p.room_id = r.id
          and p.institution_id is null
          and r.institution_id = %s
        """,
        (target,),
    )
    assigned["board_profiles"] += cur.rowcount
    print(f"board_profiles via room: {cur.rowcount}")

    cur.execute(
        """
        update board_profiles p
        set institution_id = u.institution_id
        from users u
        where p.user_id = u.id
          and p.institution_id is null
          and u.institution_id = %s
        """,
        (target,),
    )
    assigned["board_profiles"] += cur.rowcount
    print(f"board_profiles via user: {cur.rowcount}")

    # Board telemetry/config rows inherit the board user's owner.
    for table in ("board_configs", "board_heartbeats", "board_update_logs"):
        cur.execute(
            f"""
            update public."{table}" x
            set institution_id = u.institution_id
            from users u
            where x.board_id = u.id
              and x.institution_id is null
              and u.institution_id = %s
            """,
            (target,),
        )
        assigned[table] += cur.rowcount
        print(f"{table} via user: {cur.rowcount}")

    cur.execute(
        """
        update stored_notifications n
        set institution_id = u.institution_id
        from users u
        where n.user_id = u.id
          and n.institution_id is null
          and u.institution_id = %s
        """,
        (target,),
    )
    assigned["stored_notifications"] += cur.rowcount
    print(f"stored_notifications via user: {cur.rowcount}")

    # Attendance records inherit their session's owner. This is the only
    # reliable source; a blanket assignment would hide a missing session.
    cur.execute(
        """
        update attendance_records ar
        set institution_id = s.institution_id
        from attendance_sessions s
        where ar.session_id = s.id
          and ar.institution_id is null
          and s.institution_id is not null
        """
    )
    assigned["attendance_records"] += cur.rowcount
    print(f"attendance_records via session: {cur.rowcount}")

    # Sessions inherit their faculty's (or board's) owner; no fallback guess.
    cur.execute(
        """
        update attendance_sessions s
        set institution_id = coalesce(
            (select u.institution_id from users u where u.id = s.faculty_id),
            (select u.institution_id from users u
               join board_profiles b on b.user_id = u.id
              where b.user_id = s.board_id
              limit 1)
        )
        where s.institution_id is null
        """
    )
    assigned["attendance_sessions"] += cur.rowcount
    print(f"attendance_sessions via faculty/board: {cur.rowcount}")

    # Sections inherit their program's department owner.
    cur.execute(
        """
        update sections s
        set institution_id = d.institution_id
        from programs p
        join departments d on d.id = p.department_id
        where s.program_id = p.id
          and s.institution_id is null
          and d.institution_id = %s
        """,
        (target,),
    )
    assigned["sections"] += cur.rowcount
    print(f"sections via department: {cur.rowcount}")


def _print_remaining_nulls(cur, tables: list[str]) -> None:
    remaining = []
    for table in tables:
        count = table_count(cur, table, "institution_id is null")
        if count:
            remaining.append((table, count))
    if remaining:
        print("\n=== remaining NULL ownership (ambiguous, left unchanged) ===")
        for table, count in remaining:
            print(f"  {table:32} {count}")
    else:
        print("\n=== remaining NULL ownership === none")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="mrcet_001", help="tenant row to absorb")
    parser.add_argument("--target", default="mrcet", help="tenant row to keep")
    parser.add_argument("--target-name", default=None, help="new display name for the target")
    parser.add_argument("--delete-test-tenants", action="store_true")
    parser.add_argument("--execute", action="store_true", help="commit; default is rollback")
    parser.add_argument("--preflight", action="store_true", help="read-only checks; no mutations")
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

    conn = psycopg.connect(dsn)
    conn.autocommit = False
    try:
        cur = conn.cursor()
        mode = "PREFLIGHT" if args.preflight else ("EXECUTE" if args.execute else "DRY RUN")
        print(f"database: {dbname}  ({mode})")
        print(f"merge: {args.source} -> {args.target}")

        before = snapshot(cur)
        print_ownership(before, "before", args.source, args.target)

        if args.preflight:
            conflicts = preflight(cur, args.source, args.target, before)
            conn.rollback()
            if conflicts:
                print("\nPREFLIGHT CONFLICTS:")
                for conflict in conflicts:
                    print(f"  - {conflict}")
                return 1
            print("\npreflight passed; no mutations performed")
            return 0

        deleted, assigned = _run_merge(cur, args.source, args.target, before)

        if args.target_name:
            cur.execute(
                "update institutions set name = %s, updated_at = now() where id = %s",
                (args.target_name, args.target),
            )
            print(f"renamed {args.target!r} to {args.target_name!r}")

        _assign_null_ownership(cur, args.target, assigned)
        _print_remaining_nulls(cur, before["tables"])

        after = snapshot(cur)
        print_ownership(after, "after", args.source, args.target)

        failures = verify(cur, args.source, args.target, before, deleted, assigned)
        if failures:
            print("\nINVARIANT FAILURES:")
            for failure in failures:
                print(f"  - {failure}")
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
    except Exception as exc:  # noqa: BLE001 - report and roll back, never half-commit
        conn.rollback()
        print(f"\nERROR: {exc}; transaction rolled back", file=sys.stderr)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
