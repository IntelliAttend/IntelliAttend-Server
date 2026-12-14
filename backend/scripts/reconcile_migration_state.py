#!/usr/bin/env python
"""Reconcile the alembic version table with what the schema really contains.

The staging database reached school-dev's head (``s9a0b1c2d3e4``) through
real deployments, but its version row was lost while the schema stayed
intact. With only the other lineage's row left, ``alembic upgrade head``
would try to replay the school-dev migrations over their own tables and
fail with DuplicateTable. This script detects that state and restores the
missing lineage row so Alembic owns the upgrade from ground truth again.

Detection rule: the school-dev lineage's final migration creates
``course_offerings``. If that table exists but the row is missing, the
lineage is genuinely applied and the row is restored. If the table is
absent the lineage is genuinely unapplied and nothing is stamped - the
upgrade is then expected to build it.

Guard: refuses non-development database names unless --allow-non-dev.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

SCHOOL_DEV_HEAD = "s9a0b1c2d3e4"
SCHOOL_DEV_SIGNATURE_TABLE = "course_offerings"

SAFE_DB_NAMES = {
    "intelliattend_dev",
    "intelliattend_test",
    "intelliattend_rollback_drill",
    "intelliattend_school_staging",
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--allow-non-dev", action="store_true")
    args = parser.parse_args()

    dsn = os.environ.get("DATABASE_URL", "")
    if not dsn.startswith("postgresql"):
        raise SystemExit("DATABASE_URL must point at PostgreSQL")
    db_name = dsn.rstrip("/").rsplit("/", 1)[-1].split("?")[0]
    if db_name not in SAFE_DB_NAMES and not args.allow_non_dev:
        raise SystemExit(
            f"Refusing to reconcile {db_name!r}: use a known development or "
            "staging database, or pass --allow-non-dev deliberately."
        )

    import psycopg2

    sync_dsn = dsn.replace("+asyncpg", "").replace("+psycopg2", "")
    with psycopg2.connect(sync_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.alembic_version')")
            if cur.fetchone()[0] is None:
                # Nothing stamped yet: bootstrap_empty_db.py owns that case.
                print("no alembic_version table; nothing to reconcile")
                return

            cur.execute("SELECT version_num FROM alembic_version")
            rows = {r[0] for r in cur.fetchall()}

            cur.execute(
                "SELECT to_regclass('public.%s')" % SCHOOL_DEV_SIGNATURE_TABLE
            )
            signature_present = cur.fetchone()[0] is not None

            if not signature_present:
                print(
                    f"{SCHOOL_DEV_SIGNATURE_TABLE} absent: school-dev lineage "
                    "is not applied; alembic upgrade head will build it"
                )
                return
            if SCHOOL_DEV_HEAD in rows:
                print(f"{db_name} version rows already include {SCHOOL_DEV_HEAD}")
                return

            # A descendant of the school-dev head (e.g. the merge revision
            # that joins both lineages) already implies it is applied, and
            # adding its row would leave two overlapping currents, which
            # alembic rejects.
            os.chdir(BACKEND)
            from alembic.config import Config
            from alembic.script import ScriptDirectory

            script = ScriptDirectory.from_config(Config("alembic.ini"))
            descendants = set()
            frontier = [SCHOOL_DEV_HEAD]
            while frontier:
                current = frontier.pop()
                for rev in script.walk_revisions():
                    down = rev.down_revision
                    downs = down if isinstance(down, tuple) else (down,)
                    if current in downs and rev.revision not in descendants:
                        descendants.add(rev.revision)
                        frontier.append(rev.revision)
            if rows & descendants:
                print(
                    f"{db_name} already at a descendant of {SCHOOL_DEV_HEAD} "
                    f"({', '.join(sorted(rows & descendants))}); lineage is "
                    "covered"
                )
                return

            cur.execute(
                "INSERT INTO alembic_version (version_num) VALUES (%s)",
                (SCHOOL_DEV_HEAD,),
            )
            print(
                f"restored missing school-dev lineage row {SCHOOL_DEV_HEAD} "
                f"to {db_name} (signature table {SCHOOL_DEV_SIGNATURE_TABLE} "
                "is present)"
            )


if __name__ == "__main__":
    sys.exit(main())
