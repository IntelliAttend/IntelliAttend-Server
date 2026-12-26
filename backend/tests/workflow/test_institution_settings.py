"""Typed institution settings - the contract tests.

The rules this pins:

  * an unregistered key cannot be stored;
  * a value of the wrong type is refused;
  * a value that fails its validator is refused, not silently repaired;
  * resolution walks the scope chain most-specific-first;
  * an unset key returns its registered default;
  * the fiscal year turns over in the tenant's own start month.
"""

from datetime import date

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.scope import fiscal_year, numbering_scope, scope_chain
from app.core.settings import (
    InvalidSettingValueError,
    SettingScope,
    UnknownSettingError,
    get_setting,
    resolve_setting,
    set_setting,
    spec_for,
)
from app.models.base import Base
from app.models.institution import Institution

TENANT_ID = "tenant_a"


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

    set_tenant_context(TenantContext(tenant_id=TENANT_ID, user_id="u-1", role="admin"))
    yield
    clear_tenant_context()


@pytest.fixture
async def session():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s
    await engine.dispose()


@pytest.mark.asyncio
async def test_an_unregistered_key_cannot_be_stored(session):
    with pytest.raises(UnknownSettingError):
        await set_setting("not_a_real_setting", 1, session=session)


@pytest.mark.asyncio
async def test_a_value_of_the_wrong_type_is_refused(session):
    with pytest.raises(InvalidSettingValueError):
        await set_setting("fiscal_year_start_month", "April", session=session)
    with pytest.raises(InvalidSettingValueError):
        await set_setting("admission_number_prefix", 42, session=session)


@pytest.mark.asyncio
async def test_a_validator_refuses_a_bad_value(session):
    # month 13 is not a month
    with pytest.raises(InvalidSettingValueError):
        await set_setting("fiscal_year_start_month", 13, session=session)
    # a prefix may not contain punctuation
    with pytest.raises(InvalidSettingValueError):
        await set_setting("admission_number_prefix", "ADM-2026!", session=session)
    # a domain must be a bare hostname
    with pytest.raises(InvalidSettingValueError):
        await set_setting("student_email_domain", "someone@school.edu", session=session)


@pytest.mark.asyncio
async def test_an_unset_key_returns_its_registered_default(session):
    # The platform default is July. A tenant with an institutions row gets
    # that row's value instead (see the next test).
    assert await get_setting("fiscal_year_start_month", session=session) == 7
    assert await get_setting("admission_number_prefix", session=session) == "ADM"


@pytest.mark.asyncio
async def test_a_stored_value_is_returned(session):
    await set_setting("fiscal_year_start_month", 7, session=session)
    assert await get_setting("fiscal_year_start_month", session=session) == 7


@pytest.mark.asyncio
async def test_the_institution_row_is_the_fallback_when_no_override_exists(session, _institution):
    """One source of truth: no setting row means read institutions directly."""
    from sqlalchemy import select

    inst = (await session.execute(select(Institution).where(Institution.id == TENANT_ID))).scalar_one()
    inst.fiscal_year_start_month = 4
    await session.flush()
    assert await get_setting("fiscal_year_start_month", session=session) == 4

    # An explicit override still wins over the institution row.
    await set_setting("fiscal_year_start_month", 7, session=session)
    assert await get_setting("fiscal_year_start_month", session=session) == 7


@pytest.mark.asyncio
async def test_the_scope_chain_resolves_most_specific_first(session):
    await set_setting(
        "admission_number_prefix", "INST", scope_type="institution", session=session
    )
    await set_setting(
        "admission_number_prefix", "CAMP", scope_type="campus", scope_id="c1", session=session
    )
    await set_setting(
        "admission_number_prefix", "PROG", scope_type="program", scope_id="p1", session=session
    )

    chain = scope_chain(
        institution_id=TENANT_ID, campus_id="c1", program_id="p1", section_id="s1"
    )
    assert await resolve_setting(session, "admission_number_prefix", scope_chain=chain) == "PROG"

    chain_no_program = scope_chain(institution_id=TENANT_ID, campus_id="c1")
    assert (
        await resolve_setting(session, "admission_number_prefix", scope_chain=chain_no_program)
        == "CAMP"
    )

    chain_institution_only = scope_chain(institution_id=TENANT_ID)
    assert (
        await resolve_setting(
            session, "admission_number_prefix", scope_chain=chain_institution_only
        )
        == "INST"
    )


@pytest.mark.asyncio
async def test_the_scope_chain_order_is_fixed_not_incidental(session):
    """A section always beats a program, even if the ids are reversed."""
    await set_setting(
        "receipt_number_prefix", "PROG", scope_type="program", scope_id="p1", session=session
    )
    await set_setting(
        "receipt_number_prefix", "SECT", scope_type="section", scope_id="s1", session=session
    )
    chain = scope_chain(
        institution_id=TENANT_ID, program_id="p1", section_id="s1"
    )
    assert chain[0][0] == SettingScope.SECTION.value
    assert await resolve_setting(session, "receipt_number_prefix", scope_chain=chain) == "SECT"


@pytest.mark.asyncio
async def test_setting_a_value_twice_updates_it(session):
    await set_setting("receipt_number_prefix", "R1", session=session)
    await set_setting("receipt_number_prefix", "R2", session=session)
    assert await get_setting("receipt_number_prefix", session=session) == "R2"


@pytest.mark.asyncio
async def test_an_unknown_scope_type_is_refused(session):
    with pytest.raises(InvalidSettingValueError):
        await set_setting(
            "receipt_number_prefix", "R", scope_type="galaxy", session=session
        )


# ── the fiscal year ───────────────────────────────────────────────────
def test_the_fiscal_year_turns_over_in_the_given_month():
    assert fiscal_year(date(2026, 3, 31), start_month=4) == "2025-26"
    assert fiscal_year(date(2026, 4, 1), start_month=4) == "2026-27"


def test_the_platform_default_fiscal_month_is_july():
    from app.core.constants import DEFAULT_FISCAL_START_MONTH

    assert DEFAULT_FISCAL_START_MONTH == 7
    assert fiscal_year(date(2026, 6, 30)) == "2025-26"
    assert fiscal_year(date(2026, 7, 1)) == "2026-27"


def test_the_fiscal_year_follows_the_tenants_own_start_month():
    # A school whose year starts in July.
    assert fiscal_year(date(2026, 6, 30), start_month=7) == "2025-26"
    assert fiscal_year(date(2026, 7, 1), start_month=7) == "2026-27"


def test_numbering_scope_is_per_campus_or_central():
    assert numbering_scope("c1") == "campus:c1"
    assert numbering_scope(None) == "institution"


def test_the_registry_is_closed_and_described():
    keys = spec_for("fiscal_year_start_month")
    assert keys.default == 7
    assert keys.description
    with pytest.raises(UnknownSettingError):
        spec_for("nope")
