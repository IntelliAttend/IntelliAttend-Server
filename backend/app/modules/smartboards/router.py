import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission
from app.modules.smartboards.schemas import (
    BoardCommandRequest,
    BoardUpdateHistoryResponse,
    ProvisionSmartBoardRequest,
    ProvisionSmartBoardResponse,
    ReassignBoardRequest,
    SmartBoardNotifyRequest,
    SmartBoardResponse,
)
from app.services.admin.board_admin_service import BoardAdminService

logger = logging.getLogger(__name__)

# SMARTBOARD-001: this is an ADMIN router. A bare authorize() let any active
# tenant user (faculty/student/board) provision boards, read temporary
# passwords, push updates, send commands, reset and delete boards. The module
# mount gate (/v2 module entitlement) is not an authorization gate. Require a
# real admin permission on EVERY handler here, including future ones.
_BOARD_ADMIN = Depends(authorize(permissions=[Permission.SMARTBOARD_MANAGE]))

router = APIRouter(
    prefix="/v2/admin/smartboards",
    tags=["Admin: SmartBoards"],
    dependencies=[_BOARD_ADMIN],
)


class BoardStatusUpdate(BaseModel):
    is_active: bool


@router.post("/{board_id}/trigger-update")
async def trigger_board_update(
    board_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    """Force-push the current staged update to a specific SmartBoard immediately.

    Reads the latest global update manifest and creates a board-specific override
    with force=true and rollout=100%. The board will pick up the override on its
    next heartbeat and begin downloading + installing the update.
    """
    from app.core.redis import redis_client
    from app.services.board.board_config_service import BoardConfigService, board_config_key
    from app.services.board.board_update_service import BoardUpdateService

    manifest = await BoardUpdateService.get_latest_manifest()
    if not manifest:
        raise HTTPException(
            status_code=404,
            detail="No update staged. Upload an update first via the Updates page.",
        )

    board_override = dict(manifest)
    board_override["force"] = True
    board_override["rollout_percentage"] = 100

    await BoardConfigService.set_force_update(
        institution_id=None,
        board_id=board_id,
        update=board_override,
    )

    cache_key = board_config_key(board_id)
    if cache_key and redis_client:
        try:
            await redis_client.delete(cache_key)
        except Exception as e:
            logger.warning("Failed to delete board config cache for %s: %s", board_id, e)

    ws_result = {"subscriber_count": 0, "method": "no_subscribers"}
    try:
        from app.services.system.websocket_manager import manager

        ws_result = await manager.broadcast_to_board(
            board_id,
            {
                "type": "update_available",
                "manifest": board_override,
            },
        )
    except Exception as e:
        logger.warning("WS broadcast failed for board=%s: %s", board_id, e)

    logger.info(
        "Update trigger-pushed to board=%s by admin=%s (version=%s) ws=%s",
        board_id,
        ctx.uid,
        manifest.get("minimum_version"),
        ws_result.get("method"),
    )

    ws_delivered = ws_result.get("subscriber_count", 0) > 0
    if not ws_delivered and redis_client:
        try:
            ws_delivered = await redis_client.exists(f"presence:board:{board_id}")
        except Exception:
            pass

    return {
        "status": "ok",
        "board_id": board_id,
        "version": manifest.get("minimum_version"),
        "triggered": True,
        "ws_delivered": ws_delivered,
    }


@router.post("/push-update-all")
async def push_update_all(
    ctx: AuthContext = Depends(authorize()),
):
    """Push the current staged update to ALL active SmartBoards immediately.

    Sets force_update override on every active board and broadcasts
    update_available via WebSocket for instant delivery.
    """
    from app.core.redis import redis_client
    from app.services.board.board_config_service import BoardConfigService, board_config_key
    from app.services.board.board_update_service import BoardUpdateService
    from app.services.system.websocket_manager import manager

    manifest = await BoardUpdateService.get_latest_manifest()
    if not manifest:
        raise HTTPException(
            status_code=404,
            detail="No update staged. Upload an update first via the Updates page.",
        )

    boards = await BoardAdminService.list_boards()
    active_boards = [b for b in boards if b.get("is_active") is not False]

    targeted_count = 0
    ws_delivered_count = 0
    errors = 0

    for board in active_boards:
        bid = board["board_id"]
        try:
            board_override = dict(manifest)
            board_override["force"] = True
            board_override["rollout_percentage"] = 100

            await BoardConfigService.set_force_update(
                institution_id=None,
                board_id=bid,
                update=board_override,
            )

            cache_key = board_config_key(bid)
            if cache_key and redis_client:
                try:
                    await redis_client.delete(cache_key)
                except Exception as e:
                    logger.warning("Failed to delete board config cache for %s: %s", bid, e)

            targeted_count += 1

            ws_result = await manager.broadcast_to_board(
                bid,
                {
                    "type": "update_available",
                    "manifest": board_override,
                },
            )
            ws_delivered = ws_result.get("subscriber_count", 0) > 0
            if not ws_delivered and redis_client:
                try:
                    ws_delivered = await redis_client.exists(f"presence:board:{bid}")
                except Exception:
                    pass
            if ws_delivered:
                ws_delivered_count += 1
        except Exception as e:
            errors += 1
            logger.warning("Failed to push update to board=%s: %s", bid, str(e)[:150])

    logger.info(
        "Update push-all by admin=%s: version=%s targeted=%d ws=%d errors=%d",
        ctx.uid,
        manifest.get("minimum_version"),
        targeted_count,
        ws_delivered_count,
        errors,
    )

    return {
        "status": "ok",
        "version": manifest.get("minimum_version"),
        "targeted_count": targeted_count,
        "ws_delivered_count": ws_delivered_count,
        "rest_fallback_count": targeted_count - ws_delivered_count,
        "errors": errors,
    }


@router.get("", response_model=list[SmartBoardResponse])
async def list_smartboards(
    request: Request,
    building: str | None = None,
    ctx: AuthContext = Depends(authorize()),
):
    from app.core.database import get_session_factory
    from app.core.tenancy.scoped import request_scope

    factory = get_session_factory()
    async with factory() as session:
        resource_ids = await request_scope(session, request, ctx)
    boards = await BoardAdminService.list_boards(resource_ids=resource_ids)
    if building:
        boards = [b for b in boards if b.get("building") == building]

    from app.core.redis import redis_client

    if redis_client and boards:
        try:
            keys = [f"board:heartbeat:{b['board_id']}" for b in boards]
            raw_values = await redis_client.mget(*keys)
            hb_map: dict[str, dict] = {}
            for bid, raw in zip([b["board_id"] for b in boards], raw_values):
                if raw:
                    try:
                        hb_map[bid] = json.loads(raw)
                    except Exception as e:
                        logger.warning("Failed to parse heartbeat JSON for %s: %s", bid, e)

            # Also check WebSocket presence keys — boards connected via WS
            # skip HTTP heartbeats, so heartbeat keys may have expired.
            presence_keys = [f"presence:board:{b['board_id']}" for b in boards]
            presence_values = await redis_client.mget(*presence_keys)
            presence_set: set[str] = set()
            for bid, raw in zip([b["board_id"] for b in boards], presence_values):
                if raw:
                    presence_set.add(bid)

            for b in boards:
                bid = b["board_id"]
                hb = hb_map.get(bid)
                ws_present = bid in presence_set

                if hb:
                    b["live"] = True
                    if hb.get("app_version"):
                        b["app_version"] = hb["app_version"]
                    if hb.get("last_seen"):
                        b["last_heartbeat_at"] = hb["last_seen"]
                    if hb.get("screen_state"):
                        b["screen_state"] = hb["screen_state"]
                elif ws_present:
                    # Board is connected via WebSocket (no recent HTTP heartbeat)
                    b["live"] = True
                else:
                    b["live"] = False
        except Exception as e:
            logger.warning("Failed to fetch board live status: %s", e)

    return boards


@router.post("/provision", status_code=status.HTTP_201_CREATED)
async def provision_smartboard(
    body: ProvisionSmartBoardRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """Provision a new SmartBoard: creates Firebase user + DB records.

    Returns board_id, email, temporary_password for SmartBoard app setup.
    """
    try:
        result = await BoardAdminService.provision_board(
            room_id=body.room_id,
            device_name=body.device_name,
            admin_firebase_uid=ctx.uid,
        )
        return ProvisionSmartBoardResponse(**result)
    except ValueError as e:
        err = str(e)
        if err == "ROOM_NOT_FOUND":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Room not found")
        if err == "EMAIL_EXISTS":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already in use")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err)


@router.get("/{board_id}", response_model=SmartBoardResponse)
async def get_smartboard(
    board_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    board = await BoardAdminService.get_board(board_id)
    if not board:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SmartBoard not found")

    from app.core.redis import redis_client

    if redis_client:
        try:
            raw = await redis_client.get(f"board:heartbeat:{board_id}")
            presence_raw = await redis_client.get(f"presence:board:{board_id}")
            hb = json.loads(raw) if raw else None
            ws_present = presence_raw is not None

            if hb:
                board["live"] = True
                if hb.get("app_version"):
                    board["app_version"] = hb["app_version"]
                if hb.get("last_seen"):
                    board["last_heartbeat_at"] = hb["last_seen"]
                if hb.get("screen_state"):
                    board["screen_state"] = hb["screen_state"]
            elif ws_present:
                board["live"] = True
            else:
                board["live"] = False
        except Exception as e:
            logger.warning("Failed to fetch board heartbeat/presence for %s: %s", board_id, e)
            board["live"] = False
    else:
        board["live"] = False

    return board


@router.put("/{board_id}/room")
async def reassign_board(
    board_id: str,
    body: ReassignBoardRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """Reassign a SmartBoard to a different room."""
    try:
        result = await BoardAdminService.assign_room(board_id, body.room_id)
        if not result:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="SmartBoard not found"
            )
        return {"success": True, "board": result}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.get("/{board_id}/update-history", response_model=BoardUpdateHistoryResponse)
async def get_smartboard_update_history(
    board_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    """Return full update history for a SmartBoard."""
    entries = await BoardAdminService.get_board_update_history(board_id)
    return BoardUpdateHistoryResponse(board_id=board_id, entries=entries)


@router.post("/notify")
async def notify_smartboards(
    body: SmartBoardNotifyRequest,
    ctx: AuthContext = Depends(authorize()),
):
    from app.schemas.board_notification_schema import BoardNotificationCreate
    from app.services.board.board_notification_service import BoardNotificationService

    boards = await BoardAdminService.list_boards()

    if body.target_type == "all":
        target_ids = [b["board_id"] for b in boards if b.get("is_active") is not False]
    elif body.target_type == "building":
        target_ids = [
            b["board_id"]
            for b in boards
            if b.get("building") == body.target_value and b.get("is_active") is not False
        ]
    elif body.target_type == "board_ids":
        if not body.target_value or not isinstance(body.target_value, list):
            raise HTTPException(
                status_code=400,
                detail="target_value must be a list of board_ids for board_ids target type",
            )
        target_ids = body.target_value
    else:
        raise HTTPException(status_code=400, detail=f"Unknown target_type: {body.target_type}")

    if not target_ids:
        raise HTTPException(status_code=404, detail="No SmartBoards match the given target")

    results = []
    ws_delivered_count = 0
    for bid in target_ids:
        try:
            result = await BoardNotificationService.send_notification(
                BoardNotificationCreate(
                    smart_board_id=bid,
                    title=body.title,
                    body=body.body,
                    type=body.type,
                    priority=body.priority,
                    display_mode=body.display_mode,
                    duration_seconds=body.duration_seconds,
                    requires_acknowledgement=body.requires_acknowledgement,
                    location=body.location,
                    safe_exit=body.safe_exit,
                    assembly_point=body.assembly_point,
                    precautionary_steps=body.precautionary_steps,
                )
            )
            results.append(result)
            if result.get("ws_delivered"):
                ws_delivered_count += 1
        except Exception as e:
            logger.warning("Failed to notify board=%s: %s", bid, str(e)[:150])

    return {
        "success": True,
        "targeted_count": len(target_ids),
        "sent_count": len(results),
        "ws_delivered_count": ws_delivered_count,
        "rest_fallback_count": len(results) - ws_delivered_count,
        "results": results,
    }


@router.post("/{board_id}/command")
async def send_board_command(
    board_id: str,
    body: BoardCommandRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """Send a system command (shutdown / restart / cancel_shutdown) to a SmartBoard."""
    from uuid import uuid4

    from app.services.system.broadcast_helper import build_system_command_payload
    from app.services.system.websocket_manager import manager

    valid_commands = {"shutdown", "restart", "cancel_shutdown"}
    if body.command not in valid_commands:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid command: {body.command}. Must be one of: {', '.join(sorted(valid_commands))}",
        )

    command_id = str(uuid4())
    ws_payload = build_system_command_payload(
        command_id=command_id,
        command=body.command,
        delay_seconds=body.delay_seconds,
        reason=body.reason,
    )

    ws_result = await manager.broadcast_to_board(board_id, ws_payload)
    ws_delivered = ws_result.get("subscriber_count", 0) > 0

    # Also check Redis presence for cross-instance delivery
    if not ws_delivered:
        try:
            from app.core.redis import redis_client

            if redis_client:
                presence = await redis_client.get(f"presence:board:{board_id}")
                ws_delivered = presence is not None
        except Exception as e:
            logger.warning("Failed to check Redis presence for board=%s: %s", board_id, e)

    logger.info(
        "Board command %s sent to board=%s (cmd=%s delay=%ds) by admin=%s ws=%s",
        command_id[:8],
        board_id,
        body.command,
        body.delay_seconds,
        ctx.uid,
        ws_delivered,
    )

    return {
        "status": "sent",
        "command_id": command_id,
        "board_id": board_id,
        "command": body.command,
        "delay_seconds": body.delay_seconds,
        "ws_delivered": ws_delivered,
    }


@router.delete("/{board_id}")
async def delete_board(
    board_id: str,
    ctx: AuthContext = Depends(authorize()),
    purge_firebase: bool = Query(
        False,
        description="Also delete the Firebase login account. This permanently bricks the physical device until re-provisioned — only for retiring hardware.",
    ),
):
    """Delete a SmartBoard: soft-deletes DB records.

    By default the Firebase login account is KEPT so the board can be restored
    via reset-password without on-device re-entry. Passing purge_firebase=true
    additionally deletes the Firebase account (permanently bricks the device).
    """
    deleted = await BoardAdminService.delete_board(board_id, purge_firebase=purge_firebase)
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail=f"Board {board_id} not found",
        )
    if purge_firebase:
        logger.warning(
            "Board %s deleted WITH Firebase purge by admin=%s — device will require re-provisioning",
            board_id,
            ctx.uid,
        )
    else:
        logger.info(
            "Board %s soft-deleted (Firebase account kept) by admin=%s",
            board_id,
            ctx.uid,
        )
    return {
        "status": "deleted",
        "board_id": board_id,
        "purge_firebase": purge_firebase,
        "message": (
            "Board deleted. Firebase login account kept — the device can be restored "
            "via reset-password without on-device re-entry."
            if not purge_firebase
            else "Board deleted and Firebase account purged. The device must be re-provisioned."
        ),
    }


@router.post("/{board_id}/reset-password")
async def reset_board_password(
    board_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    """Reset a board's password and force re-registration. Returns new temporary credentials."""
    result = await BoardAdminService.reset_board_password(board_id)
    if not result:
        raise HTTPException(
            status_code=404,
            detail=f"Board {board_id} not found",
        )
    logger.info("Board %s password reset by admin=%s", board_id, ctx.uid)
    return result


# Alias used by the admin panel (older deployments call POST /reset).
@router.post("/{board_id}/reset")
async def reset_board_password_alias(
    board_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    """Alias for POST /{board_id}/reset-password — panel compatibility."""
    return await reset_board_password(board_id, ctx)


@router.patch("/{board_id}/status")
async def toggle_board_status(
    board_id: str,
    body: BoardStatusUpdate,
    ctx: AuthContext = Depends(authorize()),
):
    """Enable or disable a SmartBoard without deleting it (PG + Firebase Auth)."""
    result = await BoardAdminService.set_board_active(board_id, body.is_active)
    if not result:
        raise HTTPException(
            status_code=404,
            detail=f"Board {board_id} not found",
        )
    logger.info("Board %s set active=%s by admin=%s", board_id, body.is_active, ctx.uid)
    return {"success": True, "board": result}


@router.post("/{board_id}/deregister")
async def deregister_board(
    board_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    """Force a board to re-register by clearing its Firebase UID and auth status."""
    deregistered = await BoardAdminService.deregister_board(board_id)
    if not deregistered:
        raise HTTPException(
            status_code=404,
            detail=f"Board {board_id} not found",
        )
    logger.info("Board %s deregistered by admin=%s", board_id, ctx.uid)
    return {"status": "deregistered", "board_id": board_id}
