"""FeeService contract tests.

The rule the module exists to keep: **dues are always recomputed**, never
stored. These tests pin:

  * the catalogue (firm -> head) and structures (head, amount templates);
  * applying a structure snapshots the agreed amounts onto the student;
  * a receipt reduces what is owed and gets a gapless receipt number;
  * an adjustment (waiver) reduces what is owed;
  * due = agreed - paid - adjusted, per head and in total;
  * a refund opens the fee.refund workflow and cannot be paid before approval.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from app.services.fee_service import FeeError, FeeService, FeeStateError

TENANT_ID = "tenant_a"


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
        await session_conn_run_sync(conn)
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s
    await engine.dispose()


async def session_conn_run_sync(conn):
    await conn.run_sync(Base.metadata.create_all)


async def _catalogue(session: AsyncSession) -> dict:
    """A tuition firm with two heads, and a structure over them."""
    await FeeService.create_firm(code="TUI", name="Tuition", session=session)
    await FeeService.create_head(
        firm_code="TUI", code="term1", name="Term 1 tuition", session=session
    )
    await FeeService.create_head(
        firm_code="TUI", code="term2", name="Term 2 tuition", session=session
    )
    structure = await FeeService.create_structure(
        code="2026-27-standard",
        name="Standard 2026-27",
        lines=[
            {"head_code": "term1", "amount": 25000.0},
            {"head_code": "term2", "amount": 25000.0},
        ],
        academic_year="2026-27",
        session=session,
    )
    return structure


@pytest.mark.asyncio
async def test_the_catalogue_lists_firms_with_their_heads(session):
    await _catalogue(session)
    catalogue = await FeeService.list_catalogue(session)
    assert len(catalogue["firms"]) == 1
    firm = catalogue["firms"][0]
    assert firm["code"] == "TUI"
    assert {h["code"] for h in firm["heads"]} == {"term1", "term2"}


@pytest.mark.asyncio
async def test_recurrence_generates_an_instalment_schedule(session):
    """C5: fee_heads.recurrence is no longer a dead field."""
    from sqlalchemy import select

    from app.models.fee import FeeInstalment

    await _catalogue(session)  # heads have recurrence='once'
    await FeeService.apply_structure(
        student_id="26-001@tenant_a", structure_code="2026-27-standard",
        academic_year="2026-27", session=session,
    )
    rows = (await session.execute(select(FeeInstalment))).scalars().all()
    assert len(rows) == 2  # one per head
    assert sum(r.amount for r in rows) == 50000.0


@pytest.mark.asyncio
async def test_rollover_is_idempotent(session):
    """C7: a second run does not create a second agreement for the year."""
    from app.models.academic_term import AcademicTerm

    await _catalogue(session)
    session.add(
        AcademicTerm(status="active", 
            id="term-2027-28", institution_id=TENANT_ID, code="2027-28-I",
            name="2027-28 I-Sem", academic_year="2027-28", semester="I-Sem",
            term_scheme="semester", term_no=1, source="confirmed",
        )
    )
    await session.flush()
    await FeeService.create_structure(
        code="2027-28-standard", name="Standard 2027-28",
        lines=[{"head_code": "term1", "amount": 30000.0},
               {"head_code": "term2", "amount": 30000.0}],
        academic_year="2027-28", session=session,
    )
    await FeeService.apply_structure(
        student_id="26-001@tenant_a", structure_code="2026-27-standard",
        academic_year="2026-27", session=session,
    )
    first = await FeeService.roll_over_year(
        session, from_year="2026-27", to_year="2027-28",
        structure_code="2027-28-standard", actor_id="u-1",
    )
    second = await FeeService.roll_over_year(
        session, from_year="2026-27", to_year="2027-28",
        structure_code="2027-28-standard", actor_id="u-1",
    )
    assert first["applied"] == 1
    assert second["applied"] == 0
    assert second["skipped"] == 1


@pytest.mark.asyncio
async def test_revising_a_structure_keeps_existing_agreements_unchanged(session):
    """C4: a fee revision opens a new version; old snapshots never change."""
    structure = await _catalogue(session)
    agreed = await FeeService.apply_structure(
        student_id="26-001@tenant_a", structure_code=structure["code"],
        academic_year="2026-27", session=session,
    )
    revised = await FeeService.revise_structure(
        structure_id=structure["id"],
        lines=[{"head_code": "term1", "amount": 30000.0},
               {"head_code": "term2", "amount": 30000.0}],
        session=session,
    )
    assert revised["version"] == 2
    assert revised["supersedes"] == structure["id"]
    ledger = await FeeService.ledger(session, "26-001@tenant_a", academic_year="2026-27")
    assert ledger["totals"]["agreed"] == agreed["agreed_total"] == 50000.0


@pytest.mark.asyncio
async def test_fees_can_increase_in_the_next_academic_year(session):
    """C1/C2: a student has one ACTIVE agreement per year, and the ledger
    answers for one year at a time. Year 2 may cost more than Year 1."""
    from app.models.academic_term import AcademicTerm

    await _catalogue(session)
    session.add(
        AcademicTerm(status="active", 
            id="term-2027-28", institution_id=TENANT_ID, code="2027-28-I",
            name="2027-28 I-Sem", academic_year="2027-28", semester="I-Sem",
            term_scheme="semester", term_no=1, source="confirmed",
        )
    )
    await session.flush()
    await FeeService.create_structure(
        code="2027-28-standard", name="Standard 2027-28",
        lines=[{"head_code": "term1", "amount": 30000.0},
               {"head_code": "term2", "amount": 30000.0}],
        academic_year="2027-28", session=session,
    )

    y1 = await FeeService.apply_structure(
        student_id="26-001@tenant_a", structure_code="2026-27-standard",
        academic_year="2026-27", session=session,
    )
    y2 = await FeeService.apply_structure(
        student_id="26-001@tenant_a", structure_code="2027-28-standard",
        academic_year="2027-28", session=session,
    )
    assert y1["agreed_total"] == 50000.0
    assert y2["agreed_total"] == 60000.0

    l1 = await FeeService.ledger(session, "26-001@tenant_a", academic_year="2026-27")
    l2 = await FeeService.ledger(session, "26-001@tenant_a", academic_year="2027-28")
    assert l1["totals"]["agreed"] == 50000.0
    assert l2["totals"]["agreed"] == 60000.0
    assert l1["totals"]["due"] == 50000.0
    assert l2["totals"]["due"] == 60000.0


@pytest.mark.asyncio
async def test_duplicate_firm_and_structure_codes_are_refused(session):
    await _catalogue(session)
    with pytest.raises(FeeStateError):
        await FeeService.create_firm(code="TUI", name="Again", session=session)
    with pytest.raises(FeeStateError):
        await FeeService.create_structure(
            code="2026-27-standard", name="Dup", lines=[{"head_code": "term1", "amount": 1}], session=session
        )


@pytest.mark.asyncio
async def test_applying_a_structure_snapshots_the_agreed_amounts(session):
    structure = await _catalogue(session)
    result = await FeeService.apply_structure(
        student_id="26-001@tenant_a",
        structure_code=structure["code"],
        academic_year="2026-27",
        session=session,
    )
    assert result["agreed_total"] == 50000.0

    ledger = await FeeService.ledger(session, "26-001@tenant_a")
    assert ledger["totals"]["agreed"] == 50000.0
    assert ledger["totals"]["paid"] == 0.0
    assert ledger["totals"]["due"] == 50000.0
    assert len(ledger["lines"]) == 2


@pytest.mark.asyncio
async def test_a_student_cannot_have_two_active_agreements(session):
    structure = await _catalogue(session)
    await FeeService.apply_structure(
        student_id="26-001@tenant_a", structure_code=structure["code"], session=session
    )
    with pytest.raises(FeeStateError):
        await FeeService.apply_structure(
            student_id="26-001@tenant_a", structure_code=structure["code"], session=session
        )


@pytest.mark.asyncio
async def test_a_receipt_reduces_the_due_and_gets_a_number(session):
    structure = await _catalogue(session)
    await FeeService.apply_structure(
        student_id="26-001@tenant_a", structure_code=structure["code"], session=session
    )
    receipt = await FeeService.collect(
        student_id="26-001@tenant_a", amount=20000.0, mode="cash", session=session
    )
    assert receipt["number"].startswith("RCPT")
    assert receipt["number"].endswith("000001")

    ledger = await FeeService.ledger(session, "26-001@tenant_a")
    assert ledger["totals"]["paid"] == 20000.0
    assert ledger["totals"]["due"] == 30000.0


@pytest.mark.asyncio
async def test_receipt_numbers_are_gapless(session):
    """Three receipts in a row take three consecutive numbers.

    The series is shared across the tenant, so the test asserts
    consecutiveness rather than a fixed start - a school's series runs
    across the whole year.
    """
    before = await FeeService.collect(
        student_id="26-001@tenant_a", amount=100.0, mode="cash", session=session
    )
    second = await FeeService.collect(
        student_id="26-001@tenant_a", amount=100.0, mode="cash", session=session
    )
    third = await FeeService.collect(
        student_id="26-001@tenant_a", amount=100.0, mode="cash", session=session
    )
    values = [int(r["number"].removeprefix("RCPT")) for r in (before, second, third)]
    assert values[1] == values[0] + 1
    assert values[2] == values[1] + 1


@pytest.mark.asyncio
async def test_collection_cannot_exceed_outstanding_due(session):
    """API-004: overpayment beyond the agreed/remaining due is refused."""
    structure = await _catalogue(session)
    await FeeService.apply_structure(
        student_id="26-001@tenant_a", structure_code=structure["code"], session=session
    )
    with pytest.raises(FeeError, match="exceeds outstanding"):
        await FeeService.collect(
            student_id="26-001@tenant_a", amount=50001.0, mode="cash", session=session
        )


@pytest.mark.asyncio
async def test_collection_rejects_unknown_fee_head(session):
    """API-004: a bogus head_id cannot be attached to a receipt."""
    with pytest.raises(FeeError, match="FEE_HEAD_NOT_FOUND"):
        await FeeService.collect(
            student_id="26-001@tenant_a",
            amount=100.0,
            mode="cash",
            head_id="does-not-exist",
            session=session,
        )


@pytest.mark.asyncio
async def test_unallocated_receipts_appear_in_ledger_lines(session):
    """API-007: totals and lines must reconcile even for headless receipts."""
    await FeeService.collect(
        student_id="26-001@tenant_a", amount=100.0, mode="cash", session=session
    )
    ledger = await FeeService.ledger(session, "26-001@tenant_a")
    unallocated = [line for line in ledger["lines"] if line["head_code"] == "UNALLOCATED"]
    assert unallocated and unallocated[0]["paid"] == 100.0
    assert round(sum(line["paid"] for line in ledger["lines"]), 2) == ledger["totals"]["paid"]


@pytest.mark.asyncio
async def test_adjustment_amount_bounds_are_enforced_in_service(session):
    """API-006: service callers cannot bypass the HTTP-layer amount check."""
    with pytest.raises(FeeError):
        await FeeService.adjust(
            student_id="26-001@tenant_a", amount=0, kind="credit",
            head_id=None, agreement_id=None, academic_year=None,
            reason="zero", created_by=None, session=session,
        )
    with pytest.raises(FeeError):
        await FeeService.adjust(
            student_id="26-001@tenant_a", amount=10, kind="nonsense",
            head_id=None, agreement_id=None, academic_year=None,
            reason="bad kind", created_by=None, session=session,
        )


@pytest.mark.asyncio
async def test_a_waiver_reduces_the_due(session):
    structure = await _catalogue(session)
    await FeeService.apply_structure(
        student_id="26-001@tenant_a", structure_code=structure["code"], session=session
    )
    await FeeService.adjust(
        student_id="26-001@tenant_a",
        amount=5000.0,
        kind="credit",
        reason="scholarship",
        session=session,
    )
    ledger = await FeeService.ledger(session, "26-001@tenant_a")
    assert ledger["totals"]["agreed"] == 50000.0
    assert ledger["totals"]["paid"] == 0.0
    assert ledger["totals"]["adjusted"] == 5000.0
    assert ledger["totals"]["due"] == 45000.0


@pytest.mark.asyncio
async def test_a_head_allocated_receipt_reduces_only_that_head(session):
    structure = await _catalogue(session)
    await FeeService.apply_structure(
        student_id="26-001@tenant_a", structure_code=structure["code"], session=session
    )
    catalogue = await FeeService.list_catalogue(session)
    head_id = catalogue["firms"][0]["heads"][0]["id"]

    await FeeService.collect(
        student_id="26-001@tenant_a",
        amount=10000.0,
        mode="cash",
        head_id=head_id,
        session=session,
    )
    ledger = await FeeService.ledger(session, "26-001@tenant_a")
    by_code = {ln["head_code"]: ln for ln in ledger["lines"]}
    assert by_code["term1"]["paid"] == 10000.0
    assert by_code["term1"]["due"] == 15000.0
    assert by_code["term2"]["paid"] == 0.0
    assert by_code["term2"]["due"] == 25000.0
    assert ledger["totals"]["due"] == 40000.0


@pytest.mark.asyncio
async def test_due_students_lists_only_those_who_owe(session):
    structure = await _catalogue(session)
    await FeeService.apply_structure(
        student_id="26-001@tenant_a", structure_code=structure["code"], session=session
    )
    await FeeService.apply_structure(
        student_id="26-002@tenant_a", structure_code=structure["code"], session=session
    )
    await FeeService.collect(
        student_id="26-001@tenant_a", amount=50000.0, mode="cash", session=session
    )
    owing = await FeeService.due_students(session)
    items = owing["items"] if isinstance(owing, dict) else owing
    assert [o["student_id"] for o in items] == ["26-002@tenant_a"]
    assert items[0]["due"] == 50000.0


@pytest.mark.asyncio
async def test_a_refund_opens_the_workflow_and_cannot_be_paid_before_approval(session):
    from app.models.workflow import WorkflowDefinition, WorkflowTransition

    session.add(
        WorkflowDefinition(
            id="fee.refund",
            module_code="fees",
            entity="fee_refund",
            name="Fee refund approval",
            initial_state="requested",
            version=1,
            is_active=True,
        )
    )
    session.add_all(
        [
            WorkflowTransition(
                workflow_code="fee.refund",
                from_state="requested",
                action="approve",
                to_state="approved",
                label="Approve refund",
                required_capability="refund:approve",
                order=0,
            ),
            WorkflowTransition(
                workflow_code="fee.refund",
                from_state="approved",
                action="pay",
                to_state="paid",
                label="Mark paid",
                required_capability="refund:pay",
                is_terminal=True,
                order=1,
            ),
        ]
    )
    await session.commit()

    refund = await FeeService.request_refund(
        student_id="26-001@tenant_a", amount=500.0, reason="overpaid", session=session
    )
    assert refund["status"] == "requested"
    assert refund["workflow_instance_id"]

    with pytest.raises(FeeStateError):
        await FeeService.mark_refund_paid(refund["id"], actor_capabilities=["refund:pay"], session=session)


@pytest.mark.asyncio
async def test_a_refund_moves_through_the_workflow_to_paid(session):
    from app.core.workflow import WorkflowEngine
    from app.models.workflow import WorkflowDefinition, WorkflowTransition

    session.add(
        WorkflowDefinition(
            id="fee.refund",
            module_code="fees",
            entity="fee_refund",
            name="Fee refund approval",
            initial_state="requested",
            version=1,
            is_active=True,
        )
    )
    session.add_all(
        [
            WorkflowTransition(
                workflow_code="fee.refund",
                from_state="requested",
                action="approve",
                to_state="approved",
                label="Approve refund",
                required_capability="refund:approve",
                order=0,
            ),
            WorkflowTransition(
                workflow_code="fee.refund",
                from_state="approved",
                action="pay",
                to_state="paid",
                label="Mark paid",
                required_capability="refund:pay",
                is_terminal=True,
                order=1,
            ),
        ]
    )
    await session.commit()

    refund = await FeeService.request_refund(
        student_id="26-001@tenant_a", amount=500.0, session=session
    )
    await WorkflowEngine.act(
        instance_id=refund["workflow_instance_id"],
        action="approve",
        actor_id="u-2",
        actor_capabilities=["refund:approve"],
        session=session,
    )
    paid = await FeeService.mark_refund_paid(refund["id"], actor_id="u-2", actor_capabilities=["refund:pay"], session=session)
    assert paid["status"] == "paid"


@pytest.mark.asyncio
async def test_approve_refund_is_workflow_gated_idempotent_and_payable(session):
    from app.core.workflow import CapabilityDeniedError
    from app.models.workflow import WorkflowDefinition, WorkflowTransition

    session.add(
        WorkflowDefinition(
            id="fee.refund",
            module_code="fees",
            entity="fee_refund",
            name="Fee refund approval",
            initial_state="requested",
            version=1,
            is_active=True,
        )
    )
    session.add_all(
        [
            WorkflowTransition(
                workflow_code="fee.refund",
                from_state="requested",
                action="approve",
                to_state="approved",
                label="Approve refund",
                required_capability="refund:approve",
                order=0,
            ),
            WorkflowTransition(
                workflow_code="fee.refund",
                from_state="approved",
                action="pay",
                to_state="paid",
                label="Mark paid",
                required_capability="refund:pay",
                is_terminal=True,
                order=1,
            ),
        ]
    )
    await session.commit()

    refund = await FeeService.request_refund(
        student_id="26-001@tenant_a", amount=500.0, session=session
    )

    with pytest.raises(CapabilityDeniedError):
        await FeeService.approve_refund(
            refund["id"], actor_id="u-2", actor_capabilities=[], session=session
        )

    approved = await FeeService.approve_refund(
        refund["id"], actor_id="u-2", actor_capabilities=["refund:approve"], session=session
    )
    assert approved["status"] == "approved"

    replay = await FeeService.approve_refund(
        refund["id"], actor_id="u-2", actor_capabilities=["refund:approve"], session=session
    )
    assert replay == approved

    paid = await FeeService.mark_refund_paid(
        refund["id"], actor_id="u-2", actor_capabilities=["refund:pay"], session=session
    )
    assert paid["status"] == "paid"


@pytest.mark.asyncio
async def test_a_non_positive_receipt_is_refused(session):
    with pytest.raises(FeeError):
        await FeeService.collect(
            student_id="26-001@tenant_a", amount=0, mode="cash", session=session
        )


@pytest.mark.asyncio
async def test_refund_cannot_exceed_receipt_balance(session):
    from app.models.workflow import WorkflowDefinition, WorkflowTransition
    session.add(WorkflowDefinition(id="fee.refund", module_code="fees", entity="fee_refund", name="Fee refund approval", initial_state="requested", version=1, is_active=True))
    session.add(WorkflowTransition(workflow_code="fee.refund", from_state="requested", action="approve", to_state="approved", required_capability="refund:approve", order=0))
    await session.commit()
    await _catalogue(session)
    await FeeService.apply_structure(student_id="26-001@tenant_a", structure_code="2026-27-standard", academic_year="2026-27", session=session)
    receipt = await FeeService.collect(student_id="26-001@tenant_a", amount=1000.0, mode="cash", session=session)
    await FeeService.request_refund(student_id="26-001@tenant_a", amount=700.0, receipt_id=receipt["id"], session=session)
    with pytest.raises(FeeStateError):
        await FeeService.request_refund(student_id="26-001@tenant_a", amount=400.0, receipt_id=receipt["id"], session=session)


@pytest.mark.asyncio
async def test_cancelled_receipt_is_excluded_from_ledger(session):
    await _catalogue(session)
    await FeeService.apply_structure(student_id="26-001@tenant_a", structure_code="2026-27-standard", academic_year="2026-27", session=session)
    receipt = await FeeService.collect(student_id="26-001@tenant_a", amount=5000.0, mode="cash", session=session)
    await FeeService.cancel_receipt(receipt["id"], actor_id="u-1", reason="mistake", session=session)
    ledger = await FeeService.ledger(session, "26-001@tenant_a", academic_year="2026-27")
    assert ledger["totals"]["paid"] == 0.0
    assert ledger["totals"]["due"] == 50000.0


@pytest.mark.asyncio
async def test_duplicate_refund_request_is_idempotent(session):
    from app.models.workflow import WorkflowDefinition, WorkflowTransition
    session.add(WorkflowDefinition(id="fee.refund", module_code="fees", entity="fee_refund", name="Fee refund approval", initial_state="requested", version=1, is_active=True))
    session.add(WorkflowTransition(workflow_code="fee.refund", from_state="requested", action="approve", to_state="approved", required_capability="refund:approve", order=0))
    await session.commit()
    await _catalogue(session)
    await FeeService.apply_structure(student_id="26-001@tenant_a", structure_code="2026-27-standard", academic_year="2026-27", session=session)
    receipt = await FeeService.collect(student_id="26-001@tenant_a", amount=1000.0, mode="cash", session=session)
    r1 = await FeeService.request_refund(student_id="26-001@tenant_a", amount=500.0, receipt_id=receipt["id"], session=session)
    r2 = await FeeService.request_refund(student_id="26-001@tenant_a", amount=500.0, receipt_id=receipt["id"], session=session)
    assert r1["id"] == r2["id"]
    assert r2.get("idempotent") is True


@pytest.mark.asyncio
async def test_adjustment_reject_marks_status(session):
    await _catalogue(session)
    await FeeService.apply_structure(student_id="26-001@tenant_a", structure_code="2026-27-standard", academic_year="2026-27", session=session)
    adj = await FeeService.adjust(student_id="26-001@tenant_a", amount=1000.0, kind="credit", reason="waiver", session=session)
    out = await FeeService.reject_adjustment(adj["id"], actor_id="u-1", reason="Not eligible", session=session)
    assert out["status"] == "rejected"
    items = await FeeService.list_adjustments(session, student_id="26-001@tenant_a")
    assert any(i["id"] == adj["id"] and i["status"] == "rejected" for i in items)


@pytest.mark.asyncio
async def test_duplicate_no_receipt_refund_is_idempotent(session):
    from app.models.workflow import WorkflowDefinition, WorkflowTransition
    session.add(WorkflowDefinition(id="fee.refund", module_code="fees", entity="fee_refund", name="Fee refund approval", initial_state="requested", version=1, is_active=True))
    session.add(WorkflowTransition(workflow_code="fee.refund", from_state="requested", action="approve", to_state="approved", required_capability="refund:approve", order=0))
    await session.commit()
    await _catalogue(session)
    await FeeService.apply_structure(student_id="26-001@tenant_a", structure_code="2026-27-standard", academic_year="2026-27", session=session)
    r1 = await FeeService.request_refund(student_id="26-001@tenant_a", amount=500.0, reason="dup", session=session)
    r2 = await FeeService.request_refund(student_id="26-001@tenant_a", amount=500.0, reason="dup", session=session)
    assert r1["id"] == r2["id"]
    assert r2.get("idempotent") is True

@pytest.mark.asyncio
async def test_receipt_cancel_reactivate_emit_audit(session):
    from sqlalchemy import select

    from app.models.tenant_audit import TenantAuditEvent

    await _catalogue(session)
    await FeeService.apply_structure(student_id="26-001@tenant_a", structure_code="2026-27-standard", session=session)
    rec = await FeeService.collect(student_id="26-001@tenant_a", amount=1000.0, mode="cash", session=session)
    await FeeService.cancel_receipt(rec["id"], actor_id="u-1", reason="mistake", session=session)
    await FeeService.reactivate_receipt(rec["id"], actor_id="u-1", session=session)

    rows = list((await session.execute(select(TenantAuditEvent).where(TenantAuditEvent.target_id == rec["id"]).order_by(TenantAuditEvent.created_at))).scalars().all())
    actions = [r.action for r in rows]
    assert "fee.receipt.cancelled" in actions
    assert "fee.receipt.reactivated" in actions
    cancel = next(r for r in rows if r.action == "fee.receipt.cancelled")
    assert cancel.actor_id == "u-1"
    assert cancel.detail["reason"] == "mistake"
    assert cancel.detail["receipt_number"] == rec["number"]


@pytest.mark.asyncio
async def test_adjustment_approve_reject_emit_audit(session):
    from sqlalchemy import select

    from app.models.tenant_audit import TenantAuditEvent

    adj = await FeeService.adjust(student_id="26-001@tenant_a", amount=500.0, kind="credit", reason="waiver", created_by="u-1", session=session)
    await FeeService.approve_adjustment(adj["id"], actor_id="u-2", session=session)
    rows = list((await session.execute(select(TenantAuditEvent).where(TenantAuditEvent.target_id == adj["id"]))).scalars().all())
    assert any(r.action == "fee.adjustment.approved" and r.actor_id == "u-2" for r in rows)

    adj2 = await FeeService.adjust(student_id="26-001@tenant_a", amount=200.0, kind="credit", reason="other", created_by="u-1", session=session)
    await FeeService.reject_adjustment(adj2["id"], actor_id="u-3", reason="nope", session=session)
    rows2 = list((await session.execute(select(TenantAuditEvent).where(TenantAuditEvent.target_id == adj2["id"]))).scalars().all())
    rej = next(r for r in rows2 if r.action == "fee.adjustment.rejected")
    assert rej.actor_id == "u-3"
    assert rej.detail["reason"] == "nope"


@pytest.mark.asyncio
async def test_refund_paid_emits_audit(session):
    from sqlalchemy import select

    from app.core.workflow import WorkflowEngine
    from app.models.tenant_audit import TenantAuditEvent
    from app.models.workflow import WorkflowDefinition, WorkflowTransition

    session.add(WorkflowDefinition(id="fee.refund", module_code="fees", entity="fee_refund", name="Fee refund approval", initial_state="requested", version=1, is_active=True))
    session.add_all([
        WorkflowTransition(workflow_code="fee.refund", from_state="requested", action="approve", to_state="approved", label="Approve refund", required_capability="refund:approve", order=0),
        WorkflowTransition(workflow_code="fee.refund", from_state="approved", action="pay", to_state="paid", label="Mark paid", required_capability="refund:pay", is_terminal=True, order=1),
    ])
    await session.commit()

    refund = await FeeService.request_refund(student_id="26-001@tenant_a", amount=500.0, session=session)
    await WorkflowEngine.act(instance_id=refund["workflow_instance_id"], action="approve", actor_id="u-2", actor_capabilities=["refund:approve"], session=session)
    await FeeService.mark_refund_paid(refund["id"], actor_id="u-pay", actor_capabilities=["refund:pay"], session=session)

    rows = list((await session.execute(select(TenantAuditEvent).where(TenantAuditEvent.target_id == refund["id"]))).scalars().all())
    paid = next(r for r in rows if r.action == "fee.refund.paid")
    assert paid.actor_id == "u-pay"
    assert paid.detail["amount"] == 500.0

async def _seed_refund_workflow(session: AsyncSession) -> None:
    from app.core.workflow import WorkflowDefinition, WorkflowTransition

    session.add(
        WorkflowDefinition(
            id="fee.refund",
            module_code="fees",
            entity="fee_refund",
            name="Fee refund approval",
            initial_state="requested",
            version=1,
            is_active=True,
        )
    )
    session.add_all(
        [
            WorkflowTransition(
                workflow_code="fee.refund",
                from_state="requested",
                action="approve",
                to_state="approved",
                label="Approve refund",
                required_capability="refund:approve",
                order=0,
            ),
            WorkflowTransition(
                workflow_code="fee.refund",
                from_state="approved",
                action="pay",
                to_state="paid",
                label="Mark paid",
                required_capability="refund:pay",
                is_terminal=True,
                order=1,
            ),
        ]
    )
    await session.commit()


@pytest.mark.asyncio
async def test_cancelled_receipt_cannot_be_refunded(session):
    from app.services.fee_service import FeeStateError

    await _catalogue(session)
    await FeeService.apply_structure(
        student_id="26-001@tenant_a",
        structure_code="2026-27-standard",
        academic_year="2026-27",
        session=session,
    )
    receipt = await FeeService.collect(
        student_id="26-001@tenant_a", amount=1000.0, mode="cash", session=session
    )
    await FeeService.cancel_receipt(
        receipt["id"], actor_id="u-1", reason="void", session=session
    )

    with pytest.raises(FeeStateError):
        await FeeService.request_refund(
            student_id="26-001@tenant_a",
            amount=500.0,
            receipt_id=receipt["id"],
            session=session,
        )


@pytest.mark.asyncio
async def test_refund_request_is_idempotent_after_paid(session):
    from app.core.workflow import WorkflowEngine

    await _seed_refund_workflow(session)
    receipt = await FeeService.collect(
        student_id="26-001@tenant_a", amount=1000.0, mode="cash", session=session
    )
    first = await FeeService.request_refund(
        student_id="26-001@tenant_a",
        amount=500.0,
        receipt_id=receipt["id"],
        session=session,
    )
    await WorkflowEngine.act(
        instance_id=first["workflow_instance_id"],
        action="approve",
        actor_id="u-2",
        actor_capabilities=["refund:approve"],
        session=session,
    )
    await FeeService.mark_refund_paid(
        first["id"],
        actor_id="u-pay",
        actor_capabilities=["refund:pay"],
        session=session,
    )

    replay = await FeeService.request_refund(
        student_id="26-001@tenant_a",
        amount=500.0,
        receipt_id=receipt["id"],
        session=session,
    )
    assert replay["idempotent"] is True
    assert replay["id"] == first["id"]


@pytest.mark.asyncio
async def test_mark_refund_paid_requires_real_capability(session):
    from app.core.workflow import CapabilityDeniedError, WorkflowEngine

    await _seed_refund_workflow(session)
    receipt = await FeeService.collect(
        student_id="26-001@tenant_a", amount=1000.0, mode="cash", session=session
    )
    refund = await FeeService.request_refund(
        student_id="26-001@tenant_a",
        amount=500.0,
        receipt_id=receipt["id"],
        session=session,
    )
    await WorkflowEngine.act(
        instance_id=refund["workflow_instance_id"],
        action="approve",
        actor_id="u-2",
        actor_capabilities=["refund:approve"],
        session=session,
    )

    with pytest.raises(CapabilityDeniedError):
        await FeeService.mark_refund_paid(
            refund["id"], actor_id="u-x", actor_capabilities=[], session=session
        )
