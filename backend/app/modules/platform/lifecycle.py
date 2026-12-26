"""The tenant lifecycle API.

Every route here is platform-level: it operates **on** a tenant, so the
caller is the platform operator (`super_admin`), not the school.

    GET  /api/v1/platform/lifecycle/machine
        the state machine as data — states, legal moves, readiness steps

    GET  /api/v1/platform/institutions/{id}/lifecycle
        one tenant's state, its legal moves, and its readiness verdict

    GET  /api/v1/platform/institutions/{id}/lifecycle/readiness
        the readiness gate on its own

    GET  /api/v1/platform/institutions/{id}/lifecycle/exit-gate
        whether the tenant may be archived yet

    POST /api/v1/platform/institutions/{id}/lifecycle/archetype
        choose the archetype preset

    POST /api/v1/platform/institutions/{id}/lifecycle/transition
        make one legal move

    POST /api/v1/platform/institutions/{id}/lifecycle/export
        produce the exit manifest

The transition route is the only way a tenant's status changes. It
refuses an undeclared move with 409, refuses a move whose gate has not
passed with 409 and an explanation, and refuses a move that needs a reason
without one with 400. It never guesses.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.tenant_lifecycle import IllegalTransitionError, UnknownStateError
from app.modules.platform import service
from app.services.tenant_lifecycle_service import (
    ExitGateError,
    LifecycleServiceError,
    ReadinessNotMetError,
    TenantNotFoundError,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Platform", "Lifecycle"])


class TransitionRequest(BaseModel):
    action: str = Field(
        ...,
        min_length=2,
        max_length=60,
        description="The move: begin_configuration, begin_validation, activate, ...",
    )
    reason: str | None = Field(None, max_length=2000)


class ArchetypeRequest(BaseModel):
    archetype: str = Field(
        ...,
        min_length=2,
        max_length=40,
        description="k12_school | engineering_college | university | coaching_center",
    )


def _fail(exc: Exception) -> HTTPException:
    """Map a service failure onto an HTTP status.

    The mapping is deliberate:

    - a missing tenant is 404;
    - an undeclared move, an unmet gate, a missing reason are all 409 —
      the request was well-formed, but the tenant is not in a state that
      permits it;
    - anything else is 400.
    """
    if isinstance(exc, TenantNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, (IllegalTransitionError, ReadinessNotMetError, ExitGateError)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, UnknownStateError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error_code": "UNKNOWN_LIFECYCLE_STATE", "message": str(exc)},
        )
    if isinstance(exc, LifecycleServiceError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("/api/v1/platform/lifecycle/machine")
async def machine(ctx: AuthContext = Depends(authorize(platform_admin=True))):
    """The state machine as data."""
    service.require_super_admin(ctx)
    from app.services.tenant_lifecycle_service import machine as _machine

    return _machine()


@router.get("/api/v1/platform/institutions/{institution_id}/lifecycle")
async def lifecycle(
    institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))
) -> dict[str, Any]:
    """One tenant's lifecycle: state, legal moves, readiness."""
    service.require_super_admin(ctx)
    from app.services.tenant_lifecycle_service import status_report

    factory = get_session_factory()
    async with factory() as session:
        try:
            return await status_report(session, institution_id)
        except (TenantNotFoundError, UnknownStateError) as exc:
            raise _fail(exc) from exc


@router.get("/api/v1/platform/institutions/{institution_id}/lifecycle/readiness")
async def readiness(
    institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))
) -> dict[str, Any]:
    """The readiness gate on its own."""
    service.require_super_admin(ctx)
    from app.services.tenant_lifecycle_service import readiness as _readiness

    factory = get_session_factory()
    async with factory() as session:
        try:
            gate = await _readiness(session, institution_id)
        except TenantNotFoundError as exc:
            raise _fail(exc) from exc
        return gate.as_dict()


@router.get("/api/v1/platform/institutions/{institution_id}/lifecycle/exit-gate")
async def exit_gate(
    institution_id: str, ctx: AuthContext = Depends(authorize(platform_admin=True))
) -> dict[str, Any]:
    """Whether the tenant may be archived yet."""
    service.require_super_admin(ctx)
    from app.services.tenant_lifecycle_service import exit_gate as _exit_gate

    factory = get_session_factory()
    async with factory() as session:
        try:
            return await _exit_gate(session, institution_id)
        except TenantNotFoundError as exc:
            raise _fail(exc) from exc


@router.post("/api/v1/platform/institutions/{institution_id}/lifecycle/archetype")
async def set_archetype(
    institution_id: str,
    body: ArchetypeRequest,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
) -> dict[str, Any]:
    """Choose the tenant's archetype preset."""
    service.require_super_admin(ctx)
    from app.services.tenant_lifecycle_service import set_archetype as _set

    factory = get_session_factory()
    async with factory() as session:
        try:
            out = await _set(
                session,
                institution_id=institution_id,
                archetype=body.archetype,
                actor_id=ctx.user_id,
                actor_email=getattr(ctx, "email", None),
            )
            await session.commit()
        except (TenantNotFoundError, LifecycleServiceError) as exc:
            raise _fail(exc) from exc
    return out


@router.post("/api/v1/platform/institutions/{institution_id}/lifecycle/transition")
async def transition(
    institution_id: str,
    body: TransitionRequest,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
) -> dict[str, Any]:
    """Make one legal move.

    The only route in the product that changes a tenant's status.
    """
    service.require_super_admin(ctx)
    from app.services.tenant_lifecycle_service import transition as _transition

    factory = get_session_factory()
    async with factory() as session:
        try:
            out = await _transition(
                session,
                institution_id=institution_id,
                action=body.action,
                actor_id=ctx.user_id,
                actor_email=getattr(ctx, "email", None),
                reason=body.reason,
            )
            await session.commit()
        except (
            TenantNotFoundError,
            UnknownStateError,
            IllegalTransitionError,
            ReadinessNotMetError,
            ExitGateError,
            LifecycleServiceError,
        ) as exc:
            await session.rollback()
            raise _fail(exc) from exc
    return dict(out)


@router.post("/api/v1/platform/institutions/{institution_id}/lifecycle/export")
async def export(
    institution_id: str,
    ctx: AuthContext = Depends(authorize(platform_admin=True)),
) -> StreamingResponse:
    """Stream the full, RLS-scoped tenant export as a ZIP archive.

    Reads happen inside a tenant-scoped session with the platform bypass
    explicitly off. The ``TENANT_EXPORTED`` audit is written afterwards, still
    in the platform context and in the same transaction, so Edge Case #2's
    commit guard is satisfied without weakening the RLS read.
    """
    service.require_super_admin(ctx)
    from app.core.tenancy.context import tenant_scope
    from app.modules.platform.service import record_audit
    from app.services.tenant_export_service import (
        TenantExportError,
        build_export_bundle,
    )

    factory = get_session_factory()
    try:
        # A fresh read session inside tenant_scope: after_begin sets the
        # tenant variable through the one authorized hook, and the export
        # explicitly clears the platform bypass before reading any row.
        with tenant_scope(institution_id, role="super_admin", status="active"):
            async with factory() as read_session:
                bundle = await build_export_bundle(read_session, institution_id)

        # Audit in the platform context, in its own transaction. The read
        # transaction is over, so current_platform='false' cannot affect it.
        async with factory() as session:
            await record_audit(
                session,
                actor_id=ctx.user_id,
                actor_email=getattr(ctx, "email", None),
                institution_id=institution_id,
                action="TENANT_EXPORTED",
                detail={
                    "total_rows": bundle.manifest["total_rows"],
                    "tables": len(bundle.manifest["tables"]),
                    "generated_at": bundle.manifest["generated_at"],
                    "manifest_sha256": bundle.manifest_sha256,
                },
            )
            await session.commit()
    except (TenantNotFoundError, TenantExportError) as exc:
        raise _fail(exc) from exc

    return StreamingResponse(
        bundle.stream(),
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                f'attachment; filename="tenant-{institution_id}-export.zip"'
            )
        },
    )


__all__ = ["router"]
