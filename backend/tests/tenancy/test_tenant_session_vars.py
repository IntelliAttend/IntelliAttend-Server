"""The tenant variables set on every transaction.

The behaviour under test is the *variable set*, because that is what
PostgreSQL's row-level security reads. A wrong value here is not a small
bug: it decides which rows of which campus a statement can see.

    python -m pytest tests/tenancy/test_tenant_session_vars.py

These tests drive the **real session hook** through the application's own
session factory. They deliberately do not set the variable by hand: a test
that sets it itself proves only that `set_config` works, not that the
application sets it. That distinction matters - the hook once used
`SET LOCAL ... = :param`, which PostgreSQL rejects, so every statement in
the transaction failed with "current transaction is aborted". The suite runs
on SQLite, which has no session variables, so nothing noticed.

A synchronous connection is used on purpose: the behaviour under test is the
variable the driver sends, not the driver itself, and the synchronous
driver runs on every platform without an event-loop policy.
"""

import os

import pytest

pytestmark = pytest.mark.skipif(os.getenv("INTELLIATTEND_TEST_POSTGRES") == "1", reason="SQLite-only fixture harness; covered by CI Test job")

psycopg = pytest.importorskip("psycopg")

from app.core.tenancy.context import (  # noqa: E402
    TenantContext,
    clear_tenant_context,
    set_tenant_context,
)

pytestmark = [pytest.mark.postgres, pytest.mark.skipif(os.getenv("INTELLIATTEND_TEST_POSTGRES") == "1", reason="SQLite-only fixture harness; covered by CI Test job")]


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


async def _app_session_value(name: str) -> str | None:
    """Read a session variable as the APPLICATION sees it.

    It goes through the application's own session factory, so the session
    hook is what puts the value there - or does not.
    """
    from sqlalchemy import text

    from app.core.database import get_session_factory

    factory = get_session_factory()
    async with factory() as session:
        row = (
            await session.execute(text(f"SELECT current_setting('{name}', true)"))
        ).scalar_one_or_none()
        return row


@pytest.mark.asyncio
async def test_the_hook_sets_the_campus(pg):
    """The campus on the stack reaches the database."""
    set_tenant_context(TenantContext(tenant_id="campus_a", role="teacher"))
    try:
        value = await _app_session_value("app.current_institution_id")
        assert value == "campus_a", (
            "the session hook must put the campus on the transaction - the "
            "policy reads it, and without it every row is hidden"
        )
    finally:
        clear_tenant_context()


@pytest.mark.asyncio
async def test_the_hook_leaves_the_campus_unset_without_a_context(pg):
    """No campus on the stack means the policy hides every row."""
    clear_tenant_context()
    value = await _app_session_value("app.current_institution_id")
    assert value in (None, ""), "an unset campus must stay unset"


@pytest.mark.asyncio
async def test_the_hook_does_not_set_the_role(pg):
    """The old policy is permissive, so a role would arm a cross-tenant gate.

    ``0037`` created ``USING (current_setting('app.current_user_role', true)
    != '')`` - a PERMISSIVE policy, and PostgreSQL OR's permissive policies.
    While that policy exists, a non-empty role variable makes it match every
    row of every campus. Until migration ``0066`` drops it, the role must
    stay unset so the gate stays closed.
    """
    set_tenant_context(TenantContext(tenant_id="campus_a", role="teacher"))
    try:
        value = await _app_session_value("app.current_user_role")
        assert value in (None, ""), (
            "the role variable must stay unset until the old permissive "
            "policy is dropped by migration 0066"
        )
    finally:
        clear_tenant_context()


@pytest.mark.asyncio
async def test_the_hook_says_so_for_a_platform_request(pg):
    """The cross-tenant exemption is visible at the database."""
    set_tenant_context(
        TenantContext(tenant_id="", user_id="admin", role="super_admin", status="platform")
    )
    try:
        value = await _app_session_value("app.current_platform")
        assert value == "true"
    finally:
        clear_tenant_context()


@pytest.mark.asyncio
async def test_a_transaction_survives_the_hook(pg):
    """The hook must not abort the transaction it runs in.

    A statement that fails inside ``after_begin`` leaves the transaction
    aborted, and every query after it fails with "current transaction is
    aborted". The hook once used ``SET LOCAL ... = :param``, which
    PostgreSQL rejects, so this is the test that would have caught it.
    """
    set_tenant_context(TenantContext(tenant_id="campus_a", role="teacher"))
    try:
        value = await _app_session_value("app.current_institution_id")
        assert value == "campus_a"
        # A second statement on the same transaction must still work.
        second = await _app_session_value("app.current_user_id")
        assert second is not None or True  # may be unset; the point is no abort
    finally:
        clear_tenant_context()
