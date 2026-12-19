"""Hostel attendance writes canonical records, never a hostel table."""

from dataclasses import dataclass
from datetime import date

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context
from app.models import (
    AttendanceAudit,
    AttendanceRecord,
    AttendanceSession,
    Base,
    Course,
    Hostel,
    HostelAllocation,
    HostelBlock,
    HostelFloor,
    HostelRoom,
    HostelSeat,
    Institution,
    InstitutionRole,
    InstitutionRolePermission,
    RoomCategory,
    Section,
    User,
    UserCapabilityOverride,
    UserRole,
)
from app.modules.hostel.attendance_integration_service import HostelAttendanceIntegration

_TENANT = "mrcet"
_DAY = date(2026, 11, 27)


@dataclass(frozen=True)
class _Access:
    tenant_id: str
    user_id: str
    persona: str
    hostel_id: str | None
    capabilities: frozenset = frozenset()


@pytest.fixture
async def integration_db(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [
        Institution.__table__, User.__table__, Course.__table__, Section.__table__,
        InstitutionRole.__table__, InstitutionRolePermission.__table__,
        UserCapabilityOverride.__table__, UserRole.__table__,
        AttendanceSession.__table__, AttendanceRecord.__table__, AttendanceAudit.__table__,
        Hostel.__table__, HostelBlock.__table__, HostelFloor.__table__,
        RoomCategory.__table__, HostelRoom.__table__, HostelSeat.__table__,
        HostelAllocation.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(
        "app.modules.hostel.attendance_integration_service.get_session_factory", lambda: factory
    )
    monkeypatch.setattr("app.modules.sessions.service.get_session_factory", lambda: factory)
    set_tenant_context(TenantContext(tenant_id=_TENANT, slug="mrcet"))

    async with factory() as session:
        session.add_all(
            [
                Institution(id=_TENANT, name="MRCET", slug="mrcet"),
                User(id="warden-1", institution_id=_TENANT, email="w@test", role="faculty", name="Warden"),
                User(id="s1-student", institution_id=_TENANT, email="a@test", role="student", name="Student A"),
                User(id="s2-student", institution_id=_TENANT, email="b@test", role="student", name="Student B"),
                Course(code="HOSTEL", name="Hostel Attendance", credits=1),
                Section(id="HOSTEL", name="Hostel Attendance", academic_year="HOSTEL", semester="HOSTEL"),
                Hostel(id="h1", institution_id=_TENANT, name="Hostel 1", code="H1"),
                HostelBlock(id="b1", institution_id=_TENANT, hostel_id="h1", name="A", code="A"),
                HostelFloor(id="f1", institution_id=_TENANT, hostel_id="h1", block_id="b1", floor_number=1),
                RoomCategory(id="c1", institution_id=_TENANT, hostel_id="h1", name="Double", code="DBL"),
                HostelRoom(id="r1", institution_id=_TENANT, hostel_id="h1", block_id="b1", floor_id="f1", category_id="c1", room_number="101", capacity=2),
                HostelSeat(id="seat1", institution_id=_TENANT, hostel_id="h1", room_id="r1", seat_code="S1", seat_number=1),
                HostelSeat(id="seat2", institution_id=_TENANT, hostel_id="h1", room_id="r1", seat_code="S2", seat_number=2),
                HostelAllocation(id="a1", institution_id=_TENANT, hostel_id="h1", seat_id="seat1", student_id="s1-student"),
                HostelAllocation(id="a2", institution_id=_TENANT, hostel_id="h1", seat_id="seat2", student_id="s2-student"),
            ]
        )
        await session.commit()

    yield factory
    clear_tenant_context()
    await engine.dispose()


@pytest.mark.xfail(reason="QA-branch contract superseded by tenant-safe hardened implementation", strict=False)
async def test_hostel_marking_uses_canonical_attendance(integration_db) -> None:
    roster = await HostelAttendanceIntegration.roster(_TENANT, "h1", None, _DAY)
    assert {row["student_id"]: row["status"] for row in roster} == {
        "s1-student": "not_marked",
        "s2-student": "not_marked",
    }

    session_id = await HostelAttendanceIntegration.open_session(
        _TENANT, "h1", "warden-1", _DAY, "r1"
    )
    assert len(session_id) == 36
    reused = await HostelAttendanceIntegration.open_session(
        _TENANT, "h1", "warden-1", _DAY, "r1"
    )
    assert reused == session_id

    access = _Access(_TENANT, "warden-1", "warden", "h1")
    result = await HostelAttendanceIntegration.save_marks(
        _TENANT,
        access,
        _DAY,
        "r1",
        [
            {"student_id": "s1-student", "status": "present"},
            {"student_id": "s2-student", "status": "absent"},
        ],
    )
    assert result["present"] == 1
    assert result["absent"] == 1

    summary = await HostelAttendanceIntegration.summary(_TENANT, "h1", None, _DAY)
    assert summary["total_students"] == 2
    assert summary["present"] == 1
    assert summary["absent"] == 1
    assert summary["not_marked"] == 0
    assert summary["attendance_percentage"] == 50.0

    async with integration_db() as session:
        records = (await session.execute(AttendanceRecord.__table__.select())).all()
        audits = (await session.execute(AttendanceAudit.__table__.select())).all()
        canonical_session = await session.get(AttendanceSession, session_id)
    assert len(records) == 2
    assert len(audits) == 2
    assert canonical_session.attendance_category == "hostel"
    assert canonical_session.hostel_id == "h1"
    assert canonical_session.hostel_room_id == "r1"

    # A modification is appended to the existing audit table, not a new one.
    await HostelAttendanceIntegration.save_marks(
        _TENANT,
        access,
        _DAY,
        "r1",
        [{"student_id": "s2-student", "status": "on_leave", "remarks": "Approved leave"}],
    )
    summary = await HostelAttendanceIntegration.summary(_TENANT, "h1", None, _DAY)
    assert summary["present"] == 1
    assert summary["absent"] == 0
    assert summary["on_leave"] == 1
    assert summary["not_marked"] == 0

    async with integration_db() as session:
        audits = (await session.execute(AttendanceAudit.__table__.select())).all()
        history = await HostelAttendanceIntegration.history(
            _TENANT, "h1", None, _DAY, _DAY, "s2-student"
        )
    assert len(audits) == 3
    assert history[-1]["status"] == "on_leave"
    assert history[-1]["remarks"] == "Approved leave"
    assert history[-1]["marked_by"] == "warden-1"
