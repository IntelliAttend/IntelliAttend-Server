"""Shared fixtures for the workflow/spine tests.

Every workflow test runs against a tenant. The tenant needs an
``institutions`` row, because that is what production has - the auth layer
refuses a user whose institution does not exist, and the identity helper
resolves the student's email domain from the institution's own domain.

Creating the row here keeps every test honest: it exercises the real path
rather than a fallback that only exists for tests.
"""

import pytest

TENANT_ID = "tenant_a"


@pytest.fixture(autouse=True)
def _tenant_context():
    """Every tenant-scoped read and write needs a context. Fail closed."""
    from app.core.tenancy.context import (
        TenantContext,
        clear_tenant_context,
        set_tenant_context,
    )

    set_tenant_context(TenantContext(tenant_id=TENANT_ID, user_id="u-1", role="admin"))
    yield
    clear_tenant_context()


@pytest.fixture
async def session():
    """A session against an in-memory database with the schema created.

    Modules that need their own seed override this.
    """
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from sqlalchemy.pool import StaticPool

    from app.models.base import Base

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


@pytest.fixture(autouse=True)
async def _institution(session, _tenant_context):
    """The tenant row. Created in the test's own database."""
    from sqlalchemy import select

    from app.models.institution import Institution

    existing = (
        await session.execute(
            select(Institution).where(Institution.id == TENANT_ID)
        )
    ).scalar_one_or_none()
    if existing is None:
        session.add(
            Institution(
                id=TENANT_ID,
                name="Test School",
                code="test",
                slug="test-school",
                domain="test-school.edu",
                timezone="Asia/Kolkata",
                status="active",
            )
        )
        await session.commit()
    return existing


@pytest.fixture(autouse=True)
async def _academic_year(session, _institution):
    """A configured academic year, because a year is not a free string (A5).

    Production always has academic_terms rows; tests must too or enrolment
    would only pass through a fallback that does not exist in production.
    """
    from sqlalchemy import select

    from app.models.academic_term import AcademicTerm

    row = (
        await session.execute(
            select(AcademicTerm).where(
                AcademicTerm.institution_id == TENANT_ID,
                AcademicTerm.academic_year == "2026-27",
            )
        )
    ).scalar_one_or_none()
    if row is None:
        session.add(
            AcademicTerm(status="active", 
                id="term-2026-27",
                institution_id=TENANT_ID,
                code="2026-27-I",
                name="2026-27 I-Sem",
                academic_year="2026-27",
                semester="I-Sem",
                term_scheme="semester",
                term_no=1,
                source="confirmed",
            )
        )
        await session.commit()
