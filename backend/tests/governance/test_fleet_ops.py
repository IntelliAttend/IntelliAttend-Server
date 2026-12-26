"""Platform fleet operations: room assignment, status, fleet room labels."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.models.board_profile import BoardProfile
from app.models.department import Room
from app.models.institution import Institution
from app.models.user import User
from app.modules.platform import service


async def _tenant(session, slug: str) -> Institution:
    row = Institution(
        id=slug, name="Tenant", slug=slug, status="active",
        timezone="Asia/Kolkata", isolation_mode="pool", legal_name="", display_name="",
        country="IN", fiscal_year_start_month=4, progression_rule="annual_grade",
        entitlement_version=1,
    )
    session.add(row)
    await session.flush()
    return row


async def _board(session, tenant: str, user_id: str, serial: str) -> BoardProfile:
    session.add(User(
        id=user_id, institution_id=tenant, name="Board", email=f"{user_id}@x.edu",
        role="board", auth_status="active", is_active=True, firebase_uid=user_id,
    ))
    await session.flush()
    board = BoardProfile(
        institution_id=tenant, user_id=user_id, device_name="SmartBoard-1",
        motherboard_serial=serial, status="active",
    )
    session.add(board)
    await session.flush()
    return board


async def _room(session, tenant: str, room_id: str, number: str) -> Room:
    room = Room(
        id=room_id, institution_id=tenant, room_number=number,
        building="Main Block", status="active",
    )
    session.add(room)
    await session.flush()
    return room


@pytest.mark.asyncio
async def test_assign_room_and_fleet_label(db_session):
    await _tenant(db_session, "fleet-a")
    board = await _board(db_session, "fleet-a", "board-user-1", "SER-001")
    room = await _room(db_session, "fleet-a", "room-a1", "101")

    out = await service.assign_board_room(
        db_session, profile_id=board.id, room_id=room.id,
        actor_id="operator", actor_email=None,
    )
    assert out["room_id"] == "room-a1"
    await db_session.flush()

    fleet = await service.fleet(db_session)
    row = next(r for r in fleet if r["id"] == board.id)
    assert row["room_id"] == "room-a1"
    assert row["room_label"] == "Main Block · Room 101"
    assert row["serial"] == "SER-001"

    # Unassign with null.
    await service.assign_board_room(
        db_session, profile_id=board.id, room_id=None,
        actor_id="operator", actor_email=None,
    )
    await db_session.refresh(board)
    assert board.room_id is None


@pytest.mark.asyncio
async def test_assign_room_rejects_cross_tenant_room(db_session):
    await _tenant(db_session, "fleet-a")
    await _tenant(db_session, "fleet-b")
    board = await _board(db_session, "fleet-a", "board-user-2", "SER-002")
    foreign = await _room(db_session, "fleet-b", "room-b1", "201")

    with pytest.raises(HTTPException) as exc:
        await service.assign_board_room(
            db_session, profile_id=board.id, room_id=foreign.id,
            actor_id="operator", actor_email=None,
        )
    assert exc.value.status_code == 400
    assert exc.value.detail["error_code"] == "ROOM_TENANT_MISMATCH"


@pytest.mark.asyncio
async def test_set_board_status_roundtrip(db_session):
    await _tenant(db_session, "fleet-a")
    board = await _board(db_session, "fleet-a", "board-user-3", "SER-003")

    out = await service.set_board_status(
        db_session, profile_id=board.id, status="deactivated",
        actor_id="operator", actor_email=None,
    )
    assert out["status"] == "deactivated"
    out = await service.set_board_status(
        db_session, profile_id=board.id, status="active",
        actor_id="operator", actor_email=None,
    )
    assert out["status"] == "active"

    with pytest.raises(HTTPException):
        await service.set_board_status(
            db_session, profile_id=board.id, status="bogus",
            actor_id="operator", actor_email=None,
        )


@pytest.mark.asyncio
async def test_list_tenant_rooms_scoped(db_session):
    await _tenant(db_session, "fleet-a")
    await _tenant(db_session, "fleet-b")
    await _room(db_session, "fleet-a", "room-a1", "101")
    await _room(db_session, "fleet-b", "room-b1", "201")

    rooms = await service.list_tenant_rooms(db_session, institution_id="fleet-a")
    assert [r["id"] for r in rooms] == ["room-a1"]
    assert rooms[0]["label"] == "Main Block · Room 101"
