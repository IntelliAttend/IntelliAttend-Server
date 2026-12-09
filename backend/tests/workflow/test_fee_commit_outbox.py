"""P1-2 regression tests: rollover commits; outbox dispatch targets claimed events.

In-memory SQLite, no network, no real Firebase/R2.
"""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core import outbox as outbox_module
from app.core import outbox_dispatcher as dispatcher_module
from app.core.outbox import DomainEventRecord, Outbox
from app.modules.fees import router as fee_router
from app.modules.fees.schemas import FeeRolloverRequest


class _Ctx:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, exc_type, *args):
        return None


@pytest.mark.asyncio
async def test_rollover_route_commits_before_reporting_success(session, monkeypatch):
    class TrackingSession:
        def __init__(self, inner):
            self.inner = inner
            self.commits = 0

        async def commit(self):
            self.commits += 1
            await self.inner.commit()

    tracker = TrackingSession(session)
    monkeypatch.setattr(fee_router, "get_session_factory", lambda: lambda: _Ctx(tracker))
    expected = {"applied": 1, "skipped": 0, "failed": 0}

    async def fake_roll_over_year(*args, **kwargs):
        return expected

    monkeypatch.setattr(fee_router.FeeService, "roll_over_year", fake_roll_over_year)

    result = await fee_router.roll_over_fees(
        body=FeeRolloverRequest(
            from_year="2026-27", to_year="2027-28", structure_code="STD"
        ),
        ctx=SimpleNamespace(user_id="u-1"),
    )

    assert result == expected
    assert tracker.commits == 1


@pytest.mark.asyncio
async def test_publish_and_dispatch_delivers_only_its_own_event(session, monkeypatch):
    seen: list[str] = []

    async def failing_handler(_session, event):
        raise RuntimeError("old event fails")

    async def good_handler(_session, event):
        seen.append(event.id)

    monkeypatch.setattr(
        outbox_module,
        "_HANDLERS",
        {"old.type": [failing_handler], "new.type": [good_handler]},
    )

    old = await Outbox.publish(
        session, event_type="old.type", aggregate_type="thing", aggregate_id="old"
    )
    await Outbox._dispatch_in(session, limit=1, event_ids=[old.id])

    fresh = await Outbox.publish_and_dispatch(
        session, event_type="new.type", aggregate_type="thing", aggregate_id="new"
    )

    assert fresh.status == "published"
    assert seen == [fresh.id]
    old_row = (
        await session.execute(
            select(DomainEventRecord).where(DomainEventRecord.id == old.id)
        )
    ).scalar_one()
    assert old_row.status == "failed"


@pytest.mark.asyncio
async def test_dispatch_once_uses_claimed_event_ids(session, monkeypatch):
    captured: dict = {}

    class Claimed:
        id = "claimed-1"

    async def fake_claim(_session, *, limit=50, now=None):
        return [Claimed()]

    async def fake_dispatch(_session, limit, *, event_ids=None):
        captured["event_ids"] = event_ids
        return {"scanned": 0, "delivered": 0, "failed": 0, "skipped": 0}

    monkeypatch.setattr(dispatcher_module, "claim_pending", fake_claim)
    monkeypatch.setattr(Outbox, "_dispatch_in", fake_dispatch)
    monkeypatch.setattr(dispatcher_module, "get_session_factory", lambda: lambda: _Ctx(session))

    result = await dispatcher_module.dispatch_once(limit=5)

    assert captured["event_ids"] == ["claimed-1"]
    assert result["scanned"] == 0
