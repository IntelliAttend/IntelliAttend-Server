"""Daily attendance, approved-leave eligibility and guest bed invariants."""

from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models import (
    Base,
    Hostel,
    HostelAllocation,
    HostelAttendance,
    HostelBedAllocationHistory,
    HostelBedTemporaryAvailability,
    HostelBlock,
    HostelFloor,
    HostelGuestAllocation,
    HostelGuestRecord,
    HostelLeaveRecord,
    HostelRoom,
    HostelSeat,
    Institution,
    RoomCategory,
    User,
)
from app.modules.hostel.operations_service import HostelOperationsService

_TENANT = "mrcet"
_START = datetime(2026, 11, 26, 9, 0, tzinfo=UTC)
_END = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)


@pytest.fixture
async def operations_db(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [
        Institution.__table__, User.__table__, Hostel.__table__, HostelBlock.__table__,
        HostelFloor.__table__, RoomCategory.__table__, HostelRoom.__table__, HostelSeat.__table__,
        HostelAllocation.__table__, HostelAttendance.__table__, HostelLeaveRecord.__table__,
        HostelGuestRecord.__table__, HostelBedTemporaryAvailability.__table__,
        HostelGuestAllocation.__table__, HostelBedAllocationHistory.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("app.modules.hostel.operations_service.get_session_factory", lambda: factory)

    async with factory() as session:
        session.add_all(
            [
                Institution(id=_TENANT, name="MRCET", slug="mrcet"),
                User(id="student-on-leave", institution_id=_TENANT, email="lol@test", role="student", name="On Leave"),
                User(id="student-present", institution_id=_TENANT, email="present@test", role="student", name="Present"),
                Hostel(id="h1", institution_id=_TENANT, name="Hostel 1", code="H1"),
                HostelBlock(id="b1", institution_id=_TENANT, hostel_id="h1", name="Block A", code="A"),
                HostelFloor(id="f1", institution_id=_TENANT, hostel_id="h1", block_id="b1", floor_number=1),
                RoomCategory(id="c1", institution_id=_TENANT, hostel_id="h1", name="Double", code="DBL"),
                HostelRoom(id="r1", institution_id=_TENANT, hostel_id="h1", block_id="b1", floor_id="f1", category_id="c1", room_number="101", capacity=2),
                HostelSeat(id="s1", institution_id=_TENANT, hostel_id="h1", room_id="r1", seat_code="S1", seat_number=1),
                HostelSeat(id="s2", institution_id=_TENANT, hostel_id="h1", room_id="r1", seat_code="S2", seat_number=2),
                HostelSeat(id="s3", institution_id=_TENANT, hostel_id="h1", room_id="r1", seat_code="S3", seat_number=3),
                HostelAllocation(id="a1", institution_id=_TENANT, hostel_id="h1", seat_id="s1", student_id="student-on-leave"),
                HostelAllocation(id="a2", institution_id=_TENANT, hostel_id="h1", seat_id="s2", student_id="student-present"),
                HostelLeaveRecord(
                    id="leave1", institution_id=_TENANT, hostel_id="h1", student_id="student-on-leave",
                    leave_type="HOME", valid_from=_START, valid_until=_END, status="APPROVED",
                ),
                HostelGuestRecord(
                    id="g1", institution_id=_TENANT, hostel_id="h1", full_name="Guest One",
                    contact_number="9999999999", purpose="VISIT", arrival_at=_START,
                    expected_departure_at=_END,
                ),
            ]
        )
        await session.commit()

    yield factory
    await engine.dispose()


async def test_absence_alone_does_not_free_bed(operations_db) -> None:
    seats = await HostelOperationsService.eligible_beds(_TENANT, "h1", "h1", _START, _END)
    by_seat = {row["seat_id"]: row for row in seats}

    assert by_seat["s1"]["source"] == "APPROVED_LEAVE"
    assert "s2" not in by_seat  # present student, no leave
    assert by_seat["s3"]["source"] == "VACANT"


async def test_occupied_seat_requires_approved_leave(operations_db) -> None:
    with pytest.raises(ValueError, match="APPROVED_LEAVE_REQUIRED"):
        await HostelOperationsService.request_temporary_bed(
            _TENANT, "h1", "warden-1",
            {
                "seat_id": "s2", "student_id": "student-present",
                "valid_from": _START, "valid_until": _END, "reason": "guest",
            },
        )

    pending = await HostelOperationsService.request_temporary_bed(
        _TENANT, "h1", "warden-1",
        {
            "seat_id": "s1", "student_id": "student-on-leave",
            "leave_record_id": "leave1", "valid_from": _START, "valid_until": _END,
            "reason": "guest",
        },
    )
    assert pending["status"] == "PENDING"

    with pytest.raises(ValueError, match="TEMPORARY_BED_NOT_FOUND"):
        await HostelOperationsService.decide_temporary_bed(
            _TENANT, "h1", "not-used", "admin-1", {"decision": "APPROVED"}
        )


async def test_guest_allocation_lifecycle_and_overlap(operations_db) -> None:
    availability = await HostelOperationsService.request_temporary_bed(
        _TENANT, "h1", "warden-1",
        {
            "seat_id": "s1", "student_id": "student-on-leave", "leave_record_id": "leave1",
            "valid_from": _START, "valid_until": _END, "reason": "guest",
        },
    )
    await HostelOperationsService.decide_temporary_bed(
        _TENANT, "h1", availability["id"], "hostel-admin", {"decision": "APPROVED"}
    )

    allocation = await HostelOperationsService.create_allocation(
        _TENANT, "h1", "warden-1",
        {
            "guest_id": "g1", "seat_id": "s1", "availability_id": availability["id"],
            "valid_from": _START, "valid_until": _END,
        },
    )
    assert allocation["status"] == "PENDING"

    with pytest.raises(ValueError, match="GUEST_ALLOCATION_NOT_APPROVED"):
        await HostelOperationsService.check_in(_TENANT, "h1", allocation["id"], "warden-1", {})

    await HostelOperationsService.decide_allocation(
        _TENANT, "h1", allocation["id"], "hostel-admin", {"decision": "APPROVED"}
    )
    with pytest.raises(ValueError, match="BED_ALREADY_BOOKED"):
        await HostelOperationsService.create_allocation(
            _TENANT, "h1", "warden-1",
            {
                "guest_id": "g1", "seat_id": "s1", "availability_id": availability["id"],
                "valid_from": _START, "valid_until": _END,
            },
        )

    checked_in = await HostelOperationsService.check_in(_TENANT, "h1", allocation["id"], "warden-1", {})
    assert checked_in["status"] == "CHECKED_IN"

    checked_out = await HostelOperationsService.check_out(_TENANT, "h1", allocation["id"], "warden-1", {})
    assert checked_out["status"] == "CHECKED_OUT"

    async with operations_db() as session:
        temp = await session.get(HostelBedTemporaryAvailability, availability["id"])
        permanent = await session.get(HostelAllocation, "a1")
    assert temp.status == "RELEASED"
    assert permanent.status == "ACTIVE"  # permanent assignment untouched


async def test_attendance_dashboard_counts(operations_db) -> None:
    await HostelOperationsService.upsert_attendance(
        _TENANT, "h1", "warden-1", _START.date(),
        [
            {"student_id": "student-on-leave", "status": "ON_LEAVE"},
            {"student_id": "student-present", "status": "PRESENT"},
        ],
    )
    dashboard = await HostelOperationsService.attendance_dashboard(_TENANT, "h1", "h1", _START.date())
    assert dashboard["total_students"] == 2
    assert dashboard["present"] == 1
    assert dashboard["on_leave"] == 1
    assert dashboard["not_marked"] == 0
