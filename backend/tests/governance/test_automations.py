"""Automations hub: unified listing, pause/cancel, dry-run test."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest
from fastapi import HTTPException

from app.models.calendar_action import CalendarAction
from app.models.institution import Institution
from app.models.media_push import MediaPushSession
from app.modules.platform import service


async def _tenant(session, slug: str = "auto-tenant") -> Institution:
    row = Institution(
        id=slug, name="Tenant", slug=slug, status="active",
        timezone="Asia/Kolkata", isolation_mode="pool", legal_name="", display_name="",
        country="IN", fiscal_year_start_month=4, progression_rule="annual_grade",
        entitlement_version=1,
    )
    session.add(row)
    await session.flush()
    return row


@pytest.mark.asyncio
async def test_automations_hub_lifecycle(db_session):
    await _tenant(db_session)
    yesterday = date.today() - timedelta(days=1)
    action = CalendarAction(
        institution_id="auto-tenant", name="Publish results reminder",
        action_type="result.release", module_code="examinations",
        trigger_type="time", trigger_date=yesterday, trigger_time=time(9, 0),
        scope_type="institution", enabled=True, status="published",
    )
    db_session.add(action)
    push = MediaPushSession(
        id="push-1", institution_id="auto-tenant", title="Morning notice",
        media_url="https://cdn.example.com/x.png", media_type="image",
        target_config={"building": "Main"}, schedule_config={
            "recurrence": "weekdays", "start_time": "08:00", "end_time": "17:00",
        },
        status="scheduled", created_by="op-1",
        next_fire_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    db_session.add(push)
    await db_session.flush()

    items = await service.tenant_automations(db_session, institution_id="auto-tenant")
    by_kind = {i["kind"]: i for i in items}
    assert by_kind["calendar_action"]["when_text"].startswith("Once on")
    assert "result" in by_kind["calendar_action"]["do_text"]
    assert by_kind["media_push"]["audience_text"] == "Building Main"
    assert by_kind["media_push"]["when_text"] == "weekdays 08:00-17:00"

    # Dry runs: past-due rules would fire; nothing is mutated.
    cal = await service.test_automation(
        db_session, institution_id="auto-tenant", kind="calendar_action", item_id=str(action.id),
    )
    assert cal["would_fire"] is True
    med = await service.test_automation(
        db_session, institution_id="auto-tenant", kind="media_push", item_id="push-1",
    )
    assert med["would_fire"] is True
    await db_session.refresh(push)
    assert push.status == "scheduled"

    # Pause the calendar rule; dry-run now reports it would not run.
    out = await service.set_calendar_action_enabled(
        db_session, institution_id="auto-tenant", action_id=action.id, enabled=False,
        actor_id="op-1", actor_email=None,
    )
    assert out["enabled"] is False
    cal = await service.test_automation(
        db_session, institution_id="auto-tenant", kind="calendar_action", item_id=str(action.id),
    )
    assert cal["would_fire"] is False and "disabled" in cal["reason"]

    # Cancel the media push; a second cancel is a conflict.
    out = await service.cancel_media_push(
        db_session, institution_id="auto-tenant", session_id="push-1",
        actor_id="op-1", actor_email=None,
    )
    assert out["status"] == "cancelled"
    with pytest.raises(HTTPException) as exc:
        await service.cancel_media_push(
            db_session, institution_id="auto-tenant", session_id="push-1",
            actor_id="op-1", actor_email=None,
        )
    assert exc.value.status_code == 409

    # Cancelled pushes drop out of the hub listing.
    items = await service.tenant_automations(db_session, institution_id="auto-tenant")
    assert all(i["kind"] != "media_push" for i in items)
