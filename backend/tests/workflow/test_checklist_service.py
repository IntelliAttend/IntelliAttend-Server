"""ChecklistService contract tests.

The checklist is the gate that stops a student leaving while books are still
out. These tests pin that behaviour:

  * opening a checklist materialises the template's items;
  * re-opening the same subject returns the same instance;
  * an item moves to done/waived/not_applicable and records who and when;
  * closing is refused while a required item is outstanding;
  * closing succeeds when everything required is finished.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from app.services.checklist_service import (
    ChecklistItemError,
    ChecklistNotFoundError,
    ChecklistService,
)

TENANT_ID = "tenant_a"

TEMPLATE_ITEMS = [
    {"key": "books", "label": "Books issued", "required": True},
    {"key": "uniform", "label": "Uniform", "required": True},
    {"key": "id_card", "label": "ID card", "required": False},
]


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

    set_tenant_context(TenantContext(tenant_id=TENANT_ID, user_id="u-1", role="admin"))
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


async def _template(session: AsyncSession, code: str = "admission.issue") -> None:
    await ChecklistService.upsert_template(
        code=code,
        name="Admission issue checklist",
        family="issue",
        items=TEMPLATE_ITEMS,
        session=session,
    )


@pytest.mark.asyncio
async def test_open_materialises_the_template_items(session):
    await _template(session)
    result = await ChecklistService.open(
        template_code="admission.issue",
        subject_type="admission",
        subject_id="a-1",
        created_by="u-1",
        session=session,
    )
    assert len(result["items"]) == 3
    keys = {i["item_key"] for i in result["items"]}
    assert keys == {"books", "uniform", "id_card"}
    assert all(i["status"] == "pending" for i in result["items"])


@pytest.mark.asyncio
async def test_open_is_idempotent_for_the_same_subject(session):
    await _template(session)
    first = await ChecklistService.open(
        template_code="admission.issue",
        subject_type="admission",
        subject_id="a-1",
        session=session,
    )
    second = await ChecklistService.open(
        template_code="admission.issue",
        subject_type="admission",
        subject_id="a-1",
        session=session,
    )
    assert first["id"] == second["id"]


@pytest.mark.asyncio
async def test_open_unknown_template_is_an_error(session):
    with pytest.raises(ChecklistNotFoundError):
        await ChecklistService.open(
            template_code="no.such.template",
            subject_type="admission",
            subject_id="a-1",
            session=session,
        )


@pytest.mark.asyncio
async def test_completing_an_item_records_actor_and_time(session):
    await _template(session)
    inst = await ChecklistService.open(
        template_code="admission.issue",
        subject_type="admission",
        subject_id="a-1",
        session=session,
    )
    done = await ChecklistService.complete_item(
        instance_id=inst["id"],
        item_key="books",
        status="done",
        actor_id="u-2",
        remark="issued at the desk",
        session=session,
    )
    assert done["status"] == "done"
    assert done["remark"] == "issued at the desk"
    assert done["completed_at"] is not None


@pytest.mark.asyncio
async def test_an_item_cannot_take_an_intermediate_status(session):
    await _template(session)
    inst = await ChecklistService.open(
        template_code="admission.issue",
        subject_type="admission",
        subject_id="a-1",
        session=session,
    )
    with pytest.raises(ChecklistItemError):
        await ChecklistService.complete_item(
            instance_id=inst["id"],
            item_key="books",
            status="half_done",
            session=session,
        )


@pytest.mark.asyncio
async def test_closing_is_refused_while_a_required_item_is_open(session):
    await _template(session)
    inst = await ChecklistService.open(
        template_code="admission.issue",
        subject_type="admission",
        subject_id="a-1",
        session=session,
    )
    await ChecklistService.complete_item(
        instance_id=inst["id"], item_key="books", status="done", session=session
    )
    with pytest.raises(ChecklistItemError) as exc:
        await ChecklistService.close(instance_id=inst["id"], session=session)
    assert "uniform" in str(exc.value)


@pytest.mark.asyncio
async def test_closing_succeeds_when_required_items_are_done(session):
    await _template(session)
    inst = await ChecklistService.open(
        template_code="admission.issue",
        subject_type="admission",
        subject_id="a-1",
        session=session,
    )
    await ChecklistService.complete_item(
        instance_id=inst["id"], item_key="books", status="done", session=session
    )
    await ChecklistService.complete_item(
        instance_id=inst["id"], item_key="uniform", status="waived", session=session
    )
    result = await ChecklistService.close(instance_id=inst["id"], actor_id="u-1", session=session)
    assert result["status"] == "closed"


@pytest.mark.asyncio
async def test_an_optional_item_may_stay_open(session):
    await _template(session)
    inst = await ChecklistService.open(
        template_code="admission.issue",
        subject_type="admission",
        subject_id="a-1",
        session=session,
    )
    await ChecklistService.complete_item(
        instance_id=inst["id"], item_key="books", status="done", session=session
    )
    await ChecklistService.complete_item(
        instance_id=inst["id"], item_key="uniform", status="done", session=session
    )
    result = await ChecklistService.close(instance_id=inst["id"], session=session)
    assert result["status"] == "closed"


@pytest.mark.asyncio
async def test_a_closed_checklist_refuses_more_item_work(session):
    await _template(session)
    inst = await ChecklistService.open(
        template_code="admission.issue",
        subject_type="admission",
        subject_id="a-1",
        session=session,
    )
    for key in ("books", "uniform"):
        await ChecklistService.complete_item(
            instance_id=inst["id"], item_key=key, status="done", session=session
        )
    await ChecklistService.close(instance_id=inst["id"], session=session)

    with pytest.raises(ChecklistItemError):
        await ChecklistService.complete_item(
            instance_id=inst["id"], item_key="id_card", status="done", session=session
        )


@pytest.mark.asyncio
async def test_progress_counts_the_outstanding_required_items(session):
    await _template(session)
    inst = await ChecklistService.open(
        template_code="admission.issue",
        subject_type="admission",
        subject_id="a-1",
        session=session,
    )
    await ChecklistService.complete_item(
        instance_id=inst["id"], item_key="books", status="done", session=session
    )
    progress = await ChecklistService.progress(session, inst["id"])
    assert progress["total"] == 3
    assert progress["done"] == 1
    assert progress["required_outstanding"] == 1
    assert progress["complete"] is False


@pytest.mark.asyncio
async def test_collect_and_issue_families_are_separate_templates(session):
    await _template(session, code="admission.issue")
    await ChecklistService.upsert_template(
        code="admission.collect",
        name="Admission collect checklist",
        family="collect",
        items=[{"key": "fees", "label": "Fees", "required": True}],
        session=session,
    )
    issue = await ChecklistService.open(
        template_code="admission.issue",
        subject_type="admission",
        subject_id="a-1",
        session=session,
    )
    collect = await ChecklistService.open(
        template_code="admission.collect",
        subject_type="admission",
        subject_id="a-1",
        session=session,
    )
    assert issue["id"] != collect["id"]
    assert issue["family"] == "issue"
    assert collect["family"] == "collect"
