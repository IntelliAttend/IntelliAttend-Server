"""Workflow and document-series API.

The generic approval surface. Every approval-bearing feature in the platform
(admission, fee refund, promotion, withdrawal, transfer certificate) is
reachable through these endpoints, so a client renders one action bar
instead of one per feature.

Routes
------
POST   /api/v1/workflow/instances              start a flow
GET    /api/v1/workflow/instances/{id}         read one instance + available actions
POST   /api/v1/workflow/instances/{id}/act     apply an action
GET    /api/v1/workflow/entity/{type}/{id}     all instances for one entity
GET    /api/v1/workflow/inbox                  instances awaiting the caller
GET    /api/v1/workflow/definitions            seeded flows

POST   /api/v1/documents/series                create/inspect a numbering series
POST   /api/v1/documents/number                take the next number
GET    /api/v1/documents/series/{key}          read the counter
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.repository import scope_select
from app.core.workflow import (
    CapabilityDeniedError,
    IllegalTransitionError,
    WorkflowEngine,
    WorkflowError,
    WorkflowNotFoundError,
)
from app.services.roll_number_service import (
    RollSectionNotFoundError,
)
from app.services.roll_number_service import (
    suggest as _suggest_roll,
)
from app.services.system.document_series_service import (
    DocumentSeriesError,
    DocumentSeriesService,
    SeriesInactiveError,
    SeriesLockedError,
    SeriesNotFoundError,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/workflow", tags=["Workflow"])
documents_router = APIRouter(prefix="/api/v1/documents", tags=["Documents"])


# ── schemas ────────────────────────────────────────────────────────────
class WorkflowStartRequest(BaseModel):
    workflow_code: str = Field(..., min_length=3, max_length=80)
    entity_type: str = Field(..., min_length=2, max_length=60)
    entity_id: str = Field(..., min_length=1, max_length=80)
    payload: dict = Field(default_factory=dict)
    context: dict = Field(default_factory=dict)


class WorkflowActRequest(BaseModel):
    action: str = Field(..., min_length=2, max_length=40)
    comment: str | None = Field(None, max_length=2000)
    context_patch: dict | None = None
    fee_structure_id: str | None = Field(None, max_length=60)


class SeriesRequest(BaseModel):
    series_key: str = Field(..., min_length=2, max_length=60)
    scope_chain: str = Field("default", max_length=120)
    fiscal_key: str = Field("", max_length=20)
    prefix: str = Field("", max_length=20)
    suffix: str = Field("", max_length=20)
    padding: int = Field(6, ge=1, le=12)


class SeriesConfigureRequest(BaseModel):
    scope_chain: str = Field("default", max_length=120)
    fiscal_key: str = Field("", max_length=20)
    prefix: str | None = Field(None, max_length=20)
    suffix: str | None = Field(None, max_length=20)
    padding: int | None = Field(None, ge=1, le=12)
    next_value: int | None = Field(None, ge=1)


class NumberRequest(BaseModel):
    series_key: str = Field(..., min_length=2, max_length=60)
    scope_chain: str = Field("default", max_length=120)
    fiscal_key: str = Field("", max_length=20)
    prefix: str | None = Field(None, max_length=20)
    suffix: str | None = Field(None, max_length=20)
    padding: int | None = Field(None, ge=1, le=12)


# ── workflow ───────────────────────────────────────────────────────────
@router.post("/instances")
async def start_workflow(
    body: WorkflowStartRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.WORKFLOW_ACT])),
):
    try:
        return await WorkflowEngine.start(
            workflow_code=body.workflow_code,
            entity_type=body.entity_type,
            entity_id=body.entity_id,
            payload=body.payload,
            context=body.context,
            created_by=ctx.user_id,
        )
    except WorkflowNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WorkflowError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get("/instances/{instance_id}")
async def get_workflow(
    instance_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.WORKFLOW_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        instance = await WorkflowEngine.get_instance(session, instance_id)
        if instance is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Workflow instance not found"
            )
        actions = await WorkflowEngine.available_actions(session, instance, ctx.permissions)
        return {
            "id": instance.id,
            "workflow_code": instance.workflow_code,
            "entity_type": instance.entity_type,
            "entity_id": instance.entity_id,
            "state": instance.state,
            "payload": instance.payload,
            "context": instance.context,
            "history": instance.history,
            "created_by": instance.created_by,
            "created_at": instance.created_at,
            "due_at": instance.due_at,
            "closed_at": instance.closed_at,
            "available_actions": actions,
        }


@router.post("/instances/{instance_id}/act")
async def act_on_workflow(
    instance_id: str,
    body: WorkflowActRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.WORKFLOW_ACT])),
):
    try:
        return await WorkflowEngine.act(
            instance_id=instance_id,
            action=body.action,
            actor_id=ctx.user_id,
            actor_capabilities=ctx.permissions,
            comment=body.comment,
            context_patch=body.context_patch,
            fee_structure_id=body.fee_structure_id,
        )
    except WorkflowNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except CapabilityDeniedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except IllegalTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except WorkflowError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/entity/{entity_type}/{entity_id}")
async def workflows_for_entity(
    entity_type: str,
    entity_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.WORKFLOW_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        instances = await WorkflowEngine.list_for_entity(session, entity_type, entity_id)
        return [
            {
                "id": i.id,
                "workflow_code": i.workflow_code,
                "state": i.state,
                "created_at": i.created_at,
                "due_at": i.due_at,
                "closed_at": i.closed_at,
            }
            for i in instances
        ]


@router.get("/inbox")
async def workflow_inbox(
    state: str | None = Query(None),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.WORKFLOW_VIEW])),
):
    """Instances the caller can act on right now."""
    factory = get_session_factory()
    async with factory() as session:
        from sqlalchemy import select

        from app.models.workflow import WorkflowInstance

        stmt = scope_select(select(WorkflowInstance), WorkflowInstance)
        if state:
            stmt = stmt.where(WorkflowInstance.state == state)
        instances = list((await session.execute(stmt.limit(500))).scalars().all())

        out = []
        for inst in instances:
            actions = await WorkflowEngine.available_actions(session, inst, ctx.permissions)
            actionable = [a for a in actions if a["allowed"]]
            if not actionable:
                continue
            out.append(
                {
                    "id": inst.id,
                    "workflow_code": inst.workflow_code,
                    "entity_type": inst.entity_type,
                    "entity_id": inst.entity_id,
                    "state": inst.state,
                    "due_at": inst.due_at,
                    "actions": actionable,
                }
            )
        return out


@router.get("/definitions")
async def list_definitions(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.WORKFLOW_VIEW])),
):
    from sqlalchemy import select

    from app.models.workflow import WorkflowDefinition

    factory = get_session_factory()
    async with factory() as session:
        rows = (
            (
                await session.execute(
                    scope_select(select(WorkflowDefinition), WorkflowDefinition)
                    .where(WorkflowDefinition.is_active.is_(True))
                    .order_by(WorkflowDefinition.entity, WorkflowDefinition.name)
                )
            )
            .scalars()
            .all()
        )
        return [
            {
                "code": d.id,
                "module_code": d.module_code,
                "entity": d.entity,
                "name": d.name,
                "description": d.description,
                "initial_state": d.initial_state,
                "version": d.version,
            }
            for d in rows
        ]


# ── document series ────────────────────────────────────────────────────
@documents_router.post("/series")
async def ensure_series(
    body: SeriesRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.WORKFLOW_ADMIN])),
):
    row = await DocumentSeriesService.ensure_series(
        series_key=body.series_key,
        scope_chain=body.scope_chain,
        fiscal_key=body.fiscal_key,
        prefix=body.prefix,
        suffix=body.suffix,
        padding=body.padding,
    )
    return {
        "id": row.id,
        "series_key": row.series_key,
        "scope_chain": row.scope_chain,
        "fiscal_key": row.fiscal_key,
        "prefix": row.prefix,
        "suffix": row.suffix,
        "padding": row.padding,
        "next_value": row.next_value,
    }


@documents_router.post("/number")
async def take_number(
    body: NumberRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.WORKFLOW_ACT])),
):
    try:
        return await DocumentSeriesService.allocate(
            series_key=body.series_key,
            scope_chain=body.scope_chain,
            fiscal_key=body.fiscal_key,
            prefix=body.prefix,
            suffix=body.suffix,
            padding=body.padding,
        )
    except SeriesNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except SeriesInactiveError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except DocumentSeriesError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@documents_router.get("/series/{series_key}")
async def read_series(
    series_key: str,
    scope_chain: str = Query("default"),
    fiscal_key: str = Query(""),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.WORKFLOW_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        state = await DocumentSeriesService.current_state(
            session, series_key, scope_chain, fiscal_key
        )
        if state is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="No such series"
            )
        return state


@documents_router.post("/series/{series_key}/configure")
async def configure_series(
    series_key: str,
    body: SeriesConfigureRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.WORKFLOW_ADMIN])),
):
    """Administer a numbering series: format + starting number.

    Format locks once the series has issued a number; the next number may
    only be raised (legacy-register continuation). See
    DocumentSeriesService.configure_series for the guarded rules.
    """
    factory = get_session_factory()
    async with factory() as session:
        try:
            state = await DocumentSeriesService.configure_series(
                session,
                series_key=series_key,
                scope_chain=body.scope_chain,
                fiscal_key=body.fiscal_key,
                prefix=body.prefix,
                suffix=body.suffix,
                padding=body.padding,
                next_value=body.next_value,
            )
        except SeriesLockedError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except DocumentSeriesError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        await session.commit()
        return state


@documents_router.get("/roll/suggest")
async def suggest_roll(
    section_id: str = Query(..., min_length=1, max_length=50),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.WORKFLOW_VIEW])),
):
    """Propose the next roll number for a section — read-only, human confirms.

    The section id is resolved tenant-scoped in the service; a section from
    another institution is indistinguishable from a missing one here.
    """
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await _suggest_roll(session, section_id)
        except RollSectionNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
