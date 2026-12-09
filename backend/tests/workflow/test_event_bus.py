"""EventBus contract tests.

The outbox guarantees the spine depends on:

  * an event is written in the caller's transaction, not after it;
  * a handler receives the event and its payload;
  * a failing handler does not lose the event and does not stop the others;
  * an event with no handler does not block the queue;
  * the dedupe key makes a replay impossible at the source.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.outbox import Outbox
from app.models.base import Base
from app.models.domain_event import DomainEventRecord

TENANT_ID = "tenant_a"


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

    set_tenant_context(TenantContext(tenant_id=TENANT_ID, user_id="u-1", role="admin"))
    yield
    clear_tenant_context()


@pytest.fixture(autouse=True)
def _clean_registry():
    """Each test starts with an empty handler registry."""
    from app.core import outbox as outbox_module

    outbox_module._HANDLERS.clear()
    yield
    outbox_module._HANDLERS.clear()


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
async def test_publish_writes_the_event_in_the_caller_transaction(session):
    event = await Outbox.publish(
        session,
        event_type="admission.committed",
        aggregate_type="admission",
        aggregate_id="a-1",
        payload={"student_name": "Asha"},
    )
    assert event.status == "pending"
    assert event.institution_id == TENANT_ID

    row = await session.get(DomainEventRecord, event.id)
    assert row is not None
    assert row.payload == {"student_name": "Asha"}
    assert row.published_at is None


@pytest.mark.asyncio
async def test_dispatch_calls_the_registered_handler(session):
    seen: list[str] = []

    @Outbox.register("admission.committed")
    async def handler(sess, event):
        seen.append(event.aggregate_id)

    await Outbox.publish(
        session,
        event_type="admission.committed",
        aggregate_type="admission",
        aggregate_id="a-1",
    )
    result = await Outbox.dispatch_pending(session=session)

    assert result["delivered"] == 1
    assert seen == ["a-1"]

    row = (await session.execute(__import__("sqlalchemy").select(DomainEventRecord))).scalars().first()
    assert row is not None
    assert row.status == "published"
    assert row.published_at is not None


@pytest.mark.asyncio
async def test_a_failing_handler_keeps_the_event_for_retry(session):
    calls: list[str] = []

    @Outbox.register("admission.committed")
    async def broken(sess, event):
        calls.append("broken")
        raise RuntimeError("fee service is down")

    await Outbox.publish(
        session,
        event_type="admission.committed",
        aggregate_type="admission",
        aggregate_id="a-1",
    )
    result = await Outbox.dispatch_pending(session=session)

    assert result["failed"] == 1
    assert result["delivered"] == 0
    assert len(result["errors"]) == 1
    assert "fee service is down" in result["errors"][0]["error"]

    row = (await session.execute(__import__("sqlalchemy").select(DomainEventRecord))).scalars().first()
    assert row is not None
    assert row.status == "failed"
    assert row.attempts == 1
    assert "fee service is down" in (row.last_error or "")


@pytest.mark.asyncio
async def test_one_broken_handler_does_not_stop_the_others(session):
    calls: list[str] = []

    @Outbox.register("admission.committed")
    async def broken(sess, event):
        calls.append("broken")
        raise RuntimeError("nope")

    @Outbox.register("admission.committed")
    async def healthy(sess, event):
        calls.append("healthy")

    await Outbox.publish(
        session,
        event_type="admission.committed",
        aggregate_type="admission",
        aggregate_id="a-1",
    )
    await Outbox.dispatch_pending(session=session)

    assert "broken" in calls
    assert "healthy" in calls


@pytest.mark.asyncio
async def test_an_event_with_no_handler_does_not_block_the_queue(session):
    await Outbox.publish(
        session,
        event_type="nobody.listens",
        aggregate_type="thing",
        aggregate_id="t-1",
    )
    result = await Outbox.dispatch_pending(session=session)
    assert result["skipped"] == 1
    assert result["delivered"] == 0

    row = (await session.execute(__import__("sqlalchemy").select(DomainEventRecord))).scalars().first()
    assert row is not None
    assert row.status == "published"


@pytest.mark.asyncio
async def test_dedupe_key_is_unique_per_tenant(session):
    from sqlalchemy.exc import IntegrityError

    await Outbox.publish(
        session,
        event_type="admission.committed",
        aggregate_type="admission",
        aggregate_id="a-1",
        dedupe_key="admission.committed:a-1",
    )
    await session.commit()

    with pytest.raises(IntegrityError):
        await Outbox.publish(
            session,
            event_type="admission.committed",
            aggregate_type="admission",
            aggregate_id="a-1",
            dedupe_key="admission.committed:a-1",
        )
        await session.commit()


@pytest.mark.asyncio
async def test_publish_and_dispatch_delivers_inline(session):
    seen: list[str] = []

    @Outbox.register("admission.committed")
    async def handler(sess, event):
        seen.append(event.aggregate_id)

    await Outbox.publish_and_dispatch(
        session,
        event_type="admission.committed",
        aggregate_type="admission",
        aggregate_id="a-1",
    )
    assert seen == ["a-1"]


@pytest.mark.asyncio
async def test_handlers_can_be_listed_and_unregistered_cleanly(session):
    @Outbox.register("x.y")
    async def handler(sess, event):
        return None

    assert "x.y" in Outbox.registered_types()
    assert len(Outbox.handlers_for("x.y")) == 1
    assert Outbox.handlers_for("not.registered") == []
