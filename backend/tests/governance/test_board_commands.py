"""Persisted board commands: issue -> deliver/fetch -> acknowledge."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.board_command import BoardCommand
from app.models.board_profile import BoardProfile
from app.models.institution import Institution
from app.models.platform_audit import PlatformAuditEvent
from app.models.user import User
from app.modules.platform import service


async def _setup(session, *, status: str = "active"):
    session.add(Institution(
        id="cmd-tenant", name="Tenant", slug="cmd-tenant", status="active",
        timezone="Asia/Kolkata", isolation_mode="pool", legal_name="", display_name="",
        country="IN", fiscal_year_start_month=4, progression_rule="annual_grade",
        entitlement_version=1,
    ))
    session.add(User(
        id="board-user-1", institution_id="cmd-tenant", name="Board",
        email="board@x.edu", role="board", auth_status="active",
        is_active=True, firebase_uid="board-user-1",
    ))
    await session.flush()
    board = BoardProfile(
        institution_id="cmd-tenant", user_id="board-user-1",
        device_name="SmartBoard-1", status=status,
    )
    session.add(board)
    await session.flush()
    return board


@pytest.mark.asyncio
async def test_issue_pending_then_fetch_marks_delivered(db_session):
    board = await _setup(db_session)

    out = await service.issue_board_command(
        db_session, profile_id=board.id, command="restart", delay_seconds=30,
        reason="maintenance", actor_id="op-1", actor_email="op@x.edu",
    )
    # No WS subscribers in tests and no Redis presence: queued, not delivered.
    assert out["status"] == "pending"
    assert out["ws_delivered"] is False
    assert out["command"] == "restart" and out["delay_seconds"] == 30

    audit = (await db_session.execute(
        select(PlatformAuditEvent).where(PlatformAuditEvent.action == "BOARD_COMMAND_ISSUED")
    )).scalars().all()
    assert len(audit) == 1

    payloads = await service.fetch_pending_board_commands(
        db_session, board_id="board-user-1", institution_id="cmd-tenant",
    )
    assert len(payloads) == 1
    assert payloads[0]["type"] == "system_command"
    assert payloads[0]["command"] == "restart"
    assert payloads[0]["command_id"] == out["id"]

    row = await db_session.get(BoardCommand, out["id"])
    assert row.status == "delivered" and row.delivered_at is not None

    ack = await service.ack_board_command(
        db_session, board_id="board-user-1", institution_id="cmd-tenant",
        command_id=out["id"], status="acknowledged",
    )
    assert ack["status"] == "acknowledged" and ack["ack_at"] is not None

    # Second fetch: nothing pending anymore.
    assert await service.fetch_pending_board_commands(
        db_session, board_id="board-user-1", institution_id="cmd-tenant",
    ) == []


@pytest.mark.asyncio
async def test_issue_delivered_when_board_subscribed(db_session, monkeypatch):
    board = await _setup(db_session)

    from app.services.system.websocket_manager import manager

    async def fake_broadcast(board_id, message):
        return {"subscriber_count": 1, "method": "local"}

    monkeypatch.setattr(manager, "broadcast_to_board", fake_broadcast)
    out = await service.issue_board_command(
        db_session, profile_id=board.id, command="shutdown",
        actor_id="op-1", actor_email=None,
    )
    assert out["status"] == "delivered"
    assert out["ws_delivered"] is True
    assert out["delivered_at"] is not None


@pytest.mark.asyncio
async def test_issue_guards(db_session):
    board = await _setup(db_session, status="deactivated")

    with pytest.raises(HTTPException) as exc:
        await service.issue_board_command(
            db_session, profile_id=board.id, command="restart",
            actor_id="op-1", actor_email=None,
        )
    assert exc.value.status_code == 409

    with pytest.raises(HTTPException) as exc:
        await service.issue_board_command(
            db_session, profile_id=board.id, command="explode",
            actor_id="op-1", actor_email=None,
        )
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_ack_ownership(db_session):
    board = await _setup(db_session)
    out = await service.issue_board_command(
        db_session, profile_id=board.id, command="cancel_shutdown",
        actor_id="op-1", actor_email=None,
    )
    with pytest.raises(HTTPException) as exc:
        await service.ack_board_command(
            db_session, board_id="someone-else", institution_id="cmd-tenant",
            command_id=out["id"], status="acknowledged",
        )
    assert exc.value.status_code == 404

    history = await service.list_board_commands(db_session, profile_id=board.id)
    assert [h["id"] for h in history] == [out["id"]]
