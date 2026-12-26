"""Exam preferences and section metadata — the Phase A contracts.

Preferences are tenant choices stored in the typed settings registry. The tests
pin the two things that matter: an invalid value is refused rather than
silently repaired, and every read after a write sees a detached copy (one
caller cannot mutate another's defaults).
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.authorization import AuthContext
from app.core.settings import InvalidSettingValueError, set_setting
from app.models.base import Base
from app.models.institution import Institution
from app.models.tenant_audit import TenantAuditEvent
from app.modules.exam_management import preferences
from app.modules.exam_management.errors import ExamValidationError
from app.modules.exam_management.schemas import DraftSectionIn

TENANT_ID = "tenant_a"


def make_ctx() -> AuthContext:
    return AuthContext(
        uid="u-admin",
        user_id="u-admin",
        email="admin@example.com",
        name="Admin",
        role="admin",
        institution_id=TENANT_ID,
        permissions=[],
    )


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import (
        TenantContext,
        clear_tenant_context,
        set_tenant_context,
    )

    set_tenant_context(TenantContext(tenant_id=TENANT_ID, user_id="u-admin", role="admin"))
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
        s.add(Institution(id=TENANT_ID, name="Test School", code="TST", slug="test-school"))
        await s.commit()
        yield s
    await engine.dispose()


async def test_defaults_are_returned_for_unset_preferences(session):
    out = await preferences.get_preferences(session, ctx=make_ctx())
    assert out["audiences"] == ["school", "college"]
    assert "primary" in out["levels"]
    assert out["default_audience"] == ""
    assert out["default_level"] == ""
    assert out["field_schema"] == {}
    assert out["hidden_question_types"] == []
    assert out["design_blocks"] == {}


async def test_invalid_values_are_refused_not_repaired(session):
    with pytest.raises(ExamValidationError) as exc:
        await preferences.update_preferences(
            session, ctx=make_ctx(), values={"default_audience": "university"}
        )
    assert exc.value.code == "INVALID_PREFERENCE"

    with pytest.raises(ExamValidationError):
        await preferences.update_preferences(
            session, ctx=make_ctx(), values={"hidden_question_types": ["not a slug!"]}
        )


async def test_update_persists_and_audits(session):
    out = await preferences.update_preferences(
        session,
        ctx=make_ctx(),
        values={
            "default_audience": "college",
            "default_level": "engineering",
            "hidden_question_types": ["mcq", "mcq"],
            "field_schema": {"college": {"semester": {"visible": True, "required": True}}},
        },
    )
    assert out["default_audience"] == "college"
    assert out["default_level"] == "engineering"
    # Duplicates are dropped by the validator.
    assert out["hidden_question_types"] == ["mcq"]
    assert out["field_schema"]["college"]["semester"]["required"] is True

    audit = (
        await session.execute(
            select(TenantAuditEvent).where(
                TenantAuditEvent.action == "EXAM_PREFERENCES_UPDATED"
            )
        )
    ).scalars().all()
    assert len(audit) == 1
    assert set(audit[0].detail["fields"]) == {
        "default_audience",
        "default_level",
        "hidden_question_types",
        "field_schema",
    }


async def test_json_defaults_are_detached_copies(session):
    first = await preferences.get_preferences(session, ctx=make_ctx())
    first["field_schema"]["college"] = {"leak": {"visible": True}}
    first["design_blocks"]["leak"] = {"name": "Leak", "payload": {}}

    second = await preferences.get_preferences(session, ctx=make_ctx())
    assert second["field_schema"] == {}
    assert second["design_blocks"] == {}


async def test_design_blocks_create_update_and_delete(session):
    ctx = make_ctx()
    block = await preferences.save_design_block(
        session,
        ctx=ctx,
        block_id="letterhead-minimal",
        name="Minimal letterhead",
        category="header",
        payload={"header": {"height": 24}},
    )
    assert block["name"] == "Minimal letterhead"

    updated = await preferences.save_design_block(
        session,
        ctx=ctx,
        block_id="letterhead-minimal",
        name="Minimal letterhead v2",
        category=None,
        payload={"header": {"height": 20}},
    )
    assert updated["name"] == "Minimal letterhead v2"
    assert "category" not in updated

    out = await preferences.get_preferences(session, ctx=ctx)
    assert out["design_blocks"]["letterhead-minimal"]["payload"]["header"]["height"] == 20

    deleted = await preferences.delete_design_block(
        session, ctx=ctx, block_id="letterhead-minimal"
    )
    assert deleted == {"id": "letterhead-minimal", "deleted": True}
    again = await preferences.delete_design_block(
        session, ctx=ctx, block_id="letterhead-minimal"
    )
    assert again["deleted"] is False


async def test_json_setting_rejects_oversized_payloads(session):
    huge = {"x": "a" * (256 * 1024)}
    with pytest.raises(InvalidSettingValueError):
        await set_setting("exam.field_schema", huge, session=session)


def test_section_metadata_validates_attempt_policy():
    with pytest.raises(ValueError):
        DraftSectionIn(
            title="Section A",
            metadata_json={"attempt": {"answer_count": 8, "total_count": 5}},
        )

    parsed = DraftSectionIn(
        title="Section A",
        metadata_json={
            "attempt": {"enabled": True, "answer_count": 5, "total_count": 7},
            "marks": {"total": 25, "formula": "5x5=25", "alignment": "right"},
        },
    )
    assert parsed.metadata_json["attempt"]["answer_count"] == 5

    # Unknown keys survive so a newer client is not rewritten by an old server.
    parsed = DraftSectionIn(title="Section B", metadata_json={"future": {"keep": True}})
    assert parsed.metadata_json == {"future": {"keep": True}}


async def test_design_blocks_never_leak_across_tenants(session, monkeypatch):
    from app.core.tenancy.context import (
        TenantContext,
        clear_tenant_context,
        set_tenant_context,
    )

    monkeypatch.setattr(preferences, "_MAX_BLOCKS", 2)
    session.add(Institution(id="tenant_b", name="Other School", code="OTH", slug="other-school"))
    await session.commit()

    ctx_a = make_ctx()
    await preferences.save_design_block(
        session,
        ctx=ctx_a,
        block_id="alpha",
        name="Tenant A block",
        category="header",
        payload={"rows": [{"left": "A"}]},
    )

    ctx_b = AuthContext(
        uid="u-b",
        user_id="u-b",
        email="b@example.com",
        name="B",
        role="admin",
        institution_id="tenant_b",
        permissions=[],
    )
    set_tenant_context(TenantContext(tenant_id="tenant_b", user_id="u-b", role="admin"))
    try:
        out_b = await preferences.get_preferences(session, ctx=ctx_b)
        assert out_b["design_blocks"] == {}
        # Tenant B can reuse the same block id without touching tenant A.
        await preferences.save_design_block(
            session,
            ctx=ctx_b,
            block_id="alpha",
            name="Tenant B block",
            category="header",
            payload={"rows": [{"left": "B"}]},
        )
        b_blocks = (await preferences.get_preferences(session, ctx=ctx_b))["design_blocks"]
        assert b_blocks["alpha"]["name"] == "Tenant B block"
    finally:
        clear_tenant_context()

    # Back in tenant A the original block is unchanged.
    set_tenant_context(TenantContext(tenant_id=TENANT_ID, user_id="u-admin", role="admin"))
    try:
        a_blocks = (await preferences.get_preferences(session, ctx=ctx_a))["design_blocks"]
        assert a_blocks["alpha"]["name"] == "Tenant A block"
    finally:
        clear_tenant_context()


async def test_design_block_limit_is_enforced(session, monkeypatch):
    monkeypatch.setattr(preferences, "_MAX_BLOCKS", 2)
    ctx = make_ctx()
    for index in range(2):
        await preferences.save_design_block(
            session,
            ctx=ctx,
            block_id=f"block-{index}",
            name=f"Block {index}",
            category="header",
            payload={"rows": [{"left": str(index)}]},
        )
    with pytest.raises(ExamValidationError) as exc:
        await preferences.save_design_block(
            session,
            ctx=ctx,
            block_id="block-overflow",
            name="Overflow",
            category="header",
            payload={"rows": []},
        )
    assert exc.value.code == "TOO_MANY_DESIGN_BLOCKS"
