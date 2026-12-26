"""WorkflowEngine contract tests.

These are the rules the whole platform's approvals depend on:

  * only declared transitions are applied;
  * a transition that requires a capability is refused without it;
  * a terminal state accepts nothing further;
  * the history records every move;
  * one entity cannot have two live instances of the same flow.

They run on SQLite (see tests/conftest.py), so the JSON columns carry a
portable variant.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from app.models.workflow import WorkflowDefinition, WorkflowInstance, WorkflowTransition

WORKFLOW_CODE = "test.flow"



TENANT_ID = "tenant_a"


@pytest.fixture(autouse=True)
def _tenant_context():
    """Every tenant-scoped read and write needs a context (fail closed)."""
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

    set_tenant_context(
        TenantContext(tenant_id=TENANT_ID, user_id="u-1", role="admin")
    )
    yield
    clear_tenant_context()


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


async def _seed(session: AsyncSession) -> None:
    session.add(
        WorkflowDefinition(
            id=WORKFLOW_CODE,
            module_code="attendance_core",
            entity="test_entity",
            name="Test flow",
            initial_state="draft",
            version=1,
            is_active=True,
        )
    )
    session.add_all(
        [
            WorkflowTransition(
                workflow_code=WORKFLOW_CODE,
                from_state="draft",
                action="submit",
                to_state="submitted",
                label="Submit",
                required_capability="test:submit",
                order=0,
            ),
            WorkflowTransition(
                workflow_code=WORKFLOW_CODE,
                from_state="submitted",
                action="approve",
                to_state="approved",
                label="Approve",
                required_capability="test:approve",
                sla_hours=24,
                order=1,
            ),
            WorkflowTransition(
                workflow_code=WORKFLOW_CODE,
                from_state="submitted",
                action="reject",
                to_state="rejected",
                label="Reject",
                required_capability="test:approve",
                requires_comment=True,
                is_terminal=True,
                order=2,
            ),
        ]
    )
    await session.commit()


@pytest.mark.asyncio
async def test_start_creates_instance_in_initial_state(session):
    from app.core.workflow import WorkflowEngine

    await _seed(session)
    inst = await WorkflowEngine.start(
        workflow_code=WORKFLOW_CODE,
        entity_type="thing",
        entity_id="t-1",
        payload={"name": "aspirant"},
        created_by="u-1",
        session=session,
    )
    assert inst["state"] == "draft"
    assert inst["entity_id"] == "t-1"

    row = await session.get(WorkflowInstance, inst["id"])
    assert row is not None
    assert row.payload == {"name": "aspirant"}


@pytest.mark.asyncio
async def test_start_rejects_unknown_workflow(session):
    from app.core.workflow import WorkflowEngine, WorkflowNotFoundError

    with pytest.raises(WorkflowNotFoundError):
        await WorkflowEngine.start(
            workflow_code="no.such.flow",
            entity_type="thing",
            entity_id="t-1",
            session=session,
        )


@pytest.mark.asyncio
async def test_start_refuses_duplicate_instance_for_same_entity(session):
    from app.core.workflow import WorkflowEngine, WorkflowError

    await _seed(session)
    await WorkflowEngine.start(
        workflow_code=WORKFLOW_CODE,
        entity_type="thing",
        entity_id="t-1",
        session=session,
    )
    with pytest.raises(WorkflowError):
        await WorkflowEngine.start(
            workflow_code=WORKFLOW_CODE,
            entity_type="thing",
            entity_id="t-1",
            session=session,
        )


@pytest.mark.asyncio
async def test_act_moves_along_declared_transition(session):
    from app.core.workflow import WorkflowEngine

    await _seed(session)
    inst = await WorkflowEngine.start(
        workflow_code=WORKFLOW_CODE,
        entity_type="thing",
        entity_id="t-1",
        session=session,
    )
    result = await WorkflowEngine.act(
        instance_id=inst["id"],
        action="submit",
        actor_id="u-1",
        actor_capabilities=["test:submit"],
        session=session,
    )
    assert result["from_state"] == "draft"
    assert result["to_state"] == "submitted"
    assert result["state"] == "submitted"


@pytest.mark.asyncio
async def test_act_refuses_illegal_transition(session):
    from app.core.workflow import IllegalTransitionError, WorkflowEngine

    await _seed(session)
    inst = await WorkflowEngine.start(
        workflow_code=WORKFLOW_CODE,
        entity_type="thing",
        entity_id="t-1",
        session=session,
    )
    with pytest.raises(IllegalTransitionError):
        await WorkflowEngine.act(
            instance_id=inst["id"],
            action="approve",  # not legal from "draft"
            actor_id="u-1",
            actor_capabilities=["test:approve"],
            session=session,
        )


@pytest.mark.asyncio
async def test_act_refuses_without_capability(session):
    from app.core.workflow import CapabilityDeniedError, WorkflowEngine

    await _seed(session)
    inst = await WorkflowEngine.start(
        workflow_code=WORKFLOW_CODE,
        entity_type="thing",
        entity_id="t-1",
        session=session,
    )
    with pytest.raises(CapabilityDeniedError):
        await WorkflowEngine.act(
            instance_id=inst["id"],
            action="submit",
            actor_id="u-1",
            actor_capabilities=["something:else"],
            session=session,
        )


@pytest.mark.asyncio
async def test_terminal_state_accepts_nothing_further(session):
    from app.core.workflow import IllegalTransitionError, WorkflowEngine

    await _seed(session)
    inst = await WorkflowEngine.start(
        workflow_code=WORKFLOW_CODE,
        entity_type="thing",
        entity_id="t-1",
        session=session,
    )
    await WorkflowEngine.act(
        instance_id=inst["id"],
        action="submit",
        actor_id="u-1",
        actor_capabilities=["test:submit"],
        session=session,
    )
    await WorkflowEngine.act(
        instance_id=inst["id"],
        action="reject",
        actor_id="u-2",
        actor_capabilities=["test:approve"],
        comment="not eligible",
        session=session,
    )
    with pytest.raises(IllegalTransitionError):
        await WorkflowEngine.act(
            instance_id=inst["id"],
            action="approve",
            actor_id="u-2",
            actor_capabilities=["test:approve"],
            session=session,
        )


@pytest.mark.asyncio
async def test_comment_is_required_when_the_transition_says_so(session):
    from app.core.workflow import WorkflowEngine, WorkflowError

    await _seed(session)
    inst = await WorkflowEngine.start(
        workflow_code=WORKFLOW_CODE,
        entity_type="thing",
        entity_id="t-1",
        session=session,
    )
    await WorkflowEngine.act(
        instance_id=inst["id"],
        action="submit",
        actor_id="u-1",
        actor_capabilities=["test:submit"],
        session=session,
    )
    with pytest.raises(WorkflowError):
        await WorkflowEngine.act(
            instance_id=inst["id"],
            action="reject",
            actor_id="u-2",
            actor_capabilities=["test:approve"],
            comment="   ",
            session=session,
        )


@pytest.mark.asyncio
async def test_history_records_every_move(session):
    from app.core.workflow import WorkflowEngine

    await _seed(session)
    inst = await WorkflowEngine.start(
        workflow_code=WORKFLOW_CODE,
        entity_type="thing",
        entity_id="t-1",
        session=session,
    )
    await WorkflowEngine.act(
        instance_id=inst["id"],
        action="submit",
        actor_id="u-1",
        actor_capabilities=["test:submit"],
        session=session,
    )
    await WorkflowEngine.act(
        instance_id=inst["id"],
        action="approve",
        actor_id="u-2",
        actor_capabilities=["test:approve"],
        comment="looks good",
        session=session,
    )
    row = await session.get(WorkflowInstance, inst["id"])
    assert row is not None
    assert len(row.history) == 2
    assert row.history[0]["action"] == "submit"
    assert row.history[0]["from_state"] == "draft"
    assert row.history[1]["action"] == "approve"
    assert row.history[1]["to_state"] == "approved"
    assert row.history[1]["actor_id"] == "u-2"
    assert row.history[1]["comment"] == "looks good"


@pytest.mark.asyncio
async def test_sla_sets_due_date_and_terminal_clears_it(session):
    from app.core.workflow import WorkflowEngine

    await _seed(session)
    inst = await WorkflowEngine.start(
        workflow_code=WORKFLOW_CODE,
        entity_type="thing",
        entity_id="t-1",
        session=session,
    )
    # "submit" declares no SLA, so the step has no deadline.
    await WorkflowEngine.act(
        instance_id=inst["id"],
        action="submit",
        actor_id="u-1",
        actor_capabilities=["test:submit"],
        session=session,
    )
    row = await session.get(WorkflowInstance, inst["id"])
    assert row is not None
    assert row.due_at is None

    # "approve" declares a 24h SLA, so the next step carries a deadline.
    await WorkflowEngine.act(
        instance_id=inst["id"],
        action="approve",
        actor_id="u-2",
        actor_capabilities=["test:approve"],
        session=session,
    )
    row = await session.get(WorkflowInstance, inst["id"])
    assert row is not None
    assert row.due_at is not None  # approve carries a 24h SLA


@pytest.mark.asyncio
async def test_terminal_transition_closes_the_instance(session):
    from app.core.workflow import WorkflowEngine

    await _seed(session)
    inst = await WorkflowEngine.start(
        workflow_code=WORKFLOW_CODE,
        entity_type="thing",
        entity_id="t-1",
        session=session,
    )
    await WorkflowEngine.act(
        instance_id=inst["id"],
        action="submit",
        actor_id="u-1",
        actor_capabilities=["test:submit"],
        session=session,
    )
    result = await WorkflowEngine.act(
        instance_id=inst["id"],
        action="reject",
        actor_id="u-2",
        actor_capabilities=["test:approve"],
        comment="not eligible",
        session=session,
    )
    assert result["closed"] is True

    row = await session.get(WorkflowInstance, inst["id"])
    assert row is not None
    assert row.closed_at is not None
    assert row.decided_by == "u-2"
    assert row.decided_at is not None
    assert row.due_at is None  # a closed instance carries no deadline


@pytest.mark.asyncio
async def test_available_actions_reports_the_gate(session):
    from app.core.workflow import WorkflowEngine

    await _seed(session)
    inst = await WorkflowEngine.start(
        workflow_code=WORKFLOW_CODE,
        entity_type="thing",
        entity_id="t-1",
        session=session,
    )
    row = await session.get(WorkflowInstance, inst["id"])
    assert row is not None

    actions = await WorkflowEngine.available_actions(session, row, ["test:submit"])
    assert len(actions) == 1
    assert actions[0]["action"] == "submit"
    assert actions[0]["allowed"] is True

    actions = await WorkflowEngine.available_actions(session, row, ["test:other"])
    assert actions[0]["allowed"] is False


@pytest.mark.asyncio
async def test_context_patch_is_merged(session):
    from app.core.workflow import WorkflowEngine

    await _seed(session)
    inst = await WorkflowEngine.start(
        workflow_code=WORKFLOW_CODE,
        entity_type="thing",
        entity_id="t-1",
        context={"a": 1},
        session=session,
    )
    await WorkflowEngine.act(
        instance_id=inst["id"],
        action="submit",
        actor_id="u-1",
        actor_capabilities=["test:submit"],
        context_patch={"b": 2},
        session=session,
    )
    row = await session.get(WorkflowInstance, inst["id"])
    assert row is not None
    assert row.context == {"a": 1, "b": 2}

@pytest.mark.asyncio
async def test_generic_act_cannot_enrol_admission(session):
    """Enrol must go through /admissions/{id}/enrol, never the generic act route."""
    from app.core.workflow import IllegalTransitionError, WorkflowEngine

    session.add(
        WorkflowDefinition(
            id="admission.approval",
            module_code="admissions",
            entity="admission",
            name="Admission approval",
            initial_state="draft",
            version=1,
            is_active=True,
        )
    )
    session.add(
        WorkflowTransition(
            workflow_code="admission.approval",
            from_state="approved",
            action="enrol",
            to_state="student",
            required_capability="admission:enrol",
            order=0,
        )
    )
    await session.commit()

    inst = await WorkflowEngine.start(
        workflow_code="admission.approval",
        entity_type="admission",
        entity_id="a-1",
        session=session,
    )
    with pytest.raises(IllegalTransitionError, match="/admissions/"):
        await WorkflowEngine.act(
            instance_id=inst["id"],
            action="enrol",
            actor_id="u-1",
            actor_capabilities=["admission:enrol"],
            session=session,
        )
    current = await WorkflowEngine.get_instance(session, inst["id"])
    assert current.state == "draft"
