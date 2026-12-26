#!/usr/bin/env python3
"""Read-only Alembic/schema inspector for staging or production.

Purpose
-------
Before promoting code that carries migrations, record the REAL state of the
target database. This script never writes: it only reads ``alembic_version``,
checks for signature tables and reports whether the current revision is on the
path to the committed head. Use it through the ops shell on the target host,
with that host's ``DATABASE_URL`` in the environment.

    DATABASE_URL=... python scripts/inspect_db_state.py

Exit code 0 means the report was produced; it does NOT mean the DB is ready to
upgrade. Read the output, derive the forward path, then apply migrations
manually with a backup.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

# Tables whose presence proves a lineage is physically applied even if its
# version row was lost. Keys are human-readable lineage names.
SIGNATURES = {
    "school-dev course_offerings": "course_offerings",
    "idcard merge": "idcard_institution_templates",
    "examination chain": "exam_paper_groups",
    "attendance archive (our t0a1)": "attendance_records_archive",
    "fee uniques baseline": "fee_structures",
}

# The revision that must be an ancestor of head for RLS to be armed.
RLS_MIGRATION = "0066_rls_tenant_policies"


def main() -> int:
    dsn = os.environ.get("DATABASE_URL", "")
    if not dsn.startswith("postgresql"):
        print("DATABASE_URL must point at PostgreSQL", file=sys.stderr)
        return 2

    import psycopg2

    sync_dsn = dsn.replace("+asyncpg", "").replace("+psycopg2", "")
    with psycopg2.connect(sync_dsn) as conn:
        with conn.cursor() as cur:
            print(f"database: {dsn.rstrip('/').rsplit('/', 1)[-1].split('?')[0]}")
            cur.execute("SELECT to_regclass('public.alembic_version')")
            if cur.fetchone()[0] is None:
                print("alembic_version: ABSENT (uninitialised database)")
                return 0
            cur.execute("SELECT version_num FROM alembic_version ORDER BY version_num")
            rows = [r[0] for r in cur.fetchall()]
            print(f"alembic_version rows: {rows}")

            for label, table in SIGNATURES.items():
                cur.execute(f"SELECT to_regclass('public.{table}')")
                present = cur.fetchone()[0] is not None
                print(f"signature {label:34} {table:32} {'PRESENT' if present else 'absent'}")

            try:
                cur.execute(
                    "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname='public' AND c.relkind='r' AND c.relrowsecurity"
                )
                print(f"tables with row-level security enabled: {cur.fetchone()[0]}")
            except Exception as exc:  # noqa: BLE001 - a damaged catalog must not hide the revision report
                print(f"row-level security count unavailable: {exc}")
                conn.rollback()

    # Lineage check against the committed migration scripts (no DB writes).
    os.chdir(BACKEND)
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(Config("alembic.ini"))
    head = script.get_current_head()
    known = {r.revision for r in script.walk_revisions()}
    print(f"committed head: {head}")
    for revision in rows:
        status = "in chain" if revision in known else "FOREIGN - not in our chain"
        print(f"  revision {revision}: {status}")

    descendants = {RLS_MIGRATION}
    frontier = [RLS_MIGRATION]
    while frontier:
        current = frontier.pop()
        for rev in script.walk_revisions():
            down = rev.down_revision
            downs = down if isinstance(down, tuple) else (down,)
            if current in downs and rev.revision not in descendants:
                descendants.add(rev.revision)
                frontier.append(rev.revision)
    covered = [r for r in rows if r in descendants]
    print(f"revisions covering RLS migration {RLS_MIGRATION}: {covered or 'NONE'}")
    print("READ-ONLY: no changes made. Derive the forward path before upgrading.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
