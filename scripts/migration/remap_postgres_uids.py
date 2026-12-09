#!/usr/bin/env python3
"""Remap Firebase UIDs in a PostgreSQL clone after recreating Auth users.

Reads a secure mapping JSON [{old_uid, new_uid}, ...] produced by
create_firebase_users.py and rewrites every foreign key that references
users(id), plus users.id / users.firebase_uid.

Dry-run by default. Pass --execute to apply. Requires a superuser connection
because FK triggers are disabled inside a single transaction.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_values


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def referencing_columns(cur) -> list[tuple[str, str]]:
    cur.execute(
        """
        SELECT DISTINCT tc.table_name, kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema = kcu.table_schema
        JOIN information_schema.constraint_column_usage ccu
          ON tc.constraint_name = ccu.constraint_name
         AND tc.table_schema = ccu.table_schema
        WHERE tc.constraint_type = 'FOREIGN KEY'
          AND tc.table_schema = 'public'
          AND ccu.table_name = 'users'
          AND ccu.column_name = 'id'
        ORDER BY 1, 2
        """
    )
    return [(r[0], r[1]) for r in cur.fetchall()]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mapping", required=True)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()

    mapping = json.loads(Path(args.mapping).read_text())
    pairs = [(m["old_uid"], m["new_uid"]) for m in mapping]
    if not pairs:
        raise SystemExit("empty mapping")

    conn = psycopg2.connect(args.database_url)
    try:
        conn.autocommit = False
        with conn.cursor() as cur:
            cur.execute(
                "CREATE TEMP TABLE uid_map(old_uid varchar(128) PRIMARY KEY, "
                "new_uid varchar(128) NOT NULL)"
            )
            execute_values(
                cur,
                "INSERT INTO uid_map(old_uid, new_uid) VALUES %s",
                pairs,
                page_size=500,
            )

            columns = referencing_columns(cur)
            # users.id is the referenced key itself; handle it separately.
            child_columns = [(t, c) for t, c in columns if t != "users"]
            cur.execute(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name='users' AND column_name='firebase_uid'"
            )
            has_firebase_uid = cur.fetchone()[0] == 1

            print(f"mapping entries: {len(pairs)}")
            print(f"FK columns to remap: {len(child_columns)}")
            for table, column in child_columns:
                cur.execute(
                    f"SELECT count(*) FROM public.{quote_ident(table)} t "
                    f"JOIN uid_map m ON t.{quote_ident(column)} = m.old_uid"
                )
                print(f"  {table}.{column}: {cur.fetchone()[0]} rows")

            if not args.execute:
                print("DRY RUN — no changes made. Re-run with --execute to apply.")
                conn.rollback()
                return

            tables = {t for t, _ in child_columns} | {"users"}
            for table in sorted(tables):
                cur.execute(f"ALTER TABLE public.{quote_ident(table)} DISABLE TRIGGER ALL")

            for table, column in child_columns:
                cur.execute(
                    f"UPDATE public.{quote_ident(table)} t "
                    f"SET {quote_ident(column)} = m.new_uid "
                    f"FROM uid_map m WHERE t.{quote_ident(column)} = m.old_uid"
                )
            cur.execute(
                "UPDATE public.users u SET id = m.new_uid "
                "FROM uid_map m WHERE u.id = m.old_uid"
            )
            if has_firebase_uid:
                cur.execute(
                    "UPDATE public.users u SET firebase_uid = m.new_uid "
                    "FROM uid_map m WHERE u.firebase_uid = m.old_uid"
                )

            for table in sorted(tables):
                cur.execute(f"ALTER TABLE public.{quote_ident(table)} ENABLE TRIGGER ALL")

            cur.execute(
                "SELECT count(*) FROM public.users u JOIN uid_map m ON u.id = m.old_uid"
            )
            leftover = cur.fetchone()[0]
            if leftover:
                raise RuntimeError(f"{leftover} old user IDs remain — rolling back")
            conn.commit()
            print(f"APPLIED: remapped {len(pairs)} UIDs, 0 old IDs left")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
