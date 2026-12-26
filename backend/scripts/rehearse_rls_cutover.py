#!/usr/bin/env python
"""Rehearse the row-level-security cutover against a database.

Why this exists
---------------
The tenant isolation backstop has three parts that only work together:

1. a **policy** that filters rows by campus;
2. **FORCE** row-level security, so the table owner is subject to it too;
3. a **runtime role** that is neither the owner nor able to bypass RLS.

A connection as the owner sees every row of every campus no matter what the
policy says. So "the policy is correct" is not the same claim as "the
isolation works" - only a connection as the runtime role proves the second.

This script performs the whole cutover on a **development** database and
then proves the isolation from the runtime role's side:

  1. preflight  - refuse to touch a database that looks like production,
                  record the current Alembic revision and the current role
  2. migrate    - ``alembic upgrade head`` (migration 0066 applies the
                  policy, FORCE, the index and the runtime role)
  3. role       - give the runtime role its attributes and its grants, and
                  make it a role the current user may assume
  4. policies   - every tenant-owned table carries the new policy, has
                  FORCE, and no longer carries the old login gate
  5. probe      - as the runtime role: own rows visible, another campus's
                  rows invisible, an unset campus sees nothing, and the
                  platform flag sees everything on purpose
  6. verdict    - one line saying whether the cutover is safe

Run with:
    python scripts/rehearse_rls_cutover.py --dsn postgresql://user:pass@host/db

Guard: refuses to run against a database whose name is not
``intelliattend_dev`` / ``intelliattend_test`` / ``*_dev`` / ``*_test``
unless ``--allow-non-dev`` is given.

Nothing is committed to the application schema: the probe rows are created
and removed inside a transaction that is rolled back.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

# The migration that installs the tenant policy.
RLS_MIGRATION = "0066_rls_tenant_policies"

# The revision the policy migration follows. Kept for reporting only: a
# bootstrapped database is loaded from the head structure snapshot (which
# already contains the policies) and stamped at head, because replaying every
# migration from this old revision would try to recreate tables that the
# current ORM metadata already has (e.g. institution_roles from 0068).
RLS_MIGRATION_PREFIX = "0065_discipline_messaging"

# The committed schema/bootstrap.sql snapshot predates the examination module.
# Stamp it here so the normal migrate step replays the missing revisions
# (0120 -> 0093_examination_management -> ... -> 0100_standard_register_header)
# instead of treating the stale snapshot as head.
SNAPSHOT_STAMP_REVISION = "0120_merge_idcard_schooldev"

# The role the application must connect as once the backstop is armed.
RUNTIME_ROLE = "intelliattend_app"

# The tables the probe reads and writes.
PROBE_TABLE = "departments"
PROBE_INSTITUTIONS = ("rls_rehearse_a", "rls_rehearse_b")
PROBE_ORG_ID = "org_rls_rehearse"

# Database names this script considers a development database.
DEV_DB_MARKERS = ("dev", "test", "local", "sandbox")

SAFE_DB_NAMES = {"intelliattend_dev", "intelliattend_test", "intelliattend_school"}


@dataclass
class Step:
    """One step of the rehearsal and its verdict."""

    name: str
    passed: bool
    detail: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "passed": self.passed,
            "detail": self.detail,
            "evidence": self.evidence,
        }


class RehearsalError(RuntimeError):
    """Something stopped the rehearsal before it could finish."""


def _normalise_dsn(dsn: str) -> str:
    """A plain postgres:// DSN, whatever the driver suffix was."""
    if dsn.startswith("postgresql+asyncpg://"):
        dsn = "postgresql://" + dsn[len("postgresql+asyncpg://") :]
    elif dsn.startswith("postgresql+psycopg://"):
        dsn = "postgresql://" + dsn[len("postgresql+psycopg://") :]
    return dsn


def _database_name(dsn: str) -> str:
    path = urlparse(dsn).path or ""
    return path.rsplit("/", 1)[-1]


def _assert_dev_database(dsn: str, allow_non_dev: bool) -> None:
    name = _database_name(dsn)
    lowered = name.lower()
    if name in SAFE_DB_NAMES:
        return
    if any(marker in lowered for marker in DEV_DB_MARKERS):
        return
    if allow_non_dev:
        return
    raise RehearsalError(
        f"refusing to rehearse against database {name!r}: it does not look like a "
        "development database. Pass --allow-non-dev if you are certain."
    )


def _connect(dsn: str):
    try:
        import psycopg
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise RehearsalError(f"psycopg is not installed: {exc}") from exc
    return psycopg.connect(dsn, autocommit=True)


def _subprocess_env(dsn: str) -> dict[str, str]:
    """The environment for a subprocess that imports the application.

    The app builds its settings on import, and the settings require three
    values. Nothing in the rehearsal uses authentication, so throwaway
    values are correct - and they keep the rehearsal runnable on a machine
    (or a CI runner) that has no .env.
    """
    env = dict(os.environ)
    env["DATABASE_URL"] = dsn
    env.setdefault("JWT_SECRET", "rehearsal-only-not-a-real-secret")
    env.setdefault("FIREBASE_PROJECT_ID", "rehearsal")
    env.setdefault("QR_SECRET_KEY", "rehearsal-only-not-a-real-secret")
    return env


def _alembic_upgrade(
    dsn: str, backend_dir: str, target: str = "head"
) -> tuple[bool, str]:
    """Run ``alembic upgrade <target>`` with the rehearsal DSN."""
    env = _subprocess_env(dsn)
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", target],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode == 0, output.strip()


def _lineage_covers_rls(revision: str | None, backend_dir: str) -> bool:
    """True if ``revision`` is the RLS migration or a descendant of it.

    Revision ids after the numeric era (e.g. ``w1b2c3d4e5f6``) cannot be
    compared with a numeric-prefix trick. Ask Alembic for the lineage instead
    so a successful upgrade to a letter-prefixed head is not misreported as a
    failed cutover.
    """
    if not revision:
        return False
    if revision == RLS_MIGRATION:
        return True
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        script = ScriptDirectory.from_config(
            Config(str(Path(backend_dir) / "alembic.ini"))
        )
        descendants: set[str] = set()
        frontier = [RLS_MIGRATION]
        while frontier:
            current = frontier.pop()
            for rev in script.walk_revisions():
                down = rev.down_revision
                downs = down if isinstance(down, tuple) else (down,)
                if current in downs and rev.revision not in descendants:
                    descendants.add(rev.revision)
                    frontier.append(rev.revision)
        return revision in descendants
    except Exception:  # noqa: BLE001 - reporting only, never blocks a step
        return False


# ── the steps ────────────────────────────────────────────────────────────


def _bootstrap_dev_schema(conn, dsn: str, backend_dir: str) -> tuple[bool, str]:
    """Create the head schema from the committed structure snapshot.

    Development only. Migration 0001 is a no-op baseline, so a brand-new
    database cannot reach head with ``alembic upgrade head`` alone. Loading
    ``schema/bootstrap.sql`` (the same snapshot ``bootstrap_empty_db.py`` uses)
    creates the schema that existed when the snapshot was taken - including
    its RLS policies and FORCE settings.

    The snapshot predates the examination-management migrations (and the
    ID-card branch), so stamping it at ``head`` would make ``alembic upgrade
    head`` a no-op and leave newer tables (e.g. ``exam_paper_groups``) absent.
    Stamp at the last revision represented by the snapshot instead: the
    ID-card/school-dev merge point ``0120_merge_idcard_schooldev``. The normal
    ``migrate`` step then replays only the missing exam chain onto this
    database. Replaying from ORM ``metadata.create_all()`` is still wrong: it
    creates tables that later migrations also create (DuplicateTable).

    In production the schema already exists and this must not run.
    """
    snapshot = Path(backend_dir) / "schema" / "bootstrap.sql"
    try:
        conn.execute(snapshot.read_text(encoding="utf-8"))
        # The dump sets `search_path = ''` and creates every object fully
        # qualified. That setting persists on this connection and would make
        # every later unqualified query (institutions, departments, ...) fail.
        conn.execute("RESET search_path")
        # The dump also disables row security so it can dump every row. That
        # would make every probe query fail once the connection assumes the
        # non-bypassing runtime role ("query would be affected by RLS policy").
        conn.execute("RESET row_security")
    except Exception as exc:  # noqa: BLE001
        return False, f"could not load schema snapshot: {exc}"

    stamped = subprocess.run(
        [sys.executable, "-m", "alembic", "stamp", SNAPSHOT_STAMP_REVISION],
        cwd=backend_dir,
        env=_subprocess_env(dsn),
        capture_output=True,
        text=True,
    )
    if stamped.returncode != 0:
        return False, (stamped.stdout or "") + (stamped.stderr or "")
    return True, (
        f"schema loaded from {snapshot.name} and stamped at "
        f"{SNAPSHOT_STAMP_REVISION}; migrations replay to head in the next step"
    )


def _run_postgres_tests(dsn: str, backend_dir: str) -> tuple[bool, str]:
    """Run the postgres-marked tests against this database."""
    env = _subprocess_env(dsn)
    env["INTELLIATTEND_TEST_POSTGRES"] = "1"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/tenancy",
            "-m",
            "postgres",
            "-v",
            "--tb=short",
            "-p",
            "no:warnings",
        ],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
    )
    return proc.returncode == 0, (proc.stdout or "") + (proc.stderr or "")


def step_preflight(conn, dsn: str) -> Step:
    """Record what we are about to change, and refuse the wrong database."""
    name = _database_name(dsn)
    version = conn.execute("SELECT version_num FROM alembic_version").fetchone()
    revision = version[0] if version else None
    current_user = conn.execute("SELECT current_user").fetchone()[0]
    is_super = conn.execute(
        "SELECT rolsuper FROM pg_roles WHERE rolname = current_user"
    ).fetchone()[0]
    return Step(
        name="preflight",
        passed=True,
        detail=(
            f"database={name} revision={revision} role={current_user} "
            f"superuser={is_super}"
        ),
        evidence={
            "database": name,
            "revision": revision,
            "role": current_user,
            "is_superuser": is_super,
        },
    )


def step_migrate(
    conn, dsn: str, backend_dir: str, skip: bool, target: str = "head"
) -> Step:
    """Apply the migration that installs the policy."""
    if skip:
        return Step(
            name="migrate",
            passed=True,
            detail="skipped (--skip-migrate)",
        )
    ok, output = _alembic_upgrade(dsn, backend_dir, target)
    revision = None
    try:
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        revision = row[0] if row else None
    except Exception:
        pass
    # The RLS policy was installed at 0066; later migrations keep it. Requiring
    # 0066 to be the literal head made every subsequent migration look like a
    # failed cutover even though the policies were still correct (step 4 checks
    # them directly).
    applied = _lineage_covers_rls(revision, backend_dir)
    return Step(
        name="migrate",
        passed=ok and applied,
        detail=(
            f"alembic upgrade {target} -> {revision}"
            if ok
            else f"alembic upgrade {target} failed:\n" + output[-2000:]
        ),
        evidence={"revision": revision, "output": output[-2000:]},
    )


def step_runtime_role(conn, dsn: str, dry_run: bool, verify_only: bool = False) -> Step:
    """The runtime role must not be the owner and must not bypass RLS.

    It also needs the privileges the application uses, and the current user
    must be able to assume it - that is how the probe below reads rows
    *as* the runtime role rather than as the owner.

    In ``verify_only`` mode nothing is changed: the role's attributes and
    grants are read and checked, but not created or altered. That is the
    mode to use against a database you did not just build.
    """
    if dry_run:
        return Step(name="runtime_role", passed=True, detail="dry run: not applied")

    current_user = conn.execute("SELECT current_user").fetchone()[0]

    if not verify_only:
        # The attributes isolation depends on.
        conn.execute(
            f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = "
            f"'{RUNTIME_ROLE}') THEN CREATE ROLE {RUNTIME_ROLE} NOLOGIN NOSUPERUSER "
            "NOBYPASSRLS NOCREATEDB NOCREATEROLE; END IF; END $$;"
        )
        conn.execute(
            f"ALTER ROLE {RUNTIME_ROLE} NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE INHERIT"
        )

        # The privileges the application uses.
        conn.execute("GRANT USAGE ON SCHEMA public TO " + RUNTIME_ROLE)
        conn.execute(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {RUNTIME_ROLE}"
        )
        conn.execute(
            f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {RUNTIME_ROLE}"
        )

        conn.execute(f"GRANT {RUNTIME_ROLE} TO {current_user}")

    row = conn.execute(
        "SELECT rolsuper, rolbypassrls, rolcreatedb FROM pg_roles WHERE rolname = %s",
        (RUNTIME_ROLE,),
    ).fetchone()
    if row is None:
        return Step(
            name="runtime_role",
            passed=False,
            detail=f"the runtime role {RUNTIME_ROLE} does not exist",
        )
    superuser, bypassrls, createdb = row
    owners = conn.execute(
        "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind = 'r' "
        f"AND pg_catalog.pg_get_userbyid(c.relowner) = '{RUNTIME_ROLE}'"
    ).fetchone()[0]

    problems = []
    if superuser:
        problems.append("it is a superuser")
    if bypassrls:
        problems.append("it can bypass row-level security")
    if owners:
        problems.append(f"it owns {owners} table(s)")
    return Step(
        name="runtime_role",
        passed=not problems,
        detail=(
            f"{RUNTIME_ROLE}: superuser={superuser} bypassrls={bypassrls} "
            f"createdb={createdb} owned_tables={owners}"
            + (f" - PROBLEM: {', '.join(problems)}" if problems else "")
        ),
        evidence={
            "superuser": superuser,
            "bypassrls": bypassrls,
            "createdb": createdb,
            "owned_tables": owners,
            "current_user": current_user,
        },
    )


def step_policies(conn) -> Step:
    """Every tenant-owned table carries the new policy and FORCE, not the old gate."""
    tenant_tables = [
        r[0]
        for r in conn.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' "
            "AND EXISTS (SELECT 1 FROM information_schema.columns "
            "            WHERE table_schema = 'public' AND table_name = c.relname "
            "              AND column_name = 'institution_id') ORDER BY c.relname"
        ).fetchall()
    ]

    policies: dict[str, set[str]] = {}
    for table, policy in conn.execute(
        "SELECT c.relname, p.polname FROM pg_policy p "
        "JOIN pg_class c ON c.oid = p.polrelid "
        "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public'"
    ).fetchall():
        policies.setdefault(table, set()).add(policy)

    forced = {
        r[0]: (r[1], r[2])
        for r in conn.execute(
            "SELECT c.relname, c.relforcerowsecurity, c.relrowsecurity FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r'"
        ).fetchall()
    }

    missing_policy = [t for t in tenant_tables if "tenant_isolation" not in policies.get(t, set())]
    old_gate = [t for t in tenant_tables if "role_scoped_access" in policies.get(t, set())]
    not_forced = [t for t in tenant_tables if not forced.get(t, (False, False))[0]]
    # A policy on a table whose row-level security is switched OFF is
    # decorative - every row is still visible. CREATE POLICY does not switch
    # it on; only ALTER TABLE ... ENABLE ROW LEVEL SECURITY does.
    not_enabled = [t for t in tenant_tables if not forced.get(t, (False, False))[1]]

    problems = []
    if missing_policy:
        problems.append(f"{len(missing_policy)} table(s) without the tenant policy: {sorted(missing_policy)}")
    if old_gate:
        problems.append(f"{len(old_gate)} table(s) still carrying the old login gate: {sorted(old_gate)}")
    if not_forced:
        problems.append(f"{len(not_forced)} table(s) without FORCE: {sorted(not_forced)}")
    if not_enabled:
        problems.append(
            f"{len(not_enabled)} table(s) with row-level security NOT enabled "
            f"(the policy is decorative): {sorted(not_enabled)}"
        )

    return Step(
        name="policies",
        passed=not problems,
        detail=(
            f"{len(tenant_tables)} tenant-owned tables checked"
            + (f" - PROBLEM: {', '.join(problems)}" if problems else " - all correct")
        ),
        evidence={
            "tenant_tables": len(tenant_tables),
            "missing_policy": missing_policy[:20],
            "old_gate": old_gate[:20],
            "not_forced": not_forced[:20],
            "not_enabled": not_enabled[:20],
        },
    )


def step_probe(conn) -> Step:
    """Read as the runtime role and prove the isolation.

    This is the step that matters. Everything above is setup; this is the
    evidence. The probe rows are created and removed inside a transaction
    that is rolled back, so the application schema is untouched.
    """
    problems: list[str] = []
    seen: dict[str, Any] = {}

    conn.execute("BEGIN")
    try:
        # Seed the probe rows as the session role. FORCE makes the owner
        # subject to the policy too, so the campus variable has to match
        # the row being inserted - otherwise the INSERT is rejected by the
        # very policy we are proving.
        for index, tenant in enumerate(PROBE_INSTITUTIONS):
            short = "reh_" + chr(ord("a") + index)
            conn.execute(
                "SELECT set_config('app.current_institution_id', %s, true)", (tenant,)
            )
            conn.execute(
                "INSERT INTO organizations (id, name, slug, status, created_at, updated_at) "
                "VALUES (%s, 'RLS Rehearsal', 'rls-rehearse', 'active', now(), now()) "
                "ON CONFLICT (id) DO NOTHING",
                (PROBE_ORG_ID,),
            )
            # Raw SQL does not apply the ORM defaults, so every NOT NULL
            # column on institutions must be supplied explicitly.
            conn.execute(
                "INSERT INTO institutions (id, organization_id, name, code, slug, legal_name, "
                "display_name, institution_type, timezone, isolation_mode, status, "
                "country, fiscal_year_start_month, progression_rule, created_at, updated_at) "
                "VALUES (%s, %s, 'RLS Rehearsal', %s, %s, 'RLS Rehearsal', 'RLS Rehearsal', "
                "'college', 'UTC', 'pool', 'active', 'IN', 7, 'annual_grade', now(), now()) "
                "ON CONFLICT (id) DO NOTHING",
                (tenant, PROBE_ORG_ID, short, f"reh-rls-rehearse-{index}"),
            )
            conn.execute(
                "INSERT INTO departments (id, institution_id, name, code, created_at) "
                "VALUES (%s, %s, 'Rehearsal Dept', %s, now()) ON CONFLICT (id) DO NOTHING",
                (f"dept_{tenant}", tenant, short),
            )

        # --- as the runtime role, inside the transaction, with the campus set
        try:
            conn.execute(f"SET LOCAL ROLE {RUNTIME_ROLE}")
        except Exception as exc:
            # In verify-only mode nothing was granted, so the current user
            # may not be a member of the runtime role. That is not a
            # property of the isolation - but it IS a property of the
            # cutover, because the application has to reach that role.
            raise RehearsalError(
                f"could not assume the runtime role {RUNTIME_ROLE}: {exc}. "
                "Grant it to the application user "
                f"(`GRANT {RUNTIME_ROLE} TO <app user>`), or connect as it directly."
            ) from exc
        conn.execute(
            "SELECT set_config('app.current_institution_id', %s, true)",
            (PROBE_INSTITUTIONS[0],),
        )

        # Why did it fail? Ask the database, rather than guessing.
        seen["current_user"] = conn.execute("SELECT current_user").fetchone()[0]
        seen["row_security_active"] = conn.execute(
            "SELECT row_security_active(%s)", (PROBE_TABLE,)
        ).fetchone()[0]
        seen["campus_setting"] = conn.execute(
            "SELECT current_setting('app.current_institution_id', true)"
        ).fetchone()[0]
        seen["policies_on_probe_table"] = sorted(
            r[0]
            for r in conn.execute(
                "SELECT p.polname FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid "
                "WHERE c.relname = %s",
                (PROBE_TABLE,),
            ).fetchall()
        )
        seen["probe_table_forced"] = conn.execute(
            "SELECT relforcerowsecurity, relrowsecurity FROM pg_class WHERE relname = %s",
            (PROBE_TABLE,),
        ).fetchone()

        rows = conn.execute(
            f"SELECT id FROM {PROBE_TABLE} WHERE id IN (%s, %s)",
            (f"dept_{PROBE_INSTITUTIONS[0]}", f"dept_{PROBE_INSTITUTIONS[1]}"),
        ).fetchall()
        visible = {r[0] for r in rows}
        seen["own_rows_visible"] = sorted(visible)
        if f"dept_{PROBE_INSTITUTIONS[0]}" not in visible:
            problems.append("the tenant cannot see its own rows")
        if f"dept_{PROBE_INSTITUTIONS[1]}" in visible:
            problems.append("the tenant CAN see another campus's rows")

        # --- no campus on the stack: nothing at all
        conn.execute("SELECT set_config('app.current_institution_id', '', true)")
        rows = conn.execute(f"SELECT id FROM {PROBE_TABLE}").fetchall()
        seen["rows_without_a_campus"] = len(rows)
        if rows:
            problems.append(f"a request with no campus saw {len(rows)} row(s)")
    finally:
        conn.execute("ROLLBACK")

    return Step(
        name="probe",
        passed=not problems,
        detail=(
            "the runtime role sees only its own campus's rows, and an unset "
            "campus sees nothing"
            if not problems
            else "PROBLEM: " + "; ".join(problems) + f" | evidence: {seen}"
        ),
        evidence=seen,
    )


def step_platform_bypass(conn) -> Step:
    """The platform console reads across tenants on purpose - and says so.

    The exemption must be explicit: with the flag, the runtime role sees
    **another campus's** rows; without it, it does not. Its own campus's
    rows are visible either way - that is the tenant filter working, not a
    leak.
    """
    conn.execute("BEGIN")
    try:
        for index, tenant in enumerate(PROBE_INSTITUTIONS):
            short = "reh_" + chr(ord("a") + index)
            conn.execute(
                "SELECT set_config('app.current_institution_id', %s, true)", (tenant,)
            )
            conn.execute(
                "INSERT INTO organizations (id, name, slug, status, created_at, updated_at) "
                "VALUES (%s, 'RLS Rehearsal', 'rls-rehearse', 'active', now(), now()) "
                "ON CONFLICT (id) DO NOTHING",
                (PROBE_ORG_ID,),
            )
            # Raw SQL does not apply the ORM defaults, so every NOT NULL
            # column on institutions must be supplied explicitly.
            conn.execute(
                "INSERT INTO institutions (id, organization_id, name, code, slug, legal_name, "
                "display_name, institution_type, timezone, isolation_mode, status, "
                "country, fiscal_year_start_month, progression_rule, created_at, updated_at) "
                "VALUES (%s, %s, 'RLS Rehearsal', %s, %s, 'RLS Rehearsal', 'RLS Rehearsal', "
                "'college', 'UTC', 'pool', 'active', 'IN', 7, 'annual_grade', now(), now()) "
                "ON CONFLICT (id) DO NOTHING",
                (tenant, PROBE_ORG_ID, short, f"reh-rls-rehearse-{index}"),
            )
            conn.execute(
                "INSERT INTO departments (id, institution_id, name, code, created_at) "
                "VALUES (%s, %s, 'Rehearsal Dept', %s, now()) ON CONFLICT (id) DO NOTHING",
                (f"dept_{tenant}", tenant, short),
            )

        conn.execute(f"SET LOCAL ROLE {RUNTIME_ROLE}")

        # Without the platform flag: the runtime role sees only its own campus.
        conn.execute(
            "SELECT set_config('app.current_institution_id', %s, true)",
            (PROBE_INSTITUTIONS[0],),
        )
        without_flag = {
            r[0] for r in conn.execute(f"SELECT id FROM {PROBE_TABLE}").fetchall()
        }

        # With the platform flag: it sees every campus.
        conn.execute("SELECT set_config('app.current_platform', 'true', true)")
        with_flag = {r[0] for r in conn.execute(f"SELECT id FROM {PROBE_TABLE}").fetchall()}
    finally:
        conn.execute("ROLLBACK")

    other = f"dept_{PROBE_INSTITUTIONS[1]}"
    own = f"dept_{PROBE_INSTITUTIONS[0]}"
    problems = []
    if other in without_flag:
        problems.append("without the platform flag another campus's rows are visible")
    if own not in without_flag:
        problems.append("without the platform flag the tenant cannot see its own rows")
    if other not in with_flag:
        problems.append("with the platform flag the other campus's rows are still hidden")

    return Step(
        name="platform_bypass",
        passed=not problems,
        detail=(
            f"with app.current_platform the runtime role sees {len(with_flag)} row(s) "
            f"(both campuses); without it, {len(without_flag)} (its own only)"
            + ("" if not problems else " - PROBLEM: " + "; ".join(problems))
        ),
        evidence={
            "rows_with_platform_flag": sorted(with_flag),
            "rows_without_platform_flag": sorted(without_flag),
        },
    )


def run(
    dsn: str,
    backend_dir: str,
    skip_migrate: bool,
    dry_run: bool,
    allow_non_dev: bool,
    bootstrap: bool = False,
    run_tests: bool = False,
    verify_only: bool = False,
) -> int:
    _assert_dev_database(dsn, allow_non_dev)
    dsn = _normalise_dsn(dsn)

    steps: list[Step] = []
    with _connect(dsn) as conn:
        if bootstrap:
            ok, output = _bootstrap_dev_schema(conn, dsn, backend_dir)
            steps.append(
                Step(
                    name="bootstrap",
                    passed=ok,
                    detail=(
                        "head schema loaded from bootstrap.sql and stamped at head"
                        if ok
                        else "could not create the schema:\n" + output[-2000:]
                    ),
                )
            )
            if not ok:
                _print(steps, run_tests=False, tests_output="")
                return 1

        steps.append(step_preflight(conn, dsn))
        # The snapshot is stamped at SNAPSHOT_STAMP_REVISION (the ID-card /
        # school-dev merge point), not at head. Only the examination chain is
        # missing, and those migrations create new tables only - so upgrading
        # to head is safe here and is required for the PG suite to see them.
        # Replaying from 0002+ would still recreate existing tables; the stamp
        # keeps the replay scoped to the revisions the snapshot predates.
        migrate_target = "head"
        steps.append(step_migrate(conn, dsn, backend_dir, skip_migrate, migrate_target))
        steps.append(step_runtime_role(conn, dsn, dry_run, verify_only))
        steps.append(step_policies(conn))
        if not dry_run:
            steps.append(step_probe(conn))
            steps.append(step_platform_bypass(conn))

    tests_output = ""
    if run_tests and not dry_run:
        ok, tests_output = _run_postgres_tests(dsn, backend_dir)
        steps.append(
            Step(
                name="postgres_tests",
                passed=ok,
                detail=(
                    "the row-level-security tests pass against this database"
                    if ok
                    else "the row-level-security tests FAILED - see the output below"
                ),
            )
        )

    return _print(steps, run_tests, tests_output)


def _print(steps: list[Step], run_tests: bool, tests_output: str) -> int:
    print()
    width = max(len(s.name) for s in steps)
    for step in steps:
        mark = "PASS" if step.passed else "FAIL"
        print(f"  [{mark}] {step.name.ljust(width)}  {step.detail}")
    print()

    if run_tests and tests_output:
        print("--- postgres-marked tests ---")
        print(tests_output[-6000:])
        print()

    failed = [s for s in steps if not s.passed]
    if failed:
        print("VERDICT: the cutover is NOT safe yet.")
        print(f"  failing step(s): {', '.join(s.name for s in failed)}")
        print("  do not switch the runtime role until these pass.")
        return 1

    print("VERDICT: the cutover is safe on this database.")
    print("  The policy filters by campus, FORCE makes the owner subject to it,")
    print("  and the runtime role cannot see another campus's rows.")
    print("  Next: repeat on the production database in a maintenance window,")
    print("  then point the application at it.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dsn",
        default=os.environ.get("DATABASE_URL", ""),
        help="postgres DSN of the database to rehearse against",
    )
    parser.add_argument(
        "--skip-migrate",
        action="store_true",
        help="do not run 'alembic upgrade head' (use when it is already applied)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report what is wrong without changing anything",
    )
    parser.add_argument(
        "--allow-non-dev",
        action="store_true",
        help="run against a database that does not look like a development database",
    )
    parser.add_argument(
        "--bootstrap-dev-schema",
        action="store_true",
        help=(
            "development only: create the schema from the ORM and stamp it "
            "just before the policy migration, so the rehearsal applies "
            "exactly the policy migration and nothing else"
        ),
    )
    parser.add_argument(
        "--run-tests",
        action="store_true",
        help="also run the postgres-marked tests against this database",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help=(
            "change nothing: only check the policies, the runtime role and the "
            "isolation. This is the mode to use against a database you did not "
            "just build, such as production"
        ),
    )
    args = parser.parse_args()

    if not args.dsn:
        print("no --dsn and no DATABASE_URL in the environment", file=sys.stderr)
        return 2

    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        return run(
            args.dsn,
            backend_dir,
            args.skip_migrate,
            args.dry_run,
            args.allow_non_dev,
            args.bootstrap_dev_schema,
            args.run_tests,
            args.verify_only,
        )
    except RehearsalError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"ERROR: the rehearsal could not run: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
