"""Authority document administration API — official notice intake."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.services.academic.authority_document_service import (
    AuthorityDocumentInput,
    AuthorityDocumentService,
    assert_authority_document_authority,
)
from app.services.academic.timeline_clash_service import ClashError

router = APIRouter(
    prefix="/api/v2/admin/calendar/authority-documents",
    tags=["Admin: Authority Documents"],
)


class AuthorityDocumentCreate(BaseModel):
    document_type: str
    title: str
    declared_on: date
    source_channel: str = "manual"
    source_ref: str | None = None
    file_hash: str | None = None
    file_path: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    payload: dict | None = None
    notes: str | None = None
    supersedes_id: int | None = None

    def to_input(self) -> AuthorityDocumentInput:
        return AuthorityDocumentInput(**self.model_dump())


class RejectBody(BaseModel):
    reason: str | None = None


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail="No institution context")
    return ctx.institution_id


def _require_authority(ctx: AuthContext) -> None:
    try:
        assert_authority_document_authority(ctx)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


def _handle_error(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (ValueError, ClashError)):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


@router.get("")
async def list_documents(
    document_type: str | None = Query(None),
    ctx: AuthContext = Depends(authorize()),
):
    factory = get_session_factory()
    async with factory() as session:
        return await AuthorityDocumentService(session).list(_tenant(ctx), document_type)


@router.get("/{document_id}")
async def get_document(document_id: int, ctx: AuthContext = Depends(authorize())):
    factory = get_session_factory()
    async with factory() as session:
        result = await AuthorityDocumentService(session).get(_tenant(ctx), document_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Authority document not found")
        return result


@router.post("", status_code=201)
async def create_document(
    body: AuthorityDocumentCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    _require_authority(ctx)
    try:
        data = body.to_input()
    except ValueError as exc:
        raise _handle_error(exc) from exc
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await AuthorityDocumentService(session).create(
                _tenant(ctx), data, ctx.user_id
            )
        except (ValueError, LookupError) as exc:
            raise _handle_error(exc) from exc


@router.post("/{document_id}/validate")
async def validate_document(document_id: int, ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE]))):
    _require_authority(ctx)
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await AuthorityDocumentService(session).validate_document(
                _tenant(ctx), document_id
            )
        except (ValueError, LookupError, ClashError) as exc:
            raise _handle_error(exc) from exc


@router.post("/{document_id}/publish")
async def publish_document(document_id: int, ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE]))):
    _require_authority(ctx)
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await AuthorityDocumentService(session).publish(_tenant(ctx), document_id)
        except (ValueError, LookupError, ClashError) as exc:
            raise _handle_error(exc) from exc


@router.post("/{document_id}/reject")
async def reject_document(
    document_id: int,
    body: RejectBody,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    _require_authority(ctx)
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await AuthorityDocumentService(session).reject(
                _tenant(ctx), document_id, body.reason
            )
        except (ValueError, LookupError) as exc:
            raise _handle_error(exc) from exc
