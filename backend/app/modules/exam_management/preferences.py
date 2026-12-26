"""Institution-level examination preferences.

The designer adapts to very different institutions: a pre-primary school does
not print CO/BTL columns, an engineering college does, and a university may
hide question kinds it never uses. These are tenant choices, not code paths,
so they live in the typed settings registry (``app.core.settings``) rather than
in their own table.

Everything here is tenant-scoped by the request's tenant context: the
``institution`` setting scope resolves through ``scope_select``, and the audit
record carries the institution explicitly.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import AuthContext
from app.core.settings import (
    EXAM_AUDIENCES,
    EXAM_LEVELS,
    InvalidSettingValueError,
    UnknownSettingError,
    get_setting,
    set_setting,
)
from app.core.tenancy.audit import record_tenant_audit
from app.modules.exam_management.errors import ExamValidationError

#: API field name → registered setting key.
PREFERENCE_FIELDS: dict[str, str] = {
    "default_audience": "exam.default_audience",
    "default_level": "exam.default_level",
    "field_schema": "exam.field_schema",
    "hidden_question_types": "exam.hidden_question_types",
}

DESIGN_BLOCKS_KEY = "exam.design_blocks"
_MAX_BLOCKS = 100


def _empty_blocks() -> dict[str, Any]:
    return {"version": 1, "blocks": {}}


async def _read_blocks(session: AsyncSession) -> dict[str, Any]:
    value = await get_setting(DESIGN_BLOCKS_KEY, session=session)
    if not isinstance(value, dict):
        return _empty_blocks()
    blocks = value.get("blocks")
    try:
        version = int(value.get("version") or 1)
    except (TypeError, ValueError):
        version = 1
    return {
        "version": version,
        "blocks": dict(blocks) if isinstance(blocks, dict) else {},
    }


async def get_preferences(
    session: AsyncSession, *, ctx: AuthContext
) -> dict[str, Any]:
    """Resolve every preference, with registry defaults for unset keys."""
    out: dict[str, Any] = {
        "audiences": list(EXAM_AUDIENCES),
        "levels": list(EXAM_LEVELS),
    }
    for field, key in PREFERENCE_FIELDS.items():
        out[field] = await get_setting(key, session=session)
    out["design_blocks"] = (await _read_blocks(session))["blocks"]
    return out


async def update_preferences(
    session: AsyncSession,
    *,
    ctx: AuthContext,
    values: dict[str, Any],
) -> dict[str, Any]:
    """Write the supplied preference fields and audit the change once."""
    changed: list[str] = []
    for field, value in values.items():
        key = PREFERENCE_FIELDS.get(field)
        if key is None or value is None:
            continue
        try:
            await set_setting(
                key,
                value,
                scope_type="institution",
                actor_id=ctx.user_id,
                session=session,
            )
        except (InvalidSettingValueError, UnknownSettingError) as exc:
            raise ExamValidationError("INVALID_PREFERENCE", str(exc)) from exc
        changed.append(field)

    if changed:
        await record_tenant_audit(
            session,
            institution_id=ctx.institution_id or "",
            actor_id=ctx.user_id,
            action="EXAM_PREFERENCES_UPDATED",
            detail={"fields": sorted(changed)},
        )
    await session.commit()
    return await get_preferences(session, ctx=ctx)


async def save_design_block(
    session: AsyncSession,
    *,
    ctx: AuthContext,
    block_id: str,
    name: str,
    category: str | None,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Create or replace one reusable design block (idempotent by id)."""
    current = await _read_blocks(session)
    blocks = current["blocks"]
    if block_id not in blocks and len(blocks) >= _MAX_BLOCKS:
        raise ExamValidationError(
            "TOO_MANY_DESIGN_BLOCKS",
            f"An institution may store at most {_MAX_BLOCKS} design blocks",
        )
    block = {"name": name, "payload": payload}
    if category:
        block["category"] = category
    blocks[block_id] = block
    try:
        await set_setting(
            DESIGN_BLOCKS_KEY,
            {"version": current["version"], "blocks": blocks},
            scope_type="institution",
            actor_id=ctx.user_id,
            session=session,
        )
    except InvalidSettingValueError as exc:
        raise ExamValidationError("INVALID_DESIGN_BLOCK", str(exc)) from exc
    await record_tenant_audit(
        session,
        institution_id=ctx.institution_id or "",
        actor_id=ctx.user_id,
        action="EXAM_DESIGN_BLOCK_SAVED",
        target_id=block_id,
        detail={"category": category or ""},
    )
    await session.commit()
    return block


async def delete_design_block(
    session: AsyncSession, *, ctx: AuthContext, block_id: str
) -> dict[str, Any]:
    """Remove a block. Deleting an absent block is a no-op, not an error."""
    current = await _read_blocks(session)
    blocks = current["blocks"]
    if block_id not in blocks:
        return {"id": block_id, "deleted": False}
    del blocks[block_id]
    try:
        await set_setting(
            DESIGN_BLOCKS_KEY,
            {"version": current["version"], "blocks": blocks},
            scope_type="institution",
            actor_id=ctx.user_id,
            session=session,
        )
    except InvalidSettingValueError as exc:
        raise ExamValidationError("INVALID_DESIGN_BLOCK", str(exc)) from exc
    await record_tenant_audit(
        session,
        institution_id=ctx.institution_id or "",
        actor_id=ctx.user_id,
        action="EXAM_DESIGN_BLOCK_DELETED",
        target_id=block_id,
    )
    await session.commit()
    return {"id": block_id, "deleted": True}
