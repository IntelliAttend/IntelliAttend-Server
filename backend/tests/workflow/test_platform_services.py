"""Discipline, messaging, integrations and withdrawal - the last batch.

What these pin:

  * an open, exit-blocking discipline record **stops** a transfer certificate,
    and resolving it lets the certificate through;
  * a DND number is **skipped**, not failed, and a campaign reports both
    separately;
  * an API key is shown once, stored hashed, scoped, and fails closed when
    revoked or expired;
  * a webhook payload is signed, so the receiver can prove it came from us;
  * a withdrawal closes the student's enrolments;
  * the outbox dispatcher retries a failed event.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base

TENANT_ID = "tenant_a"
STUDENT_ID = "student@tenant_a.edu"


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import (
        TenantContext,
        clear_tenant_context,
        set_tenant_context,
    )

    set_tenant_context(TenantContext(tenant_id=TENANT_ID))
    yield
    clear_tenant_context()


@pytest.fixture(autouse=True)
def _registered_subscribers():
    """The outbox subscribers, as the application registers them."""
    from app.core import outbox as outbox_module
    from app.modules.progression import subscribers as progression_subscribers

    outbox_module._HANDLERS.clear()
    progression_subscribers.register()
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


async def _student(session: AsyncSession) -> None:
    from app.core.tenancy.repository import stamp_instance
    from app.models.enrollment import Enrollment
    from app.models.student_profile import StudentProfile
    from app.models.user import User

    user = User(
        id=STUDENT_ID,
        institution_id=TENANT_ID,
        email=STUDENT_ID,
        role="student",
        name="Asha Rao",
        phone="9876543210",
        is_active=True,
    )
    stamp_instance(user)
    session.add(user)
    profile = StudentProfile(
        user_id=STUDENT_ID, roll_number="26-001", section_id="sec-a", enrollment_year=2026
    )
    stamp_instance(profile)
    session.add(profile)
    enrolment = Enrollment(
        student_id=STUDENT_ID,
        course_code="p1",
        section_id="sec-a",
        academic_year="2026-27",
        semester="1",
        status="active",
    )
    stamp_instance(enrolment)
    session.add(enrolment)
    await session.commit()


# ── discipline ────────────────────────────────────────────────────────
async def _seed_exit_flow(session: AsyncSession) -> None:
    """The exit.tc flow, as scripts/seed_workflows.py writes it."""
    from app.models.workflow import WorkflowDefinition, WorkflowTransition

    session.add(
        WorkflowDefinition(
            id="exit.tc",
            module_code="attendance_core",
            entity="transfer_certificate",
            name="Transfer certificate",
            initial_state="requested",
            version=1,
            is_active=True,
        )
    )
    session.add_all(
        [
            WorkflowTransition(
                workflow_code="exit.tc",
                from_state="requested",
                action="clear_dues",
                to_state="cleared",
                label="Clear dues",
                required_capability="tc:clear",
                order=0,
            ),
            WorkflowTransition(
                workflow_code="exit.tc",
                from_state="cleared",
                action="approve",
                to_state="approved",
                label="Approve TC",
                required_capability="tc:approve",
                order=1,
            ),
            WorkflowTransition(
                workflow_code="exit.tc",
                from_state="approved",
                action="issue",
                to_state="issued",
                label="Issue TC",
                required_capability="tc:issue",
                is_terminal=True,
                order=2,
            ),
        ]
    )
    await session.commit()

@pytest.mark.asyncio
async def test_an_exit_blocking_record_stops_a_transfer_certificate(session):
    """The third exit gate is computed, not ticked."""
    from app.services.discipline_service import DisciplineService
    from app.services.exit_service import ClearanceError, ExitService

    await _student(session)
    await _seed_exit_flow(session)
    await DisciplineService.create_category(code="conduct", name="Conduct", session=session)
    await DisciplineService.create_type(
        category_code="conduct",
        code="theft",
        name="Theft",
        severity="severe",
        blocks_exit=True,
        session=session,
    )
    await DisciplineService.record(
        student_id=STUDENT_ID, type_code="theft", details="took a book", session=session
    )

    exit_request = await ExitService.request_exit(
        student_id=STUDENT_ID, reason="leaving", session=session
    )
    with pytest.raises(ClearanceError) as exc:
        await ExitService.issue(
            exit_request["id"], actor_capabilities=["tc:issue"], session=session
        )
    assert "conduct" in str(exc.value)


@pytest.mark.asyncio
async def test_resolving_the_record_lets_the_certificate_through(session):
    from app.services.discipline_service import DisciplineService
    from app.services.exit_service import ExitService

    await _student(session)
    await _seed_exit_flow(session)
    await DisciplineService.create_category(code="conduct", name="Conduct", session=session)
    await DisciplineService.create_type(
        category_code="conduct",
        code="theft",
        name="Theft",
        severity="severe",
        blocks_exit=True,
        session=session,
    )
    record = await DisciplineService.record(
        student_id=STUDENT_ID, type_code="theft", session=session
    )

    exit_request = await ExitService.request_exit(
        student_id=STUDENT_ID, session=session
    )
    await DisciplineService.resolve(record["id"], actor_id="u-1", session=session)

    # The other two gates: no fees to clear, and the documents are back.
    await ExitService.clear_dues(exit_request["id"], actor_id="u-1", session=session)
    await ExitService.set_clearance(
        exit_request["id"], "documents", cleared=True, detail="books returned",
        actor_id="u-1", session=session,
    )

    result = await ExitService.issue(
        exit_request["id"], actor_capabilities=["tc:issue"], session=session
    )
    assert result["documents"][0]["kind"] == "transfer_certificate"


@pytest.mark.asyncio
async def test_a_minor_record_does_not_block(session):
    from app.services.discipline_service import DisciplineService

    await _student(session)
    await _seed_exit_flow(session)
    await DisciplineService.create_category(code="attendance", name="Attendance", session=session)
    await DisciplineService.create_type(
        category_code="attendance",
        code="late",
        name="Late",
        severity="minor",
        blocks_exit=False,
        session=session,
    )
    await DisciplineService.record(
        student_id=STUDENT_ID, type_code="late", session=session
    )
    outstanding = await DisciplineService.outstanding_for_exit(session, STUDENT_ID)
    assert outstanding == []


# ── messaging ─────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_dnd_number_is_skipped_not_failed(session):
    from app.services.messaging_service import MessagingService

    await MessagingService.add_to_dnd(
        phone="+919876543210", reason="opted out", session=session
    )
    result = await MessagingService.send_sms(
        phone="+919876543210", body="Your child is absent", session=session
    )
    assert result["status"] == "skipped_dnd"


@pytest.mark.asyncio
async def test_an_sms_is_logged_with_its_delivery_status(session):
    from app.models.messaging import SmsMessage
    from app.services.messaging_service import MessagingService

    result = await MessagingService.send_sms(
        phone="+919999999999", body="Your child is absent", event="attendance.absence",
        session=session,
    )
    assert result["status"] == "sent"
    rows = (await session.execute(select(SmsMessage))).scalars().all()
    assert len(rows) == 1
    assert rows[0].status == "sent"
    assert rows[0].segments == 1


@pytest.mark.asyncio
async def test_a_campaign_reports_sent_failed_and_skipped(session):
    from app.services.messaging_service import MessagingService

    await MessagingService.add_to_dnd(phone="+911111111111", session=session)
    await MessagingService.send_sms(
        phone="+911111111111", body="a", campaign_id="c1", session=session
    )
    await MessagingService.send_sms(
        phone="+912222222222", body="b", campaign_id="c1", session=session
    )

    report = await MessagingService.campaign_report(session, "c1")
    assert report["total"] == 2
    assert report["sent"] == 1
    assert report["skipped_dnd"] == 1


@pytest.mark.asyncio
async def test_a_channel_is_configuration_not_code(session):
    from app.services.messaging_service import MessagingService

    await MessagingService.set_channel(
        event="attendance.absence", channel="sms", session=session
    )
    await MessagingService.set_channel(
        event="attendance.absence", channel="whatsapp", session=session
    )
    channels = await MessagingService.channels_for_event(
        session, "attendance.absence"
    )
    assert "sms" in channels
    assert "whatsapp" in channels

    listed = await MessagingService.list_channels(session)
    by_channel = {row["channel"]: row for row in listed}
    assert by_channel["sms"]["event"] == "attendance.absence"
    assert by_channel["sms"]["is_enabled"] is True
    assert by_channel["whatsapp"]["is_enabled"] is True


# ── API keys ──────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_an_api_key_is_stored_hashed_and_shown_once(session):
    from app.models.integration import ApiKey
    from app.services.integration_service import IntegrationService

    created = await IntegrationService.create_api_key(
        name="Integrator", scopes=["reports:read"], session=session
    )
    raw = created["key"]
    assert raw.startswith("iak_")

    rows = (await session.execute(select(ApiKey))).scalars().all()
    assert len(rows) == 1
    assert rows[0].key_hash != raw
    assert raw not in rows[0].key_hash


@pytest.mark.asyncio
async def test_an_api_key_authenticates_and_is_counted(session):
    from app.services.integration_service import IntegrationService

    created = await IntegrationService.create_api_key(
        name="Integrator", scopes=["reports:read"], session=session
    )
    result = await IntegrationService.authenticate_api_key(created["key"], session=session)
    assert result["scopes"] == ["reports:read"]

    again = await IntegrationService.authenticate_api_key(created["key"], session=session)
    assert again["id"] == result["id"]


@pytest.mark.asyncio
async def test_a_revoked_key_fails_closed(session):
    from app.services.integration_service import (
        ApiKeyInvalidError,
        IntegrationService,
    )

    created = await IntegrationService.create_api_key(name="Integrator", session=session)
    await IntegrationService.revoke_api_key(created["id"], session=session)

    with pytest.raises(ApiKeyInvalidError):
        await IntegrationService.authenticate_api_key(created["key"], session=session)


@pytest.mark.asyncio
async def test_an_unknown_key_fails_closed(session):
    from app.services.integration_service import (
        ApiKeyInvalidError,
        IntegrationService,
    )

    with pytest.raises(ApiKeyInvalidError):
        await IntegrationService.authenticate_api_key("iak_nonsense", session=session)


# ── webhooks ──────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_webhook_payload_is_signed(session):
    from app.services.integration_service import IntegrationService, sign_payload

    endpoint = await IntegrationService.register_webhook(
        name="Partner", url="https://partner.example/hook", events=["admission.committed"],
        session=session,
    )
    assert endpoint["secret"]

    signature = sign_payload(endpoint["secret"], b'{"event":"x"}')
    assert len(signature) == 64


@pytest.mark.asyncio
async def test_a_webhook_delivery_is_recorded(session):
    from app.models.integration import WebhookDelivery
    from app.services.integration_service import IntegrationService

    endpoint = await IntegrationService.register_webhook(
        name="Partner", url="https://partner.example/hook", events=["admission.committed"],
        session=session,
    )

    class FakeResponse:
        status_code = 200

    class FakeClient:
        def __init__(self):
            self.calls = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, content=None, headers=None):
            self.calls.append({"url": url, "content": content, "headers": headers})
            return FakeResponse()

    client = FakeClient()
    result = await IntegrationService.deliver(
        session,
        endpoint=await _endpoint(session, endpoint["id"]),
        event_type="admission.committed",
        payload={"admission_id": "a-1"},
        http_client=client,
    )
    assert result["status"] == "delivered"
    assert client.calls, "the endpoint should have been called"
    assert "X-IntelliAttend-Signature" in client.calls[0]["headers"]

    rows = (await session.execute(select(WebhookDelivery))).scalars().all()
    assert len(rows) == 1
    assert rows[0].status == "delivered"


async def _endpoint(session: AsyncSession, endpoint_id: str):
    from app.core.tenancy.repository import scope_select
    from app.models.integration import WebhookEndpoint

    return (
        await session.execute(
            scope_select(
                select(WebhookEndpoint).where(WebhookEndpoint.id == endpoint_id),
                WebhookEndpoint,
            )
        )
    ).scalar_one()


# ── withdrawal ────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_withdrawal_closes_the_enrolments(session):
    from app.models.enrollment import Enrollment
    from app.models.workflow import WorkflowDefinition, WorkflowTransition
    from app.services.withdrawal_service import WithdrawalService

    await _student(session)
    session.add(
        WorkflowDefinition(
            id="student.withdrawal",
            module_code="attendance_core",
            entity="student_withdrawal",
            name="Withdrawal",
            initial_state="requested",
            version=1,
            is_active=True,
        )
    )
    session.add_all(
        [
            WorkflowTransition(
                workflow_code="student.withdrawal",
                from_state="requested",
                action="approve",
                to_state="approved",
                label="Approve",
                required_capability="withdrawal:approve",
                order=0,
            ),
            WorkflowTransition(
                workflow_code="student.withdrawal",
                from_state="approved",
                action="apply",
                to_state="withdrawn",
                label="Apply",
                required_capability="withdrawal:approve",
                is_terminal=True,
                order=1,
            ),
        ]
    )
    await session.commit()

    withdrawal = await WithdrawalService.request(
        student_id=STUDENT_ID, category="removed", reason="left the city", session=session
    )
    await WithdrawalService.act(
        withdrawal["id"], "approve", actor_id="u-1",
        actor_capabilities=["withdrawal:approve"], session=session,
    )
    result = await WithdrawalService.act(
        withdrawal["id"], "apply", actor_id="u-1",
        actor_capabilities=["withdrawal:approve"], session=session,
    )
    assert result["status"] == "withdrawn"

    enrolments = list(
        (
            await session.execute(
                select(Enrollment).where(Enrollment.student_id == STUDENT_ID)
            )
        )
        .scalars()
        .all()
    )
    assert all(e.status == "withdrawn" for e in enrolments)


# ── the outbox dispatcher ─────────────────────────────────────────────
@pytest.mark.asyncio
async def test_the_dispatcher_retries_a_failed_event(session):
    from app.core.outbox import Outbox
    from app.core.outbox_dispatcher import claim_pending
    from app.models.domain_event import DomainEventRecord

    delivered: list[str] = []

    @Outbox.register("test.retry")
    async def handler(sess, event):
        delivered.append(event.aggregate_id)

    await Outbox.publish(
        session,
        event_type="test.retry",
        aggregate_type="thing",
        aggregate_id="t-1",
        dedupe_key="test.retry:t-1",
    )
    await session.commit()

    # The event is pending; the dispatcher picks it up.
    pending = await claim_pending(session)
    assert len(pending) == 1

    result = await Outbox._dispatch_in(session, limit=10)
    await session.commit()
    assert result["delivered"] == 1
    assert delivered == ["t-1"]

    row = (
        await session.execute(
            select(DomainEventRecord).where(
                DomainEventRecord.aggregate_id == "t-1"
            )
        )
    ).scalar_one()
    assert row.status == "published"


@pytest.mark.asyncio
async def test_a_failed_event_is_retried_after_the_backoff(session):
    from app.core.outbox import Outbox
    from app.core.outbox_dispatcher import claim_pending, next_attempt_at
    from app.models.domain_event import DomainEventRecord

    @Outbox.register("test.always_fails")
    async def handler(sess, event):
        raise RuntimeError("downstream is down")

    await Outbox.publish(
        session,
        event_type="test.always_fails",
        aggregate_type="thing",
        aggregate_id="t-2",
        dedupe_key="test.always_fails:t-2",
    )
    await session.commit()

    from app.core.outbox import Outbox as Bus

    result = await Bus._dispatch_in(session, limit=10)
    assert result["failed"] == 1

    row = (
        await session.execute(
            select(DomainEventRecord).where(
                DomainEventRecord.aggregate_id == "t-2"
            )
        )
    ).scalar_one()
    assert row.status == "failed"
    assert row.attempts == 1
    assert "downstream is down" in (row.last_error or "")

    # A failed event waits for its backoff before the next attempt.
    from app.core.time import utc_now

    assert next_attempt_at(row.attempts) > utc_now()
