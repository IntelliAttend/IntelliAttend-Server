"""The tenant leak test.

A deliberate cross-tenant read must return **zero rows**, not an error.

This is the test that proves the backstop works. If a policy is missing, or
the tenant variable is not set, or the runtime role bypasses RLS, this test
fails - which is the point.

It runs against a real PostgreSQL with the schema migrated, because the
behaviour under test is PostgreSQL's row-level security.

    python -m pytest tests/tenancy/test_tenant_leak.py -m postgres

The marker skips when no PostgreSQL is reachable, so the suite still runs
on a laptop with only SQLite.

The probe table is ``departments``: it carries ``institution_id``, so the
tenant policy covers it, and its only foreign key is to ``institutions`` -
so a test can seed it without building a whole academic year first.
``institutions`` itself is deliberately *not* used as the probe: the tenant
registry is not a tenant-owned table, so it carries no policy, and a test
against it would prove nothing about isolation.

The isolation probes run **as the runtime role**, not as the owner. That is
the whole point: a superuser bypasses row-level security by definition, and
so does the table owner unless FORCE is set. A probe run as the owner
would pass no matter what the policy said - which is exactly the mistake
this file exists to prevent.

A **synchronous** connection is used on purpose: the behaviour under test
is PostgreSQL's policy evaluation, not the driver, and the synchronous
driver runs on every platform without an event-loop policy.
"""

import os

import pytest

psycopg = pytest.importorskip("psycopg")

TENANT_A = "tenant_leak_a"
TENANT_B = "tenant_leak_b"
RUNTIME_ROLE = "intelliattend_app"

pytestmark = pytest.mark.postgres


def _postgres_url() -> str | None:
    url = os.getenv("DATABASE_URL", "")
    if not url or url.startswith("sqlite"):
        return None
    # The sync driver, whatever the app's async URL looked like.
    for prefix in ("postgresql+asyncpg://", "postgresql+psycopg://", "postgresql+psycopg2://"):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix) :]
    return url


@pytest.fixture
def pg():
    url = _postgres_url()
    if not url:
        pytest.skip("no PostgreSQL configured (set DATABASE_URL to a postgres:// URL)")
    with psycopg.connect(url, autocommit=True) as conn:
        yield conn


@pytest.fixture
def runtime_role(pg):
    """The role the application connects as once the backstop is armed.

    The isolation probes have to run as this role. A superuser - and the
    table owner, unless FORCE is set - bypasses row-level security by
    definition, so a probe run as them proves nothing.
    """
    # The role name is a constant in this module, so it is inlined rather
    # than parameterised: psycopg reads every % in the statement as a
    # placeholder, which would clash with PostgreSQL's own %I.
    pg.execute(
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '"
        + RUNTIME_ROLE
        + "') THEN CREATE ROLE "
        + RUNTIME_ROLE
        + " NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE; END IF; END $$;"
    )
    pg.execute(f"ALTER ROLE {RUNTIME_ROLE} NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE")
    pg.execute(f"GRANT USAGE ON SCHEMA public TO {RUNTIME_ROLE}")
    pg.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {RUNTIME_ROLE}"
    )
    pg.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {RUNTIME_ROLE}")
    current_user = pg.execute("SELECT current_user").fetchone()[0]
    pg.execute(f"GRANT {RUNTIME_ROLE} TO {current_user}")
    return RUNTIME_ROLE


def _seed(conn) -> None:
    """One row per tenant in a table the policy covers.

    The campus variable is set before each insert because FORCE subjects
    even the owner to the policy, and the policy's insert check is the same
    expression as its read check.
    """
    for tenant, slug, short in ((TENANT_A, "leak-a", "lk_a"), (TENANT_B, "leak-b", "lk_b")):
        conn.execute(
            "SELECT set_config('app.current_institution_id', %s, true)", (tenant,)
        )
        # Raw SQL does not apply the ORM defaults, so every NOT NULL column
        # on institutions must be supplied explicitly.
        conn.execute(
            "INSERT INTO organizations (id, name, slug, status) "
            "VALUES (%s, %s, %s, 'active') ON CONFLICT (id) DO NOTHING",
            (f"org_{tenant}", "Leak Group", f"org-{slug}"),
        )
        conn.execute(
            "INSERT INTO institutions (id, organization_id, name, code, slug, legal_name, "
            "display_name, institution_type, timezone, isolation_mode, status, "
            "country, fiscal_year_start_month, progression_rule, created_at, updated_at) "
            "VALUES (%s, %s, 'Leak Test', %s, %s, 'Leak Test', 'Leak Test', 'college', "
            "'UTC', 'pool', 'active', 'IN', 7, 'annual_grade', now(), now()) "
            "ON CONFLICT (id) DO NOTHING",
            (tenant, f"org_{tenant}", short, slug),
        )
        conn.execute(
            "INSERT INTO departments (id, institution_id, name, code, created_at) VALUES "
            "(%s, %s, 'Leak Dept', %s, now()) ON CONFLICT (id) DO NOTHING",
            (f"dept_{tenant}", tenant, short),
        )


def _set_campus(conn, tenant_id: str) -> None:
    conn.execute(
        "SELECT set_config('app.current_institution_id', %s, true)", (tenant_id,)
    )


def test_a_cross_tenant_read_returns_zero_rows(pg, runtime_role):
    """The core guarantee: tenant A cannot see tenant B's rows."""
    with pg.transaction():
        _seed(pg)
        pg.execute(f"SET LOCAL ROLE {runtime_role}")
        _set_campus(pg, TENANT_A)
        rows = pg.execute(
            "SELECT id FROM departments WHERE id IN (%s, %s)",
            (f"dept_{TENANT_A}", f"dept_{TENANT_B}"),
        ).fetchall()
        visible = {r[0] for r in rows}
        assert f"dept_{TENANT_A}" in visible, "the tenant must see its own rows"
        assert f"dept_{TENANT_B}" not in visible, (
            "the tenant must not see another tenant's rows"
        )


def test_an_unset_tenant_sees_nothing(pg, runtime_role):
    """No tenant on the stack means no rows. Fail closed."""
    with pg.transaction():
        _seed(pg)
        pg.execute(f"SET LOCAL ROLE {runtime_role}")
        _set_campus(pg, "")
        rows = pg.execute("SELECT id FROM departments").fetchall()
        assert rows == [], "with no tenant set, every row must be hidden"


def test_the_platform_bypass_is_explicit(pg, runtime_role):
    """The platform console reads across tenants - but only when it says so."""
    with pg.transaction():
        _seed(pg)

        pg.execute(f"SET LOCAL ROLE {runtime_role}")
        _set_campus(pg, "")
        rows = pg.execute("SELECT id FROM departments").fetchall()
        assert rows == [], "without the platform flag every row must be hidden"

        pg.execute("SELECT set_config('app.current_platform', 'true', true)")
        rows = pg.execute("SELECT id FROM departments").fetchall()
        visible = {r[0] for r in rows}
        assert f"dept_{TENANT_A}" in visible
        assert f"dept_{TENANT_B}" in visible


def test_the_policy_is_actually_on_the_table(pg):
    """The table must have the tenant policy, not the old login gate."""
    rows = pg.execute(
        "SELECT c.relname, p.polname FROM pg_policy p "
        "JOIN pg_class c ON c.oid = p.polrelid "
        "WHERE c.relname IN ('attendance_records', 'departments')"
    ).fetchall()
    by_table: dict[str, set[str]] = {}
    for table, policy in rows:
        by_table.setdefault(table, set()).add(policy)
    for table in ("attendance_records", "departments"):
        names = by_table.get(table, set())
        assert "tenant_isolation" in names, f"{table}: the tenant policy is missing: {names}"
        assert "role_scoped_access" not in names, (
            f"{table}: the old login-gate policy is still in place"
        )


def test_the_runtime_role_cannot_bypass_rls(pg):
    """The API must not run as a role that ignores the policy."""
    rows = pg.execute(
        "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = %s", (RUNTIME_ROLE,)
    ).fetchall()
    assert rows, "the runtime role does not exist"
    assert not rows[0][0], "the runtime role must not be a superuser"
    assert not rows[0][1], "the runtime role must not bypass row-level security"


def test_the_tables_are_forced(pg):
    """FORCE means the owner is subject to the policy too.

    The check is both halves: row-level security must be *enabled* and it
    must be *forced*. A policy on a table whose RLS is switched off is
    decorative - CREATE POLICY does not switch it on.
    """
    rows = pg.execute(
        "SELECT relname, relforcerowsecurity, relrowsecurity FROM pg_class "
        "WHERE relname IN ('attendance_records', 'sections', 'enrollments', 'departments')"
    ).fetchall()
    assert rows
    for name, forced, enabled in rows:
        assert enabled, f"{name} does not have row-level security enabled"
        assert forced, f"{name} does not FORCE row-level security"


def test_every_tenant_table_has_the_policy_enabled(pg):
    """No tenant-owned table may be left without row-level security.

    One table without it is one table that leaks. This is the check that
    catches a migration that creates a policy but forgets to switch RLS on.
    """
    tenant_tables = [
        r[0]
        for r in pg.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' "
            "AND EXISTS (SELECT 1 FROM information_schema.columns "
            "            WHERE table_schema = 'public' AND table_name = c.relname "
            "              AND column_name = 'institution_id') ORDER BY c.relname"
        ).fetchall()
    ]
    assert tenant_tables, "no tenant-owned tables found - is the schema migrated?"

    unprotected = []
    for table in tenant_tables:
        row = pg.execute(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = %s",
            (table,),
        ).fetchone()
        policies = {
            r[0]
            for r in pg.execute(
                "SELECT p.polname FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid "
                "WHERE c.relname = %s",
                (table,),
            ).fetchall()
        }
        if not row or not row[0] or "tenant_isolation" not in policies:
            unprotected.append(table)

    assert not unprotected, (
        f"{len(unprotected)} tenant-owned table(s) are not protected by the tenant "
        f"policy with row-level security enabled: {unprotected[:10]}"
    )
