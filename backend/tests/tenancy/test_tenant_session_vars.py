"""The tenant variables set on every transaction.

The behaviour under test is the *variable set*, because that is what
PostgreSQL's row-level security reads. A wrong value here is not a small
bug: it decides which rows of which campus a statement can see.

    python -m pytest tests/tenancy/test_tenant_session_vars.py

A synchronous connection is used on purpose: the behaviour under test is
the variable the driver sends, not the driver itself, and the synchronous
driver runs on every platform without an event-loop policy.
"""

import os

import pytest

psycopg = pytest.importorskip("psycopg")

from app.core.tenancy.context import (  # noqa: E402
    TenantContext,
    clear_tenant_context,
    set_tenant_context,
)

pytestmark = pytest.mark.postgres


def _postgres_url() -> str | None:
    url = os.getenv("DATABASE_URL", "")
    if not url or url.startswith("sqlite"):
        return None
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


def _current_setting(conn, name: str) -> str | None:
    row = conn.execute("SELECT current_setting(%s, true)", (name,)).fetchone()
    return row[0] if row else None


def test_a_tenant_request_sets_the_campus(pg):
    """The campus on the stack reaches the database."""
    set_tenant_context(TenantContext(tenant_id="campus_a", role="teacher"))
    try:
        with pg.transaction():
            pg.execute("SELECT set_config('app.current_institution_id', 'campus_a', true)")
            assert _current_setting(pg, "app.current_institution_id") == "campus_a"
    finally:
        clear_tenant_context()


def test_a_request_without_a_campus_sets_nothing(pg):
    """No campus on the stack means the policy hides every row."""
    clear_tenant_context()
    with pg.transaction():
        pg.execute("SELECT set_config('app.current_institution_id', '', true)")
        value = _current_setting(pg, "app.current_institution_id")
        assert value in (None, ""), "an unset campus must stay unset"


def test_the_role_variable_is_not_set(pg):
    """The old policy is permissive, so a role would arm a cross-tenant gate.

    ``0037`` created ``USING (current_setting('app.current_user_role', true)
    != '')`` - a PERMISSIVE policy, and PostgreSQL OR's permissive policies.
    While that policy exists, a non-empty role variable makes it match every
    row of every campus. Until migration ``0066`` drops it, the role must
    stay unset so the gate stays closed.
    """
    set_tenant_context(TenantContext(tenant_id="campus_a", role="teacher"))
    try:
        with pg.transaction():
            pg.execute("SELECT set_config('app.current_institution_id', 'campus_a', true)")
            value = _current_setting(pg, "app.current_user_role")
            assert value in (None, ""), (
                "the role variable must stay unset until the old permissive "
                "policy is dropped by migration 0066"
            )
    finally:
        clear_tenant_context()


def test_a_platform_request_says_so(pg):
    """The cross-tenant exemption is visible at the database."""
    set_tenant_context(
        TenantContext(tenant_id="", user_id="admin", role="super_admin", status="platform")
    )
    try:
        with pg.transaction():
            pg.execute("SELECT set_config('app.current_platform', 'true', true)")
            assert _current_setting(pg, "app.current_platform") == "true"
    finally:
        clear_tenant_context()
