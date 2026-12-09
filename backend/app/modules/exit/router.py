"""Exit API - request to leave, clear the gates, issue the documents.

  POST /api/v1/exits                     raise an exit request
  GET  /api/v1/exits                     list exit requests
  GET  /api/v1/exits/{id}                read one, with its clearances
  POST /api/v1/exits/{id}/clear-dues     clear the dues gate (from the ledger)
  POST /api/v1/exits/{id}/clearances     record a clearance the school confirms
  POST /api/v1/exits/{id}/act            submit | clear_dues | approve | reject | cancel
  POST /api/v1/exits/{id}/issue          issue the documents, if every gate is clear
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.modules.exit.schemas import (
    ClearanceSetRequest,
    ExitActRequest,
    ExitIssueRequest,
    ExitRequestCreate,
)
from app.services.exit_service import (
    ClearanceError,
    ExitError,
    ExitNotFoundError,
    ExitService,
    ExitStateError,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/exits", tags=["Exit"])


def _fail(exc: Exception) -> HTTPException:
    if isinstance(exc, ExitNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ExitStateError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, ClearanceError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("")
async def create_exit(
    body: ExitRequestCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.TC_SUBMIT])),
):
    try:
        result = await ExitService.request_exit(
            student_id=body.student_id,
            reason=body.reason,
            destination=body.destination,
            last_day=body.last_day,
            requested_by=ctx.user_id,
        )
        from app.services.storage.artifact_binding import bind_attachments
        from app.services.storage.artifact_service import ArtifactServiceError

        try:
            await bind_attachments(
                entity_type="exit_document",
                entity_id=result["id"],
                artifact_ids=body.attachment_ids,
                actor_id=ctx.user_id,
            )
        except ArtifactServiceError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail={"error_code": exc.code, "message": exc.message},
            ) from exc
        return result
    except ExitError as exc:
        raise _fail(exc) from exc


@router.get("")
async def list_exits(
    status_filter: str | None = Query(None, alias="status", max_length=40),
    limit: int = Query(100, ge=1, le=500),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.TC_SUBMIT])),
):
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await ExitService.list_exits(session, status=status_filter, limit=limit)}


@router.get("/{exit_request_id}")
async def get_exit(
    exit_request_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.TC_SUBMIT])),
):
    factory = get_session_factory()
    async with factory() as session:
        out = await ExitService.get(session, exit_request_id)
    if out is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exit request not found")
    return out


@router.post("/{exit_request_id}/clear-dues")
async def clear_dues(
    exit_request_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.TC_CLEAR])),
):
    try:
        return await ExitService.clear_dues(exit_request_id, actor_id=ctx.user_id)
    except ExitError as exc:
        raise _fail(exc) from exc


@router.post("/{exit_request_id}/clearances")
async def set_clearance(
    exit_request_id: str,
    body: ClearanceSetRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.TC_CLEAR])),
):
    try:
        return await ExitService.set_clearance(
            exit_request_id,
            body.kind,
            cleared=body.cleared,
            detail=body.detail,
            actor_id=ctx.user_id,
        )
    except ExitError as exc:
        raise _fail(exc) from exc


@router.post("/{exit_request_id}/act")
async def act_on_exit(
    exit_request_id: str,
    body: ExitActRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.TC_APPROVE])),
):
    try:
        return await ExitService.act(
            exit_request_id,
            body.action,
            actor_id=ctx.user_id,
            actor_capabilities=ctx.permissions,
            comment=body.comment,
        )
    except ExitError as exc:
        raise _fail(exc) from exc


@router.post("/{exit_request_id}/issue")
async def issue_exit(
    exit_request_id: str,
    body: ExitIssueRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.TC_ISSUE])),
):
    try:
        return await ExitService.issue(
            exit_request_id,
            kinds=body.kinds,
            actor_id=ctx.user_id,
            actor_capabilities=ctx.permissions,
        )
    except ExitError as exc:
        raise _fail(exc) from exc
