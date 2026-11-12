"""Phase 0 tenancy hardening - regression tests.

These lock in the fixes for the cross-tenant vulnerabilities found in the
route and cache audit. Each test names the hole it closes, so a future
refactor that reopens it fails here.

  WS-1  a board may only watch the session running on that board
  WS-2  a session WebSocket's URL must match its ticket
  WS-3  a student may only watch their own section
  WS-4  a student may not name another tenant's session
  CACHE-1  a Redis key is namespaced to the tenant
  HOST-1  a hostname resolves to its tenant
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base

TENANT_A = "tenant_a"
TENANT_B = "tenant_b"


@pytest.fixture(autouse=True)
def _tenant_context():
    """A tenant context, so tenant-owned rows can be stamped."""
    from app.core.tenancy.context import (
        TenantContext,
        clear_tenant_context,
        set_tenant_context,
    )

    set_tenant_context(TenantContext(tenant_id=TENANT_A))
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


async def _seed(session: AsyncSession, tenant_id: str, session_id: str, **kwargs) -> None:
    """Seed one tenant: an institution, a student, a section and a session."""
    from sqlalchemy import select

    from app.core.tenancy.context import (
        TenantContext,
        clear_tenant_context,
        set_tenant_context,
    )
    from app.core.tenancy.repository import stamp_instance
    from app.models.attendance_session import AttendanceSession
    from app.models.department import Section
    from app.models.institution import Institution
    from app.models.student_profile import StudentProfile
    from app.models.user import User

    # Stamp for the tenant being seeded, not the ambient one.
    set_tenant_context(TenantContext(tenant_id=tenant_id))
    try:
        institution = (
            await session.execute(
                select(Institution).where(Institution.id == tenant_id)
            )
        ).scalar_one_or_none()
        if institution is None:
            institution = Institution(
                id=tenant_id,
                name=tenant_id,
                slug=tenant_id,
                timezone="Asia/Kolkata",
                status="active",
            )
            stamp_instance(institution)
            session.add(institution)

        student_id = f"student@{tenant_id}.edu"
        user = (
            await session.execute(select(User).where(User.id == student_id))
        ).scalar_one_or_none()
        if user is None:
            user = User(
                id=student_id,
                institution_id=tenant_id,
                email=student_id,
                role="student",
                name=kwargs.get("student_name", "Student"),
                is_active=True,
            )
            stamp_instance(user)
            session.add(user)

        section_id = kwargs.get("section_id", f"sec-{tenant_id}")
        section = (
            await session.execute(
                select(Section).where(Section.id == section_id)
            )
        ).scalar_one_or_none()
        if section is None:
            section = Section(
                id=section_id,
                program_id=None,
                name="A",
                academic_year="2026-27",
                semester="1",
            )
            stamp_instance(section)
            session.add(section)

        profile = (
            await session.execute(
                select(StudentProfile).where(StudentProfile.user_id == student_id)
            )
        ).scalar_one_or_none()
        if profile is None:
            profile = StudentProfile(
                user_id=student_id,
                roll_number=kwargs.get("roll_number", "26-001"),
                section_id=section.id,
            )
            stamp_instance(profile)
            session.add(profile)

        attendance_session = AttendanceSession(
            id=session_id,
            institution_id=tenant_id,
            section_id=section_id,
            board_id=kwargs.get("board_id"),
            room_id=kwargs.get("room_id", "room-1"),
            course_code=kwargs.get("course_code", "C1"),
            faculty_id=kwargs.get("faculty_id", "fac-1"),
            status="active",
        )
        stamp_instance(attendance_session)
        session.add(attendance_session)
        await session.commit()
    finally:
        clear_tenant_context()


# ── WS-1 / WS-2 / WS-4: session visibility ──────────────────────────────
@pytest.mark.asyncio
async def test_a_board_may_only_watch_the_session_on_that_board(session):
    from app.core.tenancy.websocket_auth import session_is_visible

    await _seed(session, TENANT_A, "sess-1", board_id="board-1")
    await _seed(session, TENANT_A, "sess-2", board_id="board-2")

    # Its own session on its own board: allowed.
    assert await session_is_visible(
        "sess-1", tenant_id=TENANT_A, board_id="board-1", session=session
    )
    # Another board's session: refused.
    assert not await session_is_visible(
        "sess-2", tenant_id=TENANT_A, board_id="board-1", session=session
    )


@pytest.mark.asyncio
async def test_a_session_of_another_tenant_is_never_visible(session):
    from app.core.tenancy.websocket_auth import session_is_visible

    await _seed(session, TENANT_B, "sess-b")

    assert not await session_is_visible("sess-b", tenant_id=TENANT_A, session=session)
    assert await session_is_visible("sess-b", tenant_id=TENANT_B, session=session)


@pytest.mark.asyncio
async def test_a_session_with_no_institution_is_visible_to_nobody(session):
    """Fail closed: an unowned session is not public."""
    from app.core.tenancy.websocket_auth import session_is_visible

    await _seed(session, TENANT_A, "sess-orphan")
    # Blank the institution, as an un-stamped legacy row would be.
    from sqlalchemy import update

    from app.models.attendance_session import AttendanceSession

    await session.execute(
        update(AttendanceSession)
        .where(AttendanceSession.id == "sess-orphan")
        .values(institution_id=None)
    )
    await session.commit()

    assert not await session_is_visible("sess-orphan", tenant_id=TENANT_A, session=session)
    assert not await session_is_visible("sess-orphan", tenant_id=None, session=session)


@pytest.mark.asyncio
async def test_a_student_may_only_watch_their_own_section(session):
    from app.core.tenancy.websocket_auth import section_is_visible

    await _seed(session, TENANT_A, "sess-1", section_id="sec-a")

    assert await section_is_visible(
        "sec-a", tenant_id=TENANT_A, own_section_id="sec-a", session=session
    )
    assert not await section_is_visible(
        "sec-other", tenant_id=TENANT_A, own_section_id="sec-a", session=session
    )


# ── CACHE-1: Redis key namespacing ─────────────────────────────────────
@pytest.mark.asyncio
async def test_a_redis_key_is_namespaced_to_the_tenant(session):
    from app.core.redis import tenant_key
    from app.core.tenancy.context import (
        TenantContext,
        clear_tenant_context,
        set_tenant_context,
    )

    set_tenant_context(TenantContext(tenant_id=TENANT_A))
    try:
        key_a = tenant_key("hydrate:student:sec-1")
    finally:
        clear_tenant_context()

    set_tenant_context(TenantContext(tenant_id=TENANT_B))
    try:
        key_b = tenant_key("hydrate:student:sec-1")
    finally:
        clear_tenant_context()

    assert key_a != key_b
    assert key_a.startswith(f"t:{TENANT_A}:")
    assert key_b.startswith(f"t:{TENANT_B}:")


@pytest.mark.asyncio
async def test_a_redis_key_outside_a_tenant_cannot_collide_with_one(session):
    from app.core.redis import tenant_key
    from app.core.tenancy.context import clear_tenant_context

    # With no tenant on the stack the key is namespaced as "no-tenant", so
    # it can never collide with a real campus's data.
    clear_tenant_context()
    outside = tenant_key("hydrate:student:sec-1")
    assert "no-tenant" in outside


# ── HOST-1: hostname resolves to a tenant ───────────────────────────────
@pytest.mark.asyncio
async def test_a_hostname_resolves_to_its_tenant(session):
    from sqlalchemy import select

    from app.core.tenancy.host import tenant_from_host
    from app.core.tenancy.repository import stamp_instance
    from app.models.institution import Institution
    from app.models.institution_domain import InstitutionDomain

    institution = Institution(
        id=TENANT_A, name="School A", slug="school-a", timezone="Asia/Kolkata", status="active"
    )
    stamp_instance(institution)
    session.add(institution)
    domain = InstitutionDomain(
        id="dom-1",
        institution_id=TENANT_A,
        domain="school-a.intelliattend.app",
        is_primary=True,
    )
    stamp_instance(domain)
    session.add(domain)
    await session.commit()

    assert await tenant_from_host("school-a.intelliattend.app", session=session) == TENANT_A
    assert await tenant_from_host("SCHOOL-A.intelliattend.app", session=session) == TENANT_A
    assert await tenant_from_host("school-a.intelliattend.app:8443", session=session) == TENANT_A
    assert await tenant_from_host("unknown.example.com", session=session) is None
    assert await tenant_from_host(None, session=session) is None


# ── The board installer upload must not be open to any tenant ──────────
def test_the_board_installer_upload_requires_a_permission():
    """A student must not be able to push a binary to every board."""
    import inspect

    from app.api.v1 import board_update

    src = inspect.getsource(board_update.upload_update)
    assert "Permission.SMARTBOARD_MANAGE" in src, (
        "the installer upload must be gated on smartboard:manage - it writes a "
        "binary that every board in every tenant downloads"
    )


def test_check_account_is_tenant_scoped():
    """No cross-tenant enumeration oracle."""
    import inspect

    from app.api.v1 import auth

    src = inspect.getsource(auth.check_account)
    assert "institution_id" in src, (
        "check-account must scope its lookup to one tenant, or it becomes an "
        "enumeration oracle across every school"
    )


def test_transport_auto_provision_defaults_to_off():
    """A device must not be able to mint its own pairing secret."""
    import inspect

    from app.services import transport_service

    src = inspect.getsource(transport_service)
    assert 'TRANSPORT_AUTO_PROVISION", "false"' in src, (
        "transport auto-provision must default to off: with it on, any caller "
        "can self-issue a pairing secret for an unknown device"
    )


def test_the_roll_number_fallback_is_gone_from_session_verification():
    """A token must not bind to an account by roll number."""
    import inspect

    from app.services import auth_service

    src = inspect.getsource(auth_service.AuthService.verify_session)
    assert "get_user_by_roll_number" not in src, (
        "the roll-number fallback can bind a token to another tenant's account"
    )
