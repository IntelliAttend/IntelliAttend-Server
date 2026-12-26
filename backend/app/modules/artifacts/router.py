"""Tenant-scoped artifact endpoints.

No endpoint accepts an object key or an institution id. Both are derived from
the authenticated tenant context and the ledger row.
"""

from __future__ import annotations

import hashlib
import io
import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.artifact_policy import UNBOUND_ENTITY_ID, ArtifactPolicyError
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.core.time import utc_now
from app.models.artifact import Artifact
from app.models.artifact_capture_code import ArtifactCaptureCode
from app.modules.artifacts.schemas import (
    ArtifactListOut,
    ArtifactOut,
    ArtifactUploadOut,
    ArtifactUrlOut,
    CaptureCodeOut,
    CaptureRedeemOut,
    CaptureRedeemRequest,
)
from app.services.storage.artifact_service import ArtifactService, ArtifactServiceError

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
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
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


_CAPTURE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_CAPTURE_TTL = timedelta(minutes=10)
_MAX_REDEEM_ATTEMPTS = 5


def _capture_hash(institution_id: str, code: str) -> str:
    """Tenant-salted hash: a code from another tenant can never match here."""
    return hashlib.sha256(f"{institution_id}:{code.strip().upper()}".encode()).hexdigest()


@router.post("/capture", status_code=201, response_model=CaptureCodeOut)
async def create_capture_code(
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    """Upload an unbound artifact from a capture device and issue a one-time code."""
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    data = await file.read()
    factory = get_session_factory()
    async with factory() as session:
        try:
            artifact = await ArtifactService.upload(
                session,
                data=data,
                file_name=file.filename or "",
                mime_type=file.content_type or "",
                kind="voucher",
                entity_type="voucher",
                entity_id=UNBOUND_ENTITY_ID,
                owner_id=ctx.user_id,
                actor_id=ctx.user_id,
            )
        except ArtifactServiceError as exc:
            raise _fail(exc) from exc
        code = "".join(secrets.choice(_CAPTURE_ALPHABET) for _ in range(8))
        expires = utc_now() + _CAPTURE_TTL
        session.add(ArtifactCaptureCode(
            id=secrets.token_hex(16),
            institution_id=ctx.institution_id,
            artifact_id=artifact.id,
            code_hash=_capture_hash(ctx.institution_id, code),
            owner_id=ctx.user_id,
            expires_at=expires,
        ))
        await session.commit()
    return CaptureCodeOut(
        artifact_id=artifact.id, code=code, expires_at=expires.isoformat(),
        kind="voucher", file_name=file.filename or "",
    )


@router.post("/redeem", response_model=CaptureRedeemOut)
async def redeem_capture_code(
    body: CaptureRedeemRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    """Redeem a one-time capture code and optionally bind it to a voucher."""
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    factory = get_session_factory()
    async with factory() as session:
        row = (
            await session.execute(
                scope_select(
                    select(ArtifactCaptureCode).where(
                        ArtifactCaptureCode.code_hash == _capture_hash(ctx.institution_id, body.code),
                        ArtifactCaptureCode.redeemed_at.is_(None),
                    ),
                    ArtifactCaptureCode,
                )
            )
        ).scalar_one_or_none()
        now = utc_now()
        if row is None or row.expires_at <= now:
            raise HTTPException(status_code=404, detail={"error_code": "CAPTURE_CODE_INVALID"})
        if row.owner_id != ctx.user_id:
            raise HTTPException(status_code=403, detail={"error_code": "CAPTURE_CODE_NOT_OWNER"})
        row.attempts += 1
        if row.attempts > _MAX_REDEEM_ATTEMPTS:
            row.redeemed_at = now
            await session.commit()
            raise HTTPException(status_code=429, detail={"error_code": "CAPTURE_CODE_EXHAUSTED"})
        artifact = guard_fetch_or_none(await session.get(Artifact, row.artifact_id))
        if artifact is None or artifact.institution_id != ctx.institution_id or artifact.entity_id not in (None, UNBOUND_ENTITY_ID):
            raise HTTPException(status_code=409, detail={"error_code": "ARTIFACT_UNAVAILABLE"})
        if (body.entity_type and not body.entity_id) or (body.entity_id and not body.entity_type):
            raise HTTPException(status_code=400, detail={"error_code": "BINDING_INCOMPLETE"})
        bound = False
        if body.entity_type and body.entity_id:
            try:
                await ArtifactService.bind(
                    session, artifact_ids=[artifact.id], entity_type=body.entity_type,
                    entity_id=body.entity_id, actor_id=ctx.user_id,
                )
            except ArtifactServiceError as exc:
                raise _fail(exc) from exc
            bound = True
        row.redeemed_at = now
        row.redeemed_by = ctx.user_id
        row.entity_type = body.entity_type
        row.entity_id = body.entity_id
        await session.commit()
    return CaptureRedeemOut(
        artifact_id=artifact.id, bound=bound,
        entity_type=body.entity_type, entity_id=body.entity_id,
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
    token: str = Query(..., min_length=1),
):
    """Stream an artifact's bytes for a valid signed content token.

    Used when the storage provider cannot issue a presigned URL (the local /
    self-hosted adapter). The token — not an Authorization header, which an
    ``<img>`` cannot send — authorises this one fetch; it is minted only for a
    caller who already passed the tenant and ownership checks.
    """
    factory = get_session_factory()
    async with factory() as session:
        try:
            data, mime = await ArtifactService.read_content(
                session, artifact_id=artifact_id, token=token
            )
        except ArtifactServiceError as exc:
            raise _fail(exc) from exc
    return StreamingResponse(
        io.BytesIO(data),
        media_type=mime or "application/octet-stream",
        headers={
            "Cache-Control": "private, max-age=300",
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
        },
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
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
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
