"""Reporting API - define a report, configure it, run it.

  POST /api/v1/reporting/definitions       define a report and its columns
  GET  /api/v1/reporting/definitions       list the reports
  GET  /api/v1/reporting/definitions/{code} read one, with its columns
  POST /api/v1/reporting/definitions/{code}/views   save a column selection
  GET  /api/v1/reporting/definitions/{code}/views   list saved views
  POST /api/v1/reporting/{code}/run         run it
  GET  /api/v1/reporting/{code}/export      run and render it
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.report_engine import ReportEngine, ReportError, ReportNotFoundError
from app.modules.reporting.schemas import (
    ReportDefineRequest,
    ReportRunRequest,
    ReportSavedViewRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/reporting", tags=["Reporting"])


def _fail(exc: Exception) -> HTTPException:
    if isinstance(exc, ReportNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/definitions")
async def define_report(
    body: ReportDefineRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.REPORT_MANAGE])),
):
    try:
        return await ReportEngine.define_report(
            code=body.code,
            name=body.name,
            entity=body.entity,
            columns=[c.model_dump() for c in body.columns],
            description=body.description,
            module_code=body.module_code,
            default_columns=body.default_columns,
            default_filters=body.default_filters,
            created_by=ctx.user_id,
        )
    except ReportError as exc:
        raise _fail(exc) from exc


@router.get("/definitions")
async def list_definitions(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.REPORT_VIEW])),
):
    from sqlalchemy import select

    from app.core.tenancy.repository import scope_select
    from app.models.report import ReportDefinition

    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.execute(
                scope_select(
                    select(ReportDefinition).where(
                        ReportDefinition.is_active.is_(True)
                    ),
                    ReportDefinition,
                ).order_by(ReportDefinition.code)
            )
        ).scalars().all()
    return {
        "items": [
            {
                "code": r.code,
                "name": r.name,
                "entity": r.entity,
                "module_code": r.module_code,
                "description": r.description,
            }
            for r in rows
        ]
    }


@router.get("/definitions/{code}")
async def get_definition(
    code: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.REPORT_VIEW])),
):
    from sqlalchemy import select

    from app.core.tenancy.repository import scope_select
    from app.models.report import ReportDefinition

    factory = get_session_factory()
    async with factory() as session:
        definition = (
            await session.execute(
                scope_select(
                    select(ReportDefinition).where(ReportDefinition.code == code),
                    ReportDefinition,
                )
            )
        ).scalar_one_or_none()
        if definition is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Report not found"
            )
        columns = await ReportEngine.columns_for(session, code, visible_only=False)
        return {
            "code": definition.code,
            "name": definition.name,
            "description": definition.description,
            "entity": definition.entity,
            "module_code": definition.module_code,
            "default_columns": definition.default_columns,
            "default_filters": definition.default_filters,
            "columns": [
                {
                    "key": c.column_key,
                    "label": c.label,
                    "source_field": c.source_field,
                    "formula": c.formula,
                    "data_type": c.data_type,
                    "group": c.group_name,
                    "is_total": c.is_total,
                    "is_visible": c.is_visible,
                    "order": c.sort_order,
                }
                for c in columns
            ],
        }


@router.post("/definitions/{code}/views")
async def save_view(
    code: str,
    body: ReportSavedViewRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.REPORT_VIEW])),
):
    try:
        return await ReportEngine.save_view(
            report_code=code,
            name=body.name,
            visible_columns=body.visible_columns,
            user_id=ctx.user_id,
            scope_type=body.scope_type,
            scope_id=body.scope_id,
        )
    except ReportError as exc:
        raise _fail(exc) from exc


@router.get("/definitions/{code}/views")
async def list_views(
    code: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.REPORT_VIEW])),
):
    from sqlalchemy import select

    from app.core.tenancy.repository import scope_select
    from app.models.report import ReportSavedView

    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.execute(
                scope_select(
                    select(ReportSavedView).where(
                        ReportSavedView.report_code == code
                    ),
                    ReportSavedView,
                )
            )
        ).scalars().all()
    return {
        "items": [
            {
                "id": r.id,
                "name": r.name,
                "user_id": r.user_id,
                "scope_type": r.scope_type,
                "scope_id": r.scope_id,
                "visible_columns": r.visible_columns,
            }
            for r in rows
        ]
    }


@router.post("/{code}/run")
async def run_report(
    code: str,
    body: ReportRunRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.REPORT_VIEW])),
):
    try:
        return await ReportEngine.run(
            code,
            params=body.params,
            user_id=ctx.user_id,
            limit=body.limit,
        )
    except ReportError as exc:
        raise _fail(exc) from exc


@router.get("/{code}/export")
async def export_report(
    code: str,
    fmt: str = Query("csv", description="csv | xlsx | html | json"),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.REPORT_EXPORT])),
):
    try:
        content, content_type = await ReportEngine.render(code, fmt=fmt, user_id=ctx.user_id)
    except ReportError as exc:
        raise _fail(exc) from exc
    extension = {"csv": "csv", "xlsx": "xlsx", "html": "html", "json": "json"}.get(fmt, "csv")
    filename = f"{code.replace('.', '_')}.{extension}"
    return Response(
        content=content,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/{code}/export-artifact")
async def export_report_artifact(
    code: str,
    fmt: str = Query("csv", description="csv | xlsx | html | json"),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.REPORT_EXPORT])),
):
    """Render a report and store it as a TTL-bound, shareable artifact.

    The direct download endpoint stays for existing clients; this endpoint is
    the foundation for shareable exports with an ACL and an expiry date.
    """
    from app.services.storage.artifact_service import ArtifactService, ArtifactServiceError

    try:
        content, content_type = await ReportEngine.render(code, fmt=fmt, user_id=ctx.user_id)
    except ReportError as exc:
        raise _fail(exc) from exc

    extension = {"csv": "csv", "xlsx": "xlsx", "html": "html", "json": "json"}.get(fmt, "csv")
    filename = f"{code.replace('.', '_')}.{extension}"

    factory = get_session_factory()
    async with factory() as session:
        try:
            artifact = await ArtifactService.upload(
                session,
                data=content,
                file_name=filename,
                mime_type=content_type,
                kind="report_export",
                entity_type="report_export",
                owner_id=ctx.user_id,
                actor_id=ctx.user_id,
            )
            issued = await ArtifactService.get_url(
                session, artifact_id=artifact.id, actor_id=ctx.user_id, role=ctx.role
            )
            await session.commit()
        except ArtifactServiceError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail={"error_code": exc.code, "message": exc.message},
            ) from exc

    return {
        "artifact_id": artifact.id,
        "url": issued["url"],
        "expires_in": issued["expires_in"],
        "filename": filename,
        "size_bytes": len(content),
    }
