"""Tenant-scoped artifact endpoints.

No endpoint accepts an object key or an institution id. Both are derived from
the authenticated tenant context and the ledger row.
"""

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.tenancy.artifact_policy import ArtifactPolicyError
from app.modules.artifacts.schemas import (
    ArtifactListOut,
    ArtifactOut,
    ArtifactUploadOut,
    ArtifactUrlOut,
)
from app.services.storage.artifact_service import ArtifactService, ArtifactServiceError
from app.services.storage.object_store import ObjectStoreUnavailableError, get_object_store

router = APIRouter(prefix="/api/v1/artifacts", tags=["Artifacts"])


def _fail(exc: ArtifactServiceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail={
        "error_code": exc.code, "message": exc.message
    })


@router.post("", status_code=201, response_model=ArtifactUploadOut)
async def upload_artifact(
    file: UploadFile = File(...),
    kind: str = Form(...),
    entity_type: str = Form(...),
    entity_id: str | None = Form(None),
    ctx: AuthContext = Depends(authorize()),
):
    data = await file.read()
    factory = get_session_factory()
    async with factory() as session:
        try:
            artifact = await ArtifactService.upload(
                session,
                data=data,
                file_name=file.filename or "",
                mime_type=file.content_type or "",
                kind=kind,
                entity_type=entity_type,
                entity_id=entity_id,
                owner_id=ctx.user_id,
                actor_id=ctx.user_id,
            )
            await session.commit()
        except ArtifactServiceError as exc:
            raise _fail(exc) from exc
    return ArtifactUploadOut(
        artifact_id=artifact.id,
        sha256=artifact.sha256,
        security_status=artifact.security_status,
        size_bytes=artifact.size_bytes,
    )


@router.get("/{artifact_id}/url", response_model=ArtifactUrlOut)
async def artifact_url(
    artifact_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await ArtifactService.get_url(
                session, artifact_id=artifact_id, actor_id=ctx.user_id, role=ctx.role
            )
        except ArtifactServiceError as exc:
            raise _fail(exc) from exc


@router.get("/{artifact_id}/content")
async def artifact_content(
    artifact_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    """Serve an artifact's bytes through its tenant-scoped ledger row.

    Used by the local development adapter, which cannot issue signed object
    store URLs. Production deployments use provider-signed URLs instead.
    """
    factory = get_session_factory()
    async with factory() as session:
        try:
            artifact = await ArtifactService.get_for_read(
                session, artifact_id=artifact_id, actor_id=ctx.user_id, role=ctx.role
            )
        except ArtifactServiceError as exc:
            raise _fail(exc) from exc
        file_name = (artifact.original_name or artifact.storage_path.rsplit("/", 1)[-1]).replace('"', "")
        try:
            data, _ = await get_object_store().get(artifact.storage_path)
        except ObjectStoreUnavailableError as exc:
            raise HTTPException(
                status_code=503, detail={"error_code": "STORAGE_UNAVAILABLE"}
            ) from exc
    return Response(
        content=data,
        media_type=artifact.mime or "application/octet-stream",
        headers={"Content-Disposition": f'inline; filename="{file_name}"'},
    )


@router.get("", response_model=ArtifactListOut)
async def list_artifacts(
    entity_type: str,
    entity_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            rows = await ArtifactService.list_for_entity(
                session, entity_type=entity_type, entity_id=entity_id
            )
        except ArtifactPolicyError as exc:
            raise HTTPException(status_code=400, detail={
                "error_code": exc.code, "message": exc.message
            }) from exc
    return ArtifactListOut(
        items=[
            ArtifactOut(
                artifact_id=row.id,
                kind=row.kind,
                entity_type=row.entity_type,
                entity_id=row.entity_id,
                file_name=row.storage_path.rsplit("/", 1)[-1],
                mime=row.mime,
                size_bytes=row.size_bytes,
                sha256=row.sha256,
                security_status=row.security_status,
                created_at=row.created_at.isoformat() if row.created_at else "",
            )
            for row in rows
        ]
    )


@router.delete("/{artifact_id}")
async def delete_artifact(
    artifact_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            await ArtifactService.soft_delete(
                session, artifact_id=artifact_id, actor_id=ctx.user_id
            )
            await session.commit()
        except ArtifactServiceError as exc:
            raise _fail(exc) from exc
    return {"status": "ok"}
