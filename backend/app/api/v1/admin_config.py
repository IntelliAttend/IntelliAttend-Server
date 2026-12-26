import json
import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status

from app.core.authorization import AuthContext, authorize
from app.core.config import settings
from app.core.rbac.permissions import Permission
from app.core.tenancy.repository import scope_select
from app.schemas.board_config_schema import (
    BoardConfigForceUpdateRequest,
    BoardConfigSetFlagsRequest,
    BoardVersionInfo,
)
from app.services.board.board_config_service import BoardConfigService
from app.services.storage.r2_client import generate_presigned_url

logger = logging.getLogger(__name__)
router = APIRouter()

# ── Promo poster flag contract (free-form flags, consumed by the SmartBoard) ──
PROMO_FLAG_URL = "promo_poster_url"
PROMO_FLAG_START = "promo_poster_start_date"
PROMO_FLAG_END = "promo_poster_end_date"
PROMO_FLAG_STORAGE = "promo_poster_storage_path"
PROMO_FLAG_KEYS = {PROMO_FLAG_URL, PROMO_FLAG_START, PROMO_FLAG_END, PROMO_FLAG_STORAGE}
# Upload type/size rules now come from the single kind policy
# (app/core/tenancy/artifact_policy.py, kind="promo"). The flag keys below
# remain the SmartBoard contract and are unchanged.


async def _resolve_institution_id(ctx: AuthContext) -> str:
    """Resolve the institution scoping the current admin user.

    Fail-closed: no hardcoded fallback. A user with no institution_id is a
    data error, not something to paper over with "mrcet_001".
    """
    if ctx.institution_id:
        return ctx.institution_id
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.user import User

    factory = get_session_factory()
    async with factory() as session:
        stmt = scope_select(select(User.institution_id), User).where(User.id == ctx.user_id)
        result = await session.execute(stmt)
        inst = result.scalar_one_or_none()
    if not inst:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "TENANT_MISMATCH",
                "message": "User has no institution — access denied.",
            },
        )
    return inst


def _reject_institution_mismatch(body_institution_id: str | None, resolved: str) -> None:
    """Reject a client-supplied institution_id that disagrees with the session."""
    if body_institution_id and body_institution_id != resolved:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "TENANT_MISMATCH",
                "message": "Institution does not match the authenticated session.",
            },
        )


async def _validate_board_ids(institution_id: str, board_ids: list[str]) -> None:
    """Reject board IDs that do not belong to the caller's institution.

    A caller-supplied board ID is untrusted input. Without this check a tenant
    admin could write promo flags into a board owned by another tenant.
    """
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.user import User

    factory = get_session_factory()
    async with factory() as session:
        stmt = scope_select(select(User.id), User).where(
            User.institution_id == institution_id,
            User.role == "board",
            User.id.in_(board_ids),
        )
        owned = set((await session.execute(stmt)).scalars().all())
    if any(board_id not in owned for board_id in board_ids):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "TENANT_MISMATCH",
                "message": "One or more board IDs do not belong to your institution.",
            },
        )


def _promo_public_url(request: Request, institution_id: str, storage_path: str) -> str:
    filename = storage_path.rsplit("/", 1)[-1]
    base = settings.PUBLIC_BASE_URL.rstrip("/") or str(request.base_url).rstrip("/")
    return f"{base}/api/v1/public/promo/{institution_id}/{filename}"


@router.post("/board/{board_id}/deregister")
async def deregister_board(
    board_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Deregister a SmartBoard — sets auth_status → pending and clears firebase_uid.
    On next heartbeat the board will receive a 401 and enter offline mode.
    The board must re-register to obtain a new Firebase UID.
    """
    from app.repositories.user_repository import UserRepository
    from app.services.board.board_notification_service import BoardNotificationService

    repo = UserRepository()
    user = await repo.get_by_id(board_id)

    if not user:
        raise HTTPException(status_code=404, detail="Board not found")

    if user.role != "board":
        raise HTTPException(
            status_code=400,
            detail=f"User {board_id} has role '{user.role}', not 'board'",
        )

    if user.auth_status == "pending":
        raise HTTPException(
            status_code=404,
            detail="Board is already in pending state",
        )

    await repo.update_user(
        board_id,
        {
            "auth_status": "pending",
            "firebase_uid": None,
        },
    )

    try:
        await BoardNotificationService.send_system_alert(
            smart_board_id=board_id,
            title="Board Deregistered",
            body=(
                "This SmartBoard has been deregistered by an administrator. "
                "Please contact support to re-register."
            ),
        )
    except Exception as e:
        logger.warning("Failed to send deregister notification to board=%s: %s", board_id, e)

    logger.info("Board %s deregistered by admin %s", board_id, ctx.user_id)

    return {
        "status": "ok",
        "board_id": board_id,
        "deregistered": True,
    }


@router.post("/config/flags")
async def set_board_flags(
    body: BoardConfigSetFlagsRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    institution_id = await _resolve_institution_id(ctx)
    _reject_institution_mismatch(body.institution_id, institution_id)
    if body.board_ids:
        for bid in body.board_ids:
            await BoardConfigService.set_flags(
                institution_id=institution_id,
                board_id=bid,
                flags=body.flags,
            )
    else:
        await BoardConfigService.set_flags(
            institution_id=institution_id,
            flags=body.flags,
        )

    return {"status": "ok", "applied_to": body.board_ids or f"institution:{institution_id}"}


@router.get("/config/promo-poster")
async def get_promo_poster(
    request: Request,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_VIEW])),
):
    """Current promo poster state + short-lived preview URL for the admin panel."""
    institution_id = await _resolve_institution_id(ctx)
    flags = await BoardConfigService.get_institution_flags(institution_id)

    storage_path = flags.get(PROMO_FLAG_STORAGE)
    preview_url = None
    if storage_path:
        preview_url = await generate_presigned_url(storage_path, expires_in=3600)

    return {
        "institution_id": institution_id,
        "promo_poster_url": flags.get(PROMO_FLAG_URL),
        "start_date": flags.get(PROMO_FLAG_START),
        "end_date": flags.get(PROMO_FLAG_END),
        "storage_path": storage_path,
        "preview_url": preview_url,
    }


@router.post("/config/promo-poster")
async def set_promo_poster(
    request: Request,
    file: UploadFile = File(...),
    start_date: str | None = Form(None),
    end_date: str | None = Form(None),
    board_ids: str | None = Form(None),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    """Upload a promo poster, store on R2, and publish to boards via config flags.

    Any upload replaces the active poster immediately (boards pick it up on their
    next heartbeat — no restart). Dates are optional ISO-8601 strings; boards show
    the poster only while `now` is within [start_date, end_date].
    """
    # Never trust a tenant supplied by the request body. The caller's auth
    # context is the only source of the institution being written to.
    inst = await _resolve_institution_id(ctx)

    for label, value in (("start_date", start_date), ("end_date", end_date)):
        if value:
            try:
                datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                raise HTTPException(status_code=400, detail=f"{label} must be ISO-8601")

    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided")

    data = await file.read()

    from app.core.database import get_session_factory
    from app.services.storage.artifact_service import ArtifactService, ArtifactServiceError

    factory = get_session_factory()
    async with factory() as session:
        try:
            artifact = await ArtifactService.upload(
                session,
                data=data,
                file_name=file.filename,
                mime_type=file.content_type or "",
                kind="promo",
                entity_type="promo",
                owner_id=ctx.user_id,
                actor_id=ctx.user_id,
            )
            await session.commit()
        except ArtifactServiceError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail={"error_code": exc.code, "message": exc.message},
            ) from exc

    storage_path = artifact.storage_path
    public_url = _promo_public_url(request, inst, storage_path)

    promo_patch: dict = {
        PROMO_FLAG_URL: public_url,
        PROMO_FLAG_STORAGE: storage_path,
    }
    if start_date:
        promo_patch[PROMO_FLAG_START] = start_date
    if end_date:
        promo_patch[PROMO_FLAG_END] = end_date

    target_boards: list[str] | None = None
    if board_ids and board_ids.strip():
        try:
            parsed = json.loads(board_ids)
            if not isinstance(parsed, list) or not all(isinstance(b, str) for b in parsed):
                raise ValueError
            target_boards = parsed
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="board_ids must be a JSON array of board IDs",
            )

    if target_boards:
        await _validate_board_ids(inst, target_boards)
        for bid in target_boards:
            # Board-level override carries only the promo keys so institution-wide
            # flags keep flowing through the normal merge order.
            await BoardConfigService.set_flags(
                institution_id=inst,
                board_id=bid,
                flags=dict(promo_patch),
            )
        applied_to = target_boards
    else:
        institution_flags = await BoardConfigService.get_institution_flags(inst)
        institution_flags.update(promo_patch)
        await BoardConfigService.set_flags(institution_id=inst, flags=institution_flags)
        applied_to = f"institution:{inst}"

    return {
        "status": "ok",
        "promo_poster_url": public_url,
        "start_date": promo_patch.get(PROMO_FLAG_START),
        "end_date": promo_patch.get(PROMO_FLAG_END),
        "applied_to": applied_to,
    }


@router.delete("/config/promo-poster")
async def clear_promo_poster(
    request: Request,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    """Remove the promo poster config — boards fall back to default branding."""
    institution_id = await _resolve_institution_id(ctx)
    current = await BoardConfigService.get_institution_flags(institution_id)
    storage_path = current.get(PROMO_FLAG_STORAGE)
    new_flags = {k: v for k, v in current.items() if k not in PROMO_FLAG_KEYS}
    await BoardConfigService.set_flags(institution_id=institution_id, flags=new_flags)
    if storage_path:
        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.artifact import Artifact
        from app.services.storage.artifact_service import ArtifactService

        factory = get_session_factory()
        async with factory() as session:
            artifact = (
                await session.execute(
                    scope_select(select(Artifact), Artifact).where(
                        Artifact.storage_path == storage_path
                    )
                )
            ).scalar_one_or_none()
            if artifact is not None:
                await ArtifactService.soft_delete(
                    session, artifact_id=artifact.id, actor_id=ctx.user_id
                )
                await session.commit()
    return {"status": "ok", "promo_poster_url": None, "applied_to": f"institution:{institution_id}"}


@router.post("/config/force-update")
async def set_board_force_update(
    body: BoardConfigForceUpdateRequest,
    ctx: AuthContext = Depends(authorize()),
):
    institution_id = await _resolve_institution_id(ctx)
    _reject_institution_mismatch(body.institution_id, institution_id)
    update_data = body.update.model_dump(exclude_none=True) if body.update else {}

    if body.board_ids:
        for bid in body.board_ids:
            await BoardConfigService.set_force_update(
                institution_id=institution_id,
                board_id=bid,
                update=update_data,
            )
    else:
        await BoardConfigService.set_force_update(
            institution_id=institution_id,
            update=update_data,
        )

    return {"status": "ok", "applied_to": body.board_ids or f"institution:{institution_id}"}


@router.get("/boards/versions", response_model=list[BoardVersionInfo])
async def get_board_versions(
    ctx: AuthContext = Depends(authorize()),
):
    return await BoardConfigService.get_version_distribution()
