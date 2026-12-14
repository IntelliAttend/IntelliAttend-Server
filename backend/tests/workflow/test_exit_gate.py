"""The exit gate - the test that proves the difference.

SKOOL4U issues a transfer certificate by writing a row
(``Insert_TransferCertificate``) and listing it
(``getTransferCertificateList``). There is no gate: nothing checks that the
student owes nothing, that the books are back, or that there is nothing
outstanding.

These tests pin the gate:

  * a transfer certificate cannot be issued while the student owes money;
  * the dues gate is computed from the fee ledger, not set by hand;
  * a clearance that the school has not confirmed blocks the issue;
  * once every gate is clear, the certificate is issued with a number;
  * issuing twice does not issue twice.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from app.services.exit_service import ClearanceError, ExitService
from app.services.fee_service import FeeService

TENANT_ID = "tenant_a"

CAPS = ["tc:submit", "tc:clear", "tc:approve", "tc:issue"]


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

    set_tenant_context(TenantContext(tenant_id=TENANT_ID, user_id="u-1", role="admin"))
    yield
    clear_tenant_context()


@pytest.fixture(autouse=True)
def _clean_registry():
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


async def _seed_flow(session: AsyncSession) -> None:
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


async def _fees(session: AsyncSession, student_id: str, amount: float) -> None:
    """A fee agreement of `amount` for the student, with a receipt of half."""
    await FeeService.create_firm(code="TUI", name="Tuition", session=session)
    await FeeService.create_head(
        firm_code="TUI", code="term1", name="Term 1 tuition", session=session
    )
    await FeeService.create_structure(
        code="std",
        name="Standard",
        lines=[{"head_code": "term1", "amount": amount}],
        academic_year="2026-27",
        session=session,
    )
    await FeeService.apply_structure(
        student_id=student_id, structure_code="std", session=session
    )
    if amount > 0:
        await FeeService.collect(
            student_id=student_id, amount=amount / 2, mode="cash", session=session
        )


async def _exit_request(session: AsyncSession, student_id: str) -> str:
    result = await ExitService.request_exit(
        student_id=student_id, reason="relocating", session=session
    )
    return result["id"]


@pytest.mark.asyncio
async def test_a_certificate_cannot_be_issued_while_dues_are_outstanding(session):
    await _seed_flow(session)
    await _fees(session, "s1@test-school.edu", 10000.0)
    exit_id = await _exit_request(session, "s1@test-school.edu")

    with pytest.raises(ClearanceError) as exc:
        await ExitService.issue(exit_id, actor_capabilities=CAPS, session=session)
    assert "dues" in str(exc.value)


@pytest.mark.asyncio
async def test_the_dues_gate_refuses_to_clear_while_money_is_owed(session):
    await _seed_flow(session)
    await _fees(session, "s1@test-school.edu", 10000.0)
    exit_id = await _exit_request(session, "s1@test-school.edu")

    with pytest.raises(ClearanceError):
        await ExitService.clear_dues(exit_id, actor_id="u-1", session=session)

    detail = await ExitService.get(session, exit_id)
    dues = [c for c in detail["clearances"] if c["kind"] == "dues"][0]
    assert dues["is_cleared"] is False
    assert "Outstanding balance" in (dues["detail"] or "")


@pytest.mark.asyncio
async def test_dues_cannot_be_cleared_by_hand(session):
    """The dues gate is computed, never ticked."""
    await _seed_flow(session)
    await _fees(session, "s1@test-school.edu", 10000.0)
    exit_id = await _exit_request(session, "s1@test-school.edu")

    with pytest.raises(ClearanceError):
        await ExitService.set_clearance(
            exit_id, "dues", cleared=True, actor_id="u-1", session=session
        )


@pytest.mark.asyncio
async def test_a_certificate_cannot_be_issued_before_the_other_gates_are_confirmed(session):
    await _seed_flow(session)
    await _fees(session, "s1@test-school.edu", 0.0)
    exit_id = await _exit_request(session, "s1@test-school.edu")

    # Dues are clear (nothing owed), but the office has not confirmed the
    # documents or conduct.
    await ExitService.clear_dues(exit_id, actor_id="u-1", session=session)

    with pytest.raises(ClearanceError) as exc:
        await ExitService.issue(exit_id, actor_capabilities=CAPS, session=session)
    # Only the manual gate is outstanding: dues and conduct are computed and
    # clear themselves when nothing is owed and nothing is outstanding.
    assert "documents" in str(exc.value)


@pytest.mark.asyncio
async def test_a_certificate_is_issued_once_every_gate_is_clear(session):
    await _seed_flow(session)
    await _fees(session, "s1@test-school.edu", 10000.0)
    exit_id = await _exit_request(session, "s1@test-school.edu")

    # The student owes half; they pay the rest.
    await FeeService.collect(
        student_id="s1@test-school.edu",
        amount=5000.0,
        mode="cash",
        session=session,
    )

    await ExitService.clear_dues(exit_id, actor_id="u-1", session=session)
    await ExitService.set_clearance(
        exit_id, "documents", cleared=True, detail="books returned", actor_id="u-1", session=session
    )
    # conduct is computed, not confirmed by hand - nothing outstanding, so it
    # clears itself when the certificate is issued.

    result = await ExitService.issue(
        exit_id, actor_capabilities=CAPS, actor_id="u-2", session=session
    )
    assert len(result["documents"]) == 1
    assert result["documents"][0]["kind"] == "transfer_certificate"
    assert result["documents"][0]["number"].startswith("CERT")

    detail = await ExitService.get(session, exit_id)
    assert detail["status"] == "issued"
    assert detail["outstanding"] == []


@pytest.mark.asyncio
async def test_issuing_twice_does_not_issue_twice(session):
    await _seed_flow(session)
    await _fees(session, "s1@test-school.edu", 0.0)
    exit_id = await _exit_request(session, "s1@test-school.edu")
    await ExitService.clear_dues(exit_id, actor_id="u-1", session=session)
    await ExitService.set_clearance(exit_id, "documents", cleared=True, session=session)

    first = await ExitService.issue(exit_id, actor_capabilities=CAPS, session=session)
    second = await ExitService.issue(exit_id, actor_capabilities=CAPS, session=session)
    assert first["documents"][0]["number"] == second["documents"][0]["number"]
    assert second["documents"][0]["already_issued"] is True


@pytest.mark.asyncio
async def test_the_issuer_needs_the_capability(session):
    await _seed_flow(session)
    await _fees(session, "s1@test-school.edu", 0.0)
    exit_id = await _exit_request(session, "s1@test-school.edu")
    await ExitService.clear_dues(exit_id, actor_id="u-1", session=session)
    await ExitService.set_clearance(exit_id, "documents", cleared=True, session=session)

    with pytest.raises(ClearanceError):
        await ExitService.issue(
            exit_id, actor_capabilities=["tc:submit"], actor_id="u-2", session=session
        )


@pytest.mark.asyncio
async def test_a_computed_gate_cannot_be_set_by_hand(session):
    """Dues and conduct are decided by the system, not by a tick."""
    await _seed_flow(session)
    await _fees(session, "s1@test-school.edu", 0.0)
    exit_id = await _exit_request(session, "s1@test-school.edu")

    for kind in ("dues", "conduct"):
        with pytest.raises(ClearanceError):
            await ExitService.set_clearance(exit_id, kind, cleared=True, session=session)


@pytest.mark.asyncio
async def test_a_student_cannot_have_two_open_exit_requests(session):
    await _seed_flow(session)
    from app.services.exit_service import ExitStateError

    await _exit_request(session, "s1@test-school.edu")
    with pytest.raises(ExitStateError):
        await _exit_request(session, "s1@test-school.edu")


@pytest.mark.asyncio
async def test_the_exit_walks_the_workflow(session):
    from app.core.workflow import WorkflowEngine

    await _seed_flow(session)
    await _fees(session, "s1@test-school.edu", 0.0)
    exit_id = await _exit_request(session, "s1@test-school.edu")

    step = await ExitService.act(
        exit_id, "clear_dues", actor_id="u-1", actor_capabilities=CAPS, session=session
    )
    assert step["state"] == "cleared"

    step = await ExitService.act(
        exit_id, "approve", actor_id="u-2", actor_capabilities=CAPS, session=session
    )
    assert step["state"] == "approved"

    step = await ExitService.act(
        exit_id, "issue", actor_id="u-2", actor_capabilities=CAPS, session=session
    )
    assert step["state"] == "issued"


@pytest.mark.asyncio
async def test_the_exit_event_is_published(session):
    from sqlalchemy import select

    from app.core.outbox import Outbox
    from app.models.domain_event import DomainEventRecord

    await _seed_flow(session)
    await _fees(session, "s1@test-school.edu", 0.0)
    exit_id = await _exit_request(session, "s1@test-school.edu")
    await ExitService.clear_dues(exit_id, actor_id="u-1", session=session)
    await ExitService.set_clearance(exit_id, "documents", cleared=True, session=session)
    await ExitService.issue(exit_id, actor_capabilities=CAPS, session=session)

    events = (await session.execute(select(DomainEventRecord))).scalars().all()
    issued = [e for e in events if e.event_type == "exit.documents_issued"]
    assert len(issued) == 1
    assert issued[0].payload["student_id"] == "s1@test-school.edu"
