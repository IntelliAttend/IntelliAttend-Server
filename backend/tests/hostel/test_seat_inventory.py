"""Hostel seat-inventory invariants.

Proof points for Phase 1:
  - one active allocation per seat and per student
  - occupied rooms cannot be deleted; history is append-only
  - warden scope and tenant id confine every read/write
  - per-operation capability gate fails closed
"""

from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.authorization import AuthContext
from app.core.tenancy.capabilities import Capability
from app.models import (
    Base,
    Hostel,
    HostelAllocation,
    HostelAllocationHistory,
    HostelBedAllocationHistory,
    HostelBlock,
    HostelFloor,
    HostelRoom,
    HostelSeat,
    HostelSeatBlock,
    Institution,
    InstitutionRole,
    InstitutionRolePermission,
    RoomCategory,
    User,
    UserCapabilityOverride,
    UserRole,
)
from app.modules.hostel.service import HostelService

_TENANT_A = "mrcet"
_TENANT_B = "other"


@pytest.fixture
async def hostel_db(monkeypatch):
    """Isolated in-memory DB with two tenants and one hostel each."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [
        Institution.__table__,
        User.__table__,
        InstitutionRole.__table__,
        InstitutionRolePermission.__table__,
        UserCapabilityOverride.__table__,
        UserRole.__table__,
        Hostel.__table__,
        HostelBlock.__table__,
        HostelFloor.__table__,
        RoomCategory.__table__,
        HostelRoom.__table__,
        HostelSeat.__table__,
        HostelAllocation.__table__,
        HostelAllocationHistory.__table__,
        HostelBedAllocationHistory.__table__,
        HostelSeatBlock.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("app.modules.hostel.service.get_session_factory", lambda: factory)

    async with factory() as session:
        session.add_all(
            [
                Institution(id=_TENANT_A, name="MRCET", slug="mrcet"),
                Institution(id=_TENANT_B, name="Other", slug="other"),
                User(id="warden@a", institution_id=_TENANT_A, email="warden@a", role="faculty", name="Warden"),
                User(id="student-a@a", institution_id=_TENANT_A, email="student-a@a", role="student", name="Student A"),
                User(id="student-b@a", institution_id=_TENANT_A, email="student-b@a", role="student", name="Student B"),
                User(id="admin@a", institution_id=_TENANT_A, email="admin@a", role="admin", name="Admin"),
                User(id="student-other@b", institution_id=_TENANT_B, email="student-other@b", role="student", name="Student Other"),
                Hostel(id="h1", institution_id=_TENANT_A, name="Hostel 1", code="H1"),
                Hostel(id="h2", institution_id=_TENANT_A, name="Hostel 2", code="H2"),
                Hostel(id="h-other", institution_id=_TENANT_B, name="Other Hostel", code="OH"),
                HostelBlock(id="b1", institution_id=_TENANT_A, hostel_id="h1", name="Block A", code="A"),
                HostelBlock(id="b2", institution_id=_TENANT_A, hostel_id="h2", name="Block B", code="B"),
                HostelBlock(id="b-other", institution_id=_TENANT_B, hostel_id="h-other", name="Block O", code="O"),
                HostelFloor(id="f1", institution_id=_TENANT_A, hostel_id="h1", block_id="b1", floor_number=1),
                HostelFloor(id="f2", institution_id=_TENANT_A, hostel_id="h2", block_id="b2", floor_number=1),
                HostelFloor(id="f-other", institution_id=_TENANT_B, hostel_id="h-other", block_id="b-other", floor_number=1),
                RoomCategory(id="c1", institution_id=_TENANT_A, hostel_id="h1", name="Double", code="DBL", capacity_per_room=2),
                RoomCategory(id="c2", institution_id=_TENANT_A, hostel_id="h2", name="Single", code="SGL", capacity_per_room=1),
                RoomCategory(id="c-other", institution_id=_TENANT_B, hostel_id="h-other", name="Other", code="OTH", capacity_per_room=2),
                HostelRoom(id="r1", institution_id=_TENANT_A, hostel_id="h1", block_id="b1", floor_id="f1", category_id="c1", room_number="101", capacity=2),
                HostelRoom(id="r2", institution_id=_TENANT_A, hostel_id="h1", block_id="b1", floor_id="f1", category_id="c1", room_number="102", capacity=2),
                HostelRoom(id="r-other", institution_id=_TENANT_B, hostel_id="h-other", block_id="b-other", floor_id="f-other", category_id="c-other", room_number="201", capacity=2),
                HostelSeat(id="s1", institution_id=_TENANT_A, hostel_id="h1", room_id="r1", seat_code="S1", seat_number=1),
                HostelSeat(id="s2", institution_id=_TENANT_A, hostel_id="h1", room_id="r1", seat_code="S2", seat_number=2),
                HostelSeat(id="s3", institution_id=_TENANT_A, hostel_id="h1", room_id="r2", seat_code="S3", seat_number=1),
                HostelSeat(id="s-other", institution_id=_TENANT_B, hostel_id="h-other", room_id="r-other", seat_code="SO", seat_number=1),
            ]
        )
        await session.commit()

    yield factory

    await engine.dispose()


async def test_student_lookup_is_tenant_scoped_and_searchable(hostel_db) -> None:
    students = await HostelService.list_students(_TENANT_A)
    assert {row["id"] for row in students} == {"student-a@a", "student-b@a"}

    matched = await HostelService.list_students(_TENANT_A, "student-b")
    assert [row["id"] for row in matched] == ["student-b@a"]


async def test_allocation_prevents_double_booking_and_writes_history(hostel_db) -> None:
    allocation = await HostelService.allocate(
        _TENANT_A, "h1", "warden@a", "s1", "student-a@a", "first allotment"
    )
    assert allocation["status"] == "ACTIVE"
    assert allocation["hostel_id"] == "h1"

    seats = {row["id"]: row for row in await HostelService.list_seats(_TENANT_A, "h1")}
    assert seats["s1"]["status"] == "OCCUPIED"

    with pytest.raises(ValueError, match="SEAT_NOT_AVAILABLE"):
        await HostelService.allocate(_TENANT_A, "h1", "warden@a", "s1", "student-b@a")
    with pytest.raises(ValueError, match="STUDENT_ALREADY_ALLOCATED"):
        await HostelService.allocate(_TENANT_A, "h1", "warden@a", "s2", "student-a@a")

    history = await HostelService.history(_TENANT_A, "h1", seat_id="s1")
    assert [row["action"] for row in history] == ["ALLOCATED"]
    assert history[0]["actor_id"] == "warden@a"


async def test_release_frees_seat_and_appends_history(hostel_db) -> None:
    allocation = await HostelService.allocate(
        _TENANT_A, "h1", "warden@a", "s1", "student-a@a"
    )
    released = await HostelService.release(
        _TENANT_A, "h1", allocation["id"], "warden@a", "left hostel"
    )
    assert released["status"] == "RELEASED"
    assert released["allocated_to"] is not None

    seats = {row["id"]: row for row in await HostelService.list_seats(_TENANT_A, "h1")}
    assert seats["s1"]["status"] == "AVAILABLE"

    actions = [row["action"] for row in await HostelService.history(_TENANT_A, "h1", seat_id="s1")]
    assert actions == ["RELEASED", "ALLOCATED"]


async def test_occupied_room_cannot_be_deleted(hostel_db) -> None:
    allocation = await HostelService.allocate(
        _TENANT_A, "h1", "warden@a", "s1", "student-a@a"
    )
    with pytest.raises(ValueError, match="ROOM_OCCUPIED"):
        await HostelService.delete_room(_TENANT_A, "h1", "r1")
    with pytest.raises(ValueError, match="SEAT_ALLOCATED"):
        await HostelService.delete_seat(_TENANT_A, "h1", "s1")

    await HostelService.release(_TENANT_A, "h1", allocation["id"], "warden@a")
    with pytest.raises(ValueError, match="SEAT_HAS_HISTORY"):
        await HostelService.delete_seat(_TENANT_A, "h1", "s1")
    with pytest.raises(ValueError, match="ROOM_HAS_SEATS"):
        await HostelService.delete_room(_TENANT_A, "h1", "r1")


async def test_warden_scope_and_tenant_isolation(hostel_db) -> None:
    scoped_blocks = await HostelService.list_blocks(_TENANT_A, "h1")
    assert [row["id"] for row in scoped_blocks] == ["b1"]

    all_blocks = await HostelService.list_blocks(_TENANT_A, None)
    assert {row["id"] for row in all_blocks} == {"b1", "b2"}

    with pytest.raises(ValueError, match="HOSTEL_SCOPE_DENIED"):
        await HostelService.create_block(
            _TENANT_A, "h1", {"hostel_id": "h2", "name": "Block C", "code": "C"}
        )

    other_seats = await HostelService.list_seats(_TENANT_B, None, "h-other")
    assert [row["id"] for row in other_seats] == ["s-other"]

    with pytest.raises(ValueError, match="SEAT_NOT_FOUND"):
        await HostelService.allocate(
            _TENANT_A, "h1", "warden@a", "s-other", "student-a@a"
        )


async def test_availability_and_dashboard_respect_scope(hostel_db) -> None:
    available = await HostelService.availability(_TENANT_A, "h1", status="AVAILABLE")
    assert {row["seat_id"] for row in available} == {"s1", "s2", "s3"}
    assert all(row["hostel_id"] == "h1" for row in available)

    dashboard = await HostelService.dashboard(_TENANT_A, "h1")
    assert dashboard == {
        "blocks": 1,
        "rooms": 2,
        "total": 3,
        "available": 3,
        "occupied": 0,
        "reserved": 0,
        "blocked": 0,
        "occupancy_pct": 0.0,
    }

    await HostelService.allocate(_TENANT_A, "h1", "warden@a", "s1", "student-a@a")
    dashboard = await HostelService.dashboard(_TENANT_A, "h1")
    assert dashboard["occupied"] == 1
    assert dashboard["occupancy_pct"] == 33.3


async def test_capability_dependency_fails_closed(monkeypatch) -> None:
    from app.modules.access.dependencies import require_capability

    async def fake_access(*args, **kwargs):
        return {
            "persona": "warden",
            "hostel_id": "h1",
            "stock_location_id": None,
            "capabilities": ["hostel.view", "hostel.report.view"],
        }

    monkeypatch.setattr(
        "app.modules.access.dependencies.AccessService.my_access", fake_access
    )
    ctx = AuthContext(
        uid="u", user_id="warden@a", email="warden@a", name="Warden",
        role="faculty", institution_id=_TENANT_A,
    )
    dependency = require_capability(Capability.HOSTEL_ALLOCATE)

    with pytest.raises(HTTPException) as exc:
        await dependency(ctx)
    assert exc.value.status_code == 403
    assert exc.value.detail["error_code"] == "CAPABILITY_REQUIRED"

    async def allowed_access(*args, **kwargs):
        return {
            "persona": "warden",
            "hostel_id": "h1",
            "stock_location_id": None,
            "capabilities": ["hostel.view", "hostel.allocate"],
        }

    monkeypatch.setattr(
        "app.modules.access.dependencies.AccessService.my_access", allowed_access
    )
    access = await dependency(ctx)
    assert access.hostel_id == "h1"
    assert Capability.HOSTEL_ALLOCATE in access.capabilities


async def test_dashboard_occupancy_is_tenant_local(hostel_db) -> None:
    # The fixture's other tenant has one seat; it must never leak into mrcet's totals.
    dashboard = await HostelService.dashboard(_TENANT_A, None)
    assert dashboard["total"] == 3
