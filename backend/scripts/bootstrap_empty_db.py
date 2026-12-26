#!/usr/bin/env python
"""Bootstrap an empty database, then let Alembic own it from 0001.

Migration 0001 is a no-op baseline that assumes an existing schema, so a
brand-new database cannot reach head with `alembic upgrade head` alone. This
script loads the committed structure-only snapshot (no data, no secrets),
stamps 0001 and upgrades to head.

Guard: refuses non-development database names unless --allow-non-dev.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
SNAPSHOT = BACKEND / "schema" / "bootstrap.sql"
# Staging is isolated and synthetic-only, so it is safe to bootstrap here too.
SAFE_DB_NAMES = {
    "intelliattend_dev",
    "intelliattend_test",
    "intelliattend_rollback_drill",
    "intelliattend_school_staging",
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--allow-non-dev", action="store_true")
    parser.add_argument(
        "--if-empty",
        action="store_true",
        help="skip when the database already has an alembic_version table",
    )
    args = parser.parse_args()

    dsn = os.environ.get("DATABASE_URL", "")
    if not dsn.startswith("postgresql"):
        raise SystemExit("DATABASE_URL must point at PostgreSQL")
    db_name = dsn.rstrip("/").rsplit("/", 1)[-1].split("?")[0]
    if db_name not in SAFE_DB_NAMES and not args.allow_non_dev:
        raise SystemExit(
            f"Refusing to bootstrap {db_name!r}: use a *_dev or *_test database, "
            "or pass --allow-non-dev deliberately."
        )

    import psycopg2

    # Synchronous DSN: the application uses the asyncpg driver name.
    sync_dsn = dsn.replace("+asyncpg", "").replace("+psycopg2", "")
    with psycopg2.connect(sync_dsn) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            if args.if_empty:
                cur.execute("SELECT to_regclass('public.alembic_version')")
                if cur.fetchone()[0] is not None:
                    print(f"{db_name} already bootstrapped; skipping")
                    return
            cur.execute(SNAPSHOT.read_text(encoding="utf-8"))
            # The stamped snapshot skips migration 0066, which is where the
            # blanket runtime grants normally happen. Apply them here when the
            # app role exists so a fresh local stack is usable without manual SQL.
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app'")
            if cur.fetchone() is not None:
                cur.execute("GRANT USAGE ON SCHEMA public TO intelliattend_app")
                cur.execute(
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public "
                    "TO intelliattend_app"
                )
                cur.execute(
                    "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO intelliattend_app"
                )
                cur.execute(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO intelliattend_app"
                )
                print("granted intelliattend_app privileges")
    print(f"schema snapshot loaded into {db_name}")

    env = dict(os.environ)
    env.setdefault("JWT_SECRET", "bootstrap-only-not-a-real-secret")
    env.setdefault("FIREBASE_PROJECT_ID", "bootstrap")
    env.setdefault("QR_SECRET_KEY", "bootstrap-only-not-a-real-secret")
    # The snapshot predates the examination module. Stamp at the merge point it
    # actually represents so `upgrade head` replays the missing exam chain;
    # replaying from 0002+ would try to recreate tables already in the snapshot.
    for command in (("stamp", "0120_merge_idcard_schooldev"), ("upgrade", "head")):
        subprocess.run(
            [sys.executable, "-m", "alembic", *command],
            cwd=BACKEND, env=env, check=True,
        )
    print("alembic at head")
    # Stamping at head means data migrations never replay on a fresh database.
    # Workflow definitions/transitions are required reference data (admission
    # creation starts an `admission.approval` instance), not demo seed, so
    # provision them explicitly. Idempotent — also covered for upgraded
    # databases by migration j3d4e5f6a7b8.
    subprocess.run(
        [sys.executable, "-m", "scripts.seed_workflows"],
        cwd=BACKEND, env=env, check=True,
    )
    print("workflow definitions seeded")


if __name__ == "__main__":
    main()
