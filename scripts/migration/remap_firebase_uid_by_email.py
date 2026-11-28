#!/usr/bin/env python3
"""Set users.firebase_uid to the new Firebase UID, matched by email.

Safer than remapping users.id: Firebase UID lives in users.firebase_uid,
and no foreign keys reference that column, so child tables stay untouched.

Dry-run by default; pass --execute to apply.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_values


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mapping", required=True)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()

    pairs = [
        (m["email"].strip().lower(), m["new_uid"])
        for m in json.loads(Path(args.mapping).read_text())
        if m.get("email") and m.get("new_uid")
    ]
    if not pairs:
        raise SystemExit("empty mapping")

    conn = psycopg2.connect(args.database_url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "CREATE TEMP TABLE uid_by_email("
                "email text PRIMARY KEY, new_uid varchar(128) NOT NULL)"
            )
            execute_values(
                cur,
                "INSERT INTO uid_by_email(email, new_uid) VALUES %s",
                pairs,
                page_size=500,
            )
            cur.execute(
                "SELECT count(*) FROM users u JOIN uid_by_email m "
                "ON lower(btrim(u.email)) = m.email"
            )
            matched = cur.fetchone()[0]
            cur.execute(
                "SELECT count(*) FROM users u JOIN uid_by_email m "
                "ON lower(btrim(u.email)) = m.email "
                "AND u.firebase_uid IS DISTINCT FROM m.new_uid"
            )
            to_change = cur.fetchone()[0]
            print(f"mapping entries: {len(pairs)}")
            print(f"DB users matched by email: {matched}")
            print(f"firebase_uid values to change: {to_change}")

            if matched != len(pairs):
                raise RuntimeError("not every mapped email exists in the DB — aborting")
            if not args.execute:
                print("DRY RUN — no changes made")
                conn.rollback()
                return

            cur.execute(
                "UPDATE users u SET firebase_uid = m.new_uid "
                "FROM uid_by_email m WHERE lower(btrim(u.email)) = m.email"
            )
            cur.execute(
                "SELECT count(*) FROM users u JOIN uid_by_email m "
                "ON lower(btrim(u.email)) = m.email "
                "AND u.firebase_uid IS DISTINCT FROM m.new_uid"
            )
            leftover = cur.fetchone()[0]
            if leftover:
                raise RuntimeError(f"{leftover} rows still wrong — rolling back")
            conn.commit()
            print(f"APPLIED: {to_change} firebase_uid values updated, 0 left wrong")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
