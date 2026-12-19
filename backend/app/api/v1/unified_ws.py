from sqlalchemy import select

from app.core.websocket_tickets import TicketError, validate_ticket_payload

"""
Unified WebSocket — single endpoint for all IntelliAttend clients.

  URL: wss://api.intelliattend.com/ws

  Query params:
    token       — Firebase ID token (all roles) or platform JWT (backward compat)
    token_type  — "firebase" (default) or "jwt"
    session_id  — optional for faculty/board, required for smartboard via JWT

Auth (Firebase path — primary for all clients):
  Firebase Admin SDK verifies the ID token → looks up user doc → role determines rooms.

Auth (JWT path — backward compat):
  Platform JWT with role claim → used by legacy clients.

Access Matrix:
  Student    → section:{code} (lifecycle events) + user:{id} (private)
  Faculty    → faculty:{id} (private) + attendance:{sid} (RW monitoring, auto-joined)
  Board      → attendance:{sid} (RO monitoring) + board:{id} (private notifications)
  SmartBoard → attendance:{sid} (RO monitoring, JWT path) + board:{id} (private notifications)
  Admin      → admin_heatmap (global campus telemetry)
"""

import json
import logging
from datetime import UTC, datetime
from typing import cast
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from app.core.config import settings
from app.core.rbac.permissions import Permission
from app.core.security import decode_token


def can_join_admin_rooms(role: str, permissions: set[str] | list[str]) -> bool:
    """Administrator WebSocket rooms are granted by resolved authority.

    A tenant-defined role (e.g. ``exam_cell``, whose legacy ``users.role`` is
    ``admin``) must not join the administrator heat-map unless the resolved
    permission set carries the override authority.
    """
    return role == "super_admin" or Permission.ATTENDANCE_OVERRIDE.value in permissions
from app.core.tenancy.context import (
    TenantContext,
    set_tenant_context,
    system_context,
)
from app.core.tenancy.repository import scope_select
from app.repositories.user_repository import UserRepository
from app.services.system.broadcast_helper import (
    build_full_state_sync_payload,
    build_session_state_payload,
    resolve_student_email,
)
from app.services.system.websocket_manager import manager

logger = logging.getLogger(__name__)
router = APIRouter()


class WSTicketRequest(BaseModel):
    session_id: str | None = None
    purpose: str = "web"


@router.post("/api/v1/ws/ticket")
async def create_ws_ticket(body: WSTicketRequest, request: Request):
    """Issue a short-lived WS ticket so clients don't pass JWTs in URLs."""
    import uuid as _uuid

    from app.api.deps import get_current_user
    from app.core.runtime_state import runtime_state_store

    # Reuse existing auth dependency logic via request state when available.
    user = getattr(getattr(request, "state", None), "user", None)
    if user is None:
        # Fallback: require standard auth by resolving from Authorization header.
        from app.core.auth import get_current_user_from_request

        from app.core.database import get_db
        # best-effort: try to read bearer from header
        auth = request.headers.get("authorization") or request.headers.get("Authorization")
        if not auth or not auth.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="Not authenticated")
        token = auth.split(" ", 1)[1].strip()
        # Minimal firebase verify path
        from firebase_admin import auth as firebase_auth
        decoded = firebase_auth.verify_id_token(token)
        user_id = decoded.get("uid", "")
        role = decoded.get("role", "")
    else:
        user_id = getattr(user, "id", "")
        role = getattr(user, "role", "")

    ticket = _uuid.uuid4().hex[:16]
    ticket_data = json.dumps({
        "user_id": user_id,
        "role": role or "user",
        "session_id": body.session_id or "",
    })
    try:
        await runtime_state_store.set_raw(f"ws_ticket:{ticket}", ticket_data, ttl=120)
    except Exception as e:
        logger.warning("Redis error for WS ticket: %s", e)
        raise HTTPException(status_code=503, detail={"error": "service_unavailable", "message": "Ticket service unavailable. Try again."})
    return {"ticket": ticket, "expires_in": 120}


@router.websocket("/api/v1/websocket/section/{section_id}")
async def legacy_section_websocket(websocket: WebSocket, section_id: str):
    """Legacy endpoint: /api/v1/websocket/section/{section_id} (student-only).

    Old mobile clients connect here instead of /ws. Delegates to the unified
    student flow: verifies Firebase token, joins section + user rooms.
    """
    token = websocket.query_params.get("token")
    if not token:
        await websocket.accept()
        await websocket.close(code=1008, reason="Missing token")
        logger.warning("WS(legacy) AUTH FAILED: missing token")
        return

    # SECURITY-004: legacy raw-token URL auth is development-only.
    if settings.ENVIRONMENT.strip().lower() not in {"development", "local", "test"}:
        await websocket.accept()
        await websocket.close(code=1008, reason="Legacy token URL auth disabled")
        logger.warning("WS(legacy) AUTH FAILED: raw token rejected outside development")
        return

    try:
        from firebase_admin import auth as firebase_auth

        decoded = firebase_auth.verify_id_token(
            token, clock_skew_seconds=settings.FIREBASE_CLOCK_SKEW_SECONDS
        )
        uid = decoded.get("uid", "")
        user_repo = UserRepository()
        with system_context("ws-auth-legacy"):
            user_doc = await user_repo.get_user_by_firebase_uid(uid)
        if user_doc and getattr(user_doc, "institution_id", None):
            set_tenant_context(
                TenantContext(
                    tenant_id=user_doc.institution_id,
                    user_id=getattr(user_doc, "id", "") or uid,
                    role=getattr(user_doc, "role", "") or "",
                )
            )
        if not user_doc:
            await manager.connect(websocket)
            await websocket.close(code=1008, reason="User not found")
            logger.warning("WS(legacy) AUTH FAILED: user not found uid=%s", uid)
            return

        role = user_doc.role if hasattr(user_doc, "role") else ""
        user_id = user_doc.id if hasattr(user_doc, "id") else uid

        if role != "student":
            await manager.connect(websocket)
            await websocket.close(code=1008, reason=f"Invalid role: {role}")
            logger.warning(
                "WS(legacy) AUTH FAILED: invalid role=%s for section=%s", role, section_id
            )
            return

        # The section in the URL must be the student's own section. Without
        # this, a student could name any section and read its live state.
        from app.core.tenancy.websocket_auth import section_is_visible

        own_section_id = getattr(user_doc, "section_id", None)
        if own_section_id is None:
            from sqlalchemy import select

            from app.core.database import get_session_factory
            from app.models.student_profile import StudentProfile

            factory = get_session_factory()
            async with factory() as db:
                own_section_id = (
                    await db.execute(
                        scope_select(select(StudentProfile.section_id), StudentProfile).where(
                            StudentProfile.user_id == user_id
                        )
                    )
                ).scalar_one_or_none()

        caller_tenant = getattr(user_doc, "institution_id", None)
        if not await section_is_visible(
            section_id, tenant_id=caller_tenant, own_section_id=own_section_id
        ):
            await manager.connect(websocket)
            await websocket.close(code=1008, reason="Section not accessible")
            logger.warning(
                "WS(legacy) AUTH FAILED: student=%s may not watch section=%s",
                user_id,
                section_id,
            )
            return

        # Put the caller's campus on the context for this socket.
        from app.core.tenancy.websocket_auth import bind_tenant_context

        await bind_tenant_context(str(user_id), role)

        await manager.connect(websocket)
        manager.join_room(websocket, f"section:{section_id}")
        manager.join_room(websocket, f"user:{user_id}")
        logger.info("WS JOINED ROOM: student=%s room=section:%s mode=legacy", user_id, section_id)
        await _send_current_session_state(websocket, section_id)

    except Exception as e:
        try:
            await websocket.accept()
        except Exception as inner_e:
            logger.warning("WS(legacy) failed to accept before close: %s", inner_e)
        await websocket.close(code=1008, reason=f"Auth failed: {str(e)}")
        logger.warning("WS(legacy) AUTH FAILED: %s", str(e))
        return

    try:
        while True:
            data = await websocket.receive_text()
            try:
                message = json.loads(data)
            except (json.JSONDecodeError, ValueError):
                continue
            if message.get("type") == "ping":
                await websocket.send_json({"type": "pong"})
            elif message.get("type") == "state_request":
                await _send_current_session_state(websocket, section_id)
    except WebSocketDisconnect as e:
        logger.info("WS DISCONNECT: user=%s role=student mode=legacy code=%d", user_id, e.code)
        manager.disconnect(websocket)
    except Exception as e:
        logger.error("WS(legacy) error for %s: %s", user_id, e)
        logger.info("WS DISCONNECT: user=%s role=student mode=legacy (error)", user_id)
        manager.disconnect(websocket)


@router.websocket("/ws")
async def unified_websocket(websocket: WebSocket):
    ticket = websocket.query_params.get("ticket")
    token = websocket.query_params.get("token")
    token_type = websocket.query_params.get("token_type", "firebase")
    query_session_id = websocket.query_params.get("session_id")

    role = None
    user_id = None
    section_id = None
    faculty_id = None

    # ── Ticket auth (short-lived, from POST /api/v1/board/websocket/ticket) ──
    if ticket:
        try:
            from app.core.redis import redis_client as ws_redis

            if ws_redis:
                raw = await ws_redis.getdel(f"ws_ticket:{ticket}")
                if raw:
                    ticket_data = json.loads(raw)
                    role = ticket_data.get("role", "board")
                    user_id = ticket_data.get("user_id", "")
                    sess = ticket_data.get("session_id", "")
                    if sess:
                        query_session_id = sess
                    logger.info("WS AUTH OK via ticket: user=%s role=%s", user_id, role)
                    # Ticket auth: set faculty_id for faculty role (Firebase path does this below)
                    if role == "faculty" and user_id:
                        faculty_id = user_id
                else:
                    await websocket.accept()
                    await websocket.close(code=1008, reason="Invalid or expired ticket")
                    logger.warning("WS AUTH FAILED: invalid ticket")
                    return
            else:
                await websocket.accept()
                await websocket.close(code=1008, reason="Ticket auth unavailable")
                logger.warning("WS AUTH FAILED: Redis unavailable for ticket")
                return
        except Exception as e:
            await websocket.accept()
            await websocket.close(code=1008, reason=f"Ticket auth error: {str(e)}")
            logger.warning("WS AUTH FAILED: ticket error: %s", e)
            return
    elif token:
        # SECURITY-004: a long-lived token in a URL query string leaks into
        # proxy logs and browser history. Only the short-lived one-time ticket
        # is acceptable outside development.
        from app.core.config import settings

        if settings.ENVIRONMENT.strip().lower() not in {"development", "local", "test"}:
            await websocket.accept()
            await websocket.close(code=1008, reason="Raw token in WS URL is not allowed; use a ticket")
            logger.warning("WS AUTH FAILED: raw token rejected outside development")
            return
        try:
            if token_type == "firebase":
                from firebase_admin import auth as firebase_auth

                decoded = firebase_auth.verify_id_token(
            token, clock_skew_seconds=settings.FIREBASE_CLOCK_SKEW_SECONDS
        )
                uid = decoded.get("uid", "")
                if decoded.get("platform_admin"):
                    # Platform operators have no `users` row (by design, I5);
                    # resolve them from platform_admins like authorize() does
                    # instead of rejecting every super-admin WS connection.
                    from app.core.tenancy.platform_auth import resolve_platform_admin

                    resolved = await resolve_platform_admin(uid)
                    if resolved is None:
                        await websocket.accept()
                        await websocket.close(code=1008, reason="Platform admin not found")
                        logger.warning("WS AUTH FAILED: platform admin not found uid=%s", uid)
                        return
                    set_tenant_context(
                        TenantContext(
                            tenant_id="",
                            user_id=uid,
                            role="super_admin",
                            status="platform",
                        )
                    )
                    role = "super_admin"
                    user_id = uid
                    section_id = ""
                else:
                    user_repo = UserRepository()
                    with system_context("ws-auth"):
                        user_doc = await user_repo.get_user_by_firebase_uid(uid)
                    if user_doc and getattr(user_doc, "institution_id", None):
                        set_tenant_context(
                            TenantContext(
                                tenant_id=user_doc.institution_id,
                                user_id=getattr(user_doc, "id", "") or uid,
                                role=getattr(user_doc, "role", "") or "",
                            )
                        )
                    if not user_doc:
                        await websocket.accept()
                        await websocket.close(code=1008, reason="User not found")
                        logger.warning("WS AUTH FAILED: user not found uid=%s", uid)
                        return

                    role = user_doc.role or ""
                    user_id = user_doc.id or uid
                    section_id = getattr(user_doc, "section_id", "")

                    if role == "faculty":
                        faculty_id = user_doc.id or uid

                if role == "student" and not section_id:
                    await websocket.accept()
                    await websocket.close(code=1008, reason="Student has no section assigned")
                    logger.warning("WS AUTH FAILED: student=%s no section", user_id)
                    return

            else:
                payload = decode_token(token)
                role = payload.get("role")
                user_id = payload.get("sub")

                if role == "smartboard":
                    if not query_session_id:
                        await websocket.accept()
                        await websocket.close(
                            code=1008, reason="session_id required for smartboard"
                        )
                        logger.warning("WS AUTH FAILED: smartboard missing session_id")
                        return
                    if payload.get("sub") != query_session_id:
                        await websocket.accept()
                        await websocket.close(code=1008, reason="Token mismatch")
                        logger.warning("WS AUTH FAILED: token mismatch sub=%s", payload.get("sub"))
                        return
                elif role == "faculty":
                    faculty_id = user_id
                elif role not in ("admin", "super_admin"):
                    await websocket.accept()
                    await websocket.close(code=1008, reason=f"Invalid role: {role}")
                    logger.warning("WS AUTH FAILED: invalid role=%s", role)
                    return
        except Exception as e:
            await websocket.accept()
            await websocket.close(code=1008, reason=f"Auth failed: {str(e)}")
            logger.warning("WS AUTH FAILED: %s", str(e))
            return
    else:
        await websocket.accept()
        await websocket.close(code=1008, reason="Missing token or ticket")
        logger.warning("WS AUTH FAILED: missing token or ticket")
        return

    # ── Auth succeeded ────────────────────────────────────────────────
    logger.info("WS AUTH OK: user=%s role=%s", user_id, role)

    # Put the caller's campus on the context. A websocket has no FastAPI
    # dependency to establish one, and every namespaced Redis key and
    # tenant-scoped query resolves its campus from this context.
    from app.core.tenancy.websocket_auth import bind_tenant_context

    await bind_tenant_context(str(user_id), role)

    # The socket must be judged by resolved authority, not the legacy role
    # name. This is what stops a tenant-defined role (e.g. exam_cell whose
    # legacy users.role is "admin") from joining administrator rooms.
    from app.core.tenancy.websocket_auth import websocket_permissions

    ws_permissions = await websocket_permissions(str(user_id), role)

    # ── Accept and assign rooms ───────────────────────────────────────
    await manager.connect(websocket)

    if role == "student":
        # The client may name a session, but it must be a session in the
        # student's own section and tenant. Otherwise one student could read
        # another tenant's attendance roster.
        if query_session_id:
            from app.core.tenancy.websocket_auth import session_is_visible, user_tenant

            caller_tenant = await user_tenant(str(user_id))
            if not await session_is_visible(
                query_session_id, tenant_id=caller_tenant, section_id=section_id or None
            ):
                await manager.connect(websocket)
                await websocket.close(code=1008, reason="Session not accessible")
                logger.warning(
                    "WS AUTH FAILED: student=%s may not watch session=%s",
                    user_id,
                    query_session_id,
                )
                return

        manager.join_room(websocket, f"section:{section_id}")
        manager.join_room(websocket, f"user:{user_id}")
        logger.info("WS JOINED ROOM: student=%s room=section:%s", user_id, section_id)
        await _send_current_session_state(websocket, str(section_id))
        manager.join_room(websocket, f"faculty:{faculty_id}")
        logger.info("WS JOINED ROOM: faculty=%s room=faculty:%s", faculty_id, faculty_id)

        session_id = query_session_id or await _resolve_faculty_session(str(faculty_id))
        if session_id:
            manager.join_room(websocket, f"attendance:{session_id}")
            logger.info("WS JOINED ROOM: faculty=%s room=attendance:%s", faculty_id, session_id)
            await _send_faculty_sync(websocket, session_id)
        else:
            await websocket.send_json(
                build_session_state_payload(status="PREPARING", smartboard="offline")
            )

    elif role in ("smartboard", "board"):
        if query_session_id:
            # SMARTBOARD-003: reuse the connect-path visibility rule for the
            # session named in the query string. A board may only watch the
            # session running on its own board, in its own tenant.
            from app.core.tenancy.websocket_auth import session_is_visible, user_tenant

            caller_tenant = await user_tenant(str(user_id))
            if not await session_is_visible(
                query_session_id, tenant_id=caller_tenant, board_id=str(user_id)
            ):
                await websocket.close(code=1008, reason="Session not accessible")
                logger.warning(
                    "WS AUTH FAILED: board=%s may not watch session=%s",
                    user_id,
                    query_session_id,
                )
                return

            manager.join_room(websocket, f"attendance:{query_session_id}")
            logger.info("WS JOINED ROOM: board=%s room=attendance:%s", user_id, query_session_id)

            board_id = None
            try:
                from app.core.redis import redis_client as ws_redis

                if ws_redis:
                    auth_raw = await ws_redis.get(f"session_auth:{query_session_id}")
                    if auth_raw:
                        auth_data = json.loads(auth_raw)
                        board_id = auth_data.get("smartboard_id")
            except Exception:
                logger.warning("Failed to look up board_id for session=%s", query_session_id)

            board_room_id = board_id or user_id
            manager.join_room(websocket, f"board:{board_room_id}")
            if board_id:
                manager.join_room(websocket, f"board:{user_id}")
                logger.info(
                    "WS JOINED ROOM: board=%s rooms=board:%s + board:%s", user_id, board_id, user_id
                )
            else:
                logger.info("WS JOINED ROOM: board=%s room=board:%s (fallback)", user_id, user_id)

            await _send_board_sync(websocket, query_session_id)
        else:
            # Idle board (connected without a class session): still join its
            # private room so board-targeted events (commands, notifications,
            # update_available) reach it. Previously such boards joined no
            # board room at all and every broadcast missed them.
            manager.join_room(websocket, f"board:{user_id}")
            logger.info("WS JOINED ROOM: board=%s room=board:%s (idle)", user_id, user_id)

    elif can_join_admin_rooms(role, ws_permissions):
        manager.join_global(websocket, "admin_heatmap")
        logger.info("WS JOINED ROOM: admin=%s room=admin_heatmap", user_id)

    # ── Event loop ────────────────────────────────────────────────────
    try:
        while True:
            data = await websocket.receive_text()
            try:
                message = json.loads(data)
            except (json.JSONDecodeError, ValueError):
                continue
            msg_type = message.get("type")

            if msg_type == "ping":
                await websocket.send_json({"type": "pong"})

            elif msg_type == "join_session" and role == "faculty":
                join_session_id = message.get("session_id")
                if join_session_id:
                    # SMARTBOARD-003: a mid-socket join must repeat the
                    # visibility check done when the socket first opened.
                    from app.core.tenancy.websocket_auth import session_is_visible, user_tenant

                    caller_tenant = await user_tenant(str(user_id))
                    if not await session_is_visible(join_session_id, tenant_id=caller_tenant):
                        await websocket.send_json(
                            {"type": "error", "error_code": "SESSION_NOT_ACCESSIBLE"}
                        )
                        continue
                    manager.join_room(websocket, f"attendance:{join_session_id}")
                    logger.info(
                        "WS JOINED ROOM (late): faculty=%s room=attendance:%s",
                        faculty_id,
                        join_session_id,
                    )
                    await _send_faculty_sync(websocket, join_session_id)

            elif msg_type == "mark_attendance" and role == "faculty":
                student_id = message.get("student_id")
                if not student_id:
                    await websocket.send_json(
                        {
                            "type": "mark_attendance_ack",
                            "success": False,
                            "error": "MISSING_STUDENT_ID",
                        }
                    )
                    continue

                try:
                    from app.services.attendance.faculty_manual_service import (
                        FacultyManualAttendanceService,
                    )

                    service = FacultyManualAttendanceService()
                    faculty_email = message.get("faculty_email", faculty_id)
                    result = await service.mark_manual(
                        session_id=query_session_id or message.get("session_id", ""),
                        student_id=student_id,
                        faculty_id=str(faculty_id),
                        faculty_email=faculty_email,
                    )
                    await websocket.send_json(
                        {
                            "type": "mark_attendance_ack",
                            "success": True,
                            "student_id": student_id,
                            "data": result,
                        }
                    )
                except Exception as e:
                    logger.warning("Faculty mark failed: %s", e)
                    await websocket.send_json(
                        {
                            "type": "mark_attendance_ack",
                            "success": False,
                            "student_id": student_id,
                            "error": str(e),
                        }
                    )

            elif msg_type == "state_request" and role == "student":
                logger.debug("WS: state_request from student %s", user_id)
                await _send_current_session_state(websocket, str(section_id))

            elif msg_type == "attendance_submit" and role in ("board", "smartboard", "faculty"):
                sess_id = query_session_id or message.get("session_id")
                board_identity = user_id if role in ("board", "smartboard") else None
                await _handle_attendance_submit(websocket, message, sess_id, board_identity)

            elif msg_type == "attendance_save_draft" and role in ("board", "smartboard", "faculty"):
                sess_id = query_session_id or message.get("session_id")
                board_identity = user_id if role in ("board", "smartboard") else None
                await _handle_attendance_save_draft(websocket, message, sess_id, board_identity)

            elif msg_type == "attendance_tap" and role in ("board", "smartboard"):
                sess_id = query_session_id or message.get("session_id")
                await _handle_attendance_tap(websocket, message, sess_id, user_id)

            elif msg_type == "UPDATE_VERIFIED" and role in ("board", "smartboard"):
                await _handle_update_verified(websocket, message, user_id)

            elif role in ("student", "smartboard", "board"):
                logger.debug("WS: ignoring message type=%s from %s (read-only)", msg_type, role)

    except WebSocketDisconnect as e:
        logger.info("WS DISCONNECT: user=%s role=%s code=%d", user_id, role, e.code)
        manager.disconnect(websocket)
    except Exception as e:
        logger.error("WS error for %s: %s", user_id, e)
        logger.info("WS DISCONNECT: user=%s role=%s (error)", user_id, role)
        manager.disconnect(websocket)


async def _resolve_faculty_session(faculty_id: str) -> str | None:
    """Find the most relevant active/preparing session for a faculty member.

    Scans the active_sessions SET in Redis and matches against faculty_id
    stored in the session hash. Validates that the session's slot is still
    current (within time window with grace period) before returning it.

    The SET is namespaced per campus, and the session hash carries the
    owning ``institution_id``, so the scan can only ever see this
    campus's sessions.
    """
    try:
        from app.core.redis import redis_client, tenant_key
        from app.services.runtime_state_store import ACTIVE_SESSIONS_SET

        if redis_client:
            active_ids = cast(
                set[bytes], await redis_client.smembers(tenant_key(ACTIVE_SESSIONS_SET))
            )  # type: ignore
            for sid in active_ids:
                sid_str = sid.decode() if isinstance(sid, bytes) else sid
                session_data = cast(
                    dict[bytes, bytes], await redis_client.hgetall(f"session:{sid_str}")
                )  # type: ignore
                if session_data:
                    raw = session_data.get(b"faculty_id") or session_data.get("faculty_id")
                    if raw:
                        fac_id_str = raw.decode() if isinstance(raw, bytes) else raw
                        if fac_id_str == faculty_id:
                            # Validate slot is still current
                            slot_raw = session_data.get(b"slot_id") or session_data.get("slot_id")
                            if slot_raw:
                                slot_id = (
                                    slot_raw.decode() if isinstance(slot_raw, bytes) else slot_raw
                                )
                                try:
                                    from app.api.v1.session import _is_slot_current

                                    if not await _is_slot_current(slot_id):
                                        logger.info(
                                            "WS RESOLVE: skipping stale session %s (slot %s expired)",
                                            sid_str,
                                            slot_id,
                                        )
                                        continue
                                except Exception as e:
                                    logger.debug(
                                        "WS RESOLVE: slot validation error for %s: %s", sid_str, e
                                    )
                            return sid_str
    except Exception:
        logger.debug("Redis active session lookup failed for faculty %s", faculty_id)

    return None


# ── State sync helpers ───────────────────────────────────────────────


async def _send_current_session_state(websocket: WebSocket, section_id: str) -> None:
    """Reply to a student's state_request with the current session state."""
    try:
        from app.services.runtime_state_store import runtime_state_store

        # Namespaced per campus: a section code like "CSE-3A" is not
        # unique across campuses.
        session_state = await runtime_state_store.get_section_state(section_id)
        if session_state:
            session_state["event"] = "STATE_RECOVERED"
            await websocket.send_json(session_state)
            return
    except Exception:
        logger.debug("Redis state lookup failed for section %s", section_id)

    await websocket.send_json({"event": "NO_ACTIVE_SESSION"})


async def _send_faculty_sync(websocket: WebSocket, session_id: str) -> None:
    """Send initial attendance sync to a faculty client."""
    try:
        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.attendance_session import AttendanceRecord

        factory = get_session_factory()
        async with factory() as db:
            result = await db.execute(
                scope_select(select(AttendanceRecord), AttendanceRecord).where(AttendanceRecord.session_id == session_id)
            )
            pg_records = result.scalars().all()
        present_records = [r for r in pg_records if r.status == "present"]

        total_students = 0
        try:
            from app.services.runtime_state_store import runtime_state_store

            cached = await runtime_state_store.get_session_state(session_id)
            if cached and "expected_count" in cached:
                total_students = int(cached["expected_count"])
        except Exception as e:
            logger.warning("Failed to get expected count for session %s: %s", session_id, e)

        present_students = []
        for r in present_records:
            email = await resolve_student_email(r.student_id)
            present_students.append(
                {
                    "student_id": r.student_id,
                    "student_email": email,
                    "student_name": getattr(r, "student_name", "") or "",
                    "trust_score": getattr(r, "confidence_score", 100) or 100,
                    "marked_by": getattr(r, "device_id", "smartboard_tap") or "smartboard_tap",
                }
            )

        await websocket.send_json(
            {
                "event": "faculty_sync",
                "session_id": session_id,
                "total_present": len(present_students),
                "total_students": total_students,
                "present_students": present_students,
            }
        )
        logger.info(
            "faculty_sync sent for session %s (%d/%d)",
            session_id,
            len(present_students),
            total_students,
        )
    except Exception as e:
        logger.warning("Faculty sync failed for session %s: %s", session_id, e)


async def _send_board_sync(
    websocket: WebSocket, session_id: str, board_id: str | None = None
) -> None:
    """Send full state sync to a SmartBoard client."""
    try:
        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.attendance_session import AttendanceRecord

        factory = get_session_factory()
        async with factory() as db:
            result = await db.execute(
                scope_select(select(AttendanceRecord), AttendanceRecord).where(AttendanceRecord.session_id == session_id)
            )
            pg_records = result.scalars().all()
        present_records = [r for r in pg_records if r.status == "present"]

        total_students = 0
        try:
            from app.services.runtime_state_store import runtime_state_store

            cached = await runtime_state_store.get_session_state(session_id)
            if cached and "expected_count" in cached:
                total_students = int(cached["expected_count"])
        except Exception as e:
            logger.warning("Failed to get expected count for session %s: %s", session_id, e)

        present_students = []
        for r in present_records:
            email = await resolve_student_email(r.student_id)
            present_students.append(
                {
                    "student_id": r.student_id,
                    "student_email": email,
                    "student_name": getattr(r, "student_name", "") or "",
                    "trust_score": getattr(r, "confidence_score", 100) or 100,
                    "marked_by": getattr(r, "device_id", "smartboard_tap") or "smartboard_tap",
                }
            )

        # Fetch authoritative session state + version
        from app.repositories.session_repository import SessionRepository

        session = await SessionRepository().find_one(id=session_id)
        state = session.status if session else "ACTIVE"
        version = session.version if session else 0

        sync_payload = build_full_state_sync_payload(
            session_id=session_id,
            total_present=len(present_students),
            total_students=total_students,
            present_students=present_students,
            state=state,
            version=version,
        )

        # Include the current board event sequence so the client can detect gaps.
        if board_id:
            try:
                from app.core.redis import redis_client

                if redis_client:
                    board_seq_raw = await redis_client.get(f"ws:seq:{board_id}")
                    if board_seq_raw:
                        sync_payload["event_seq"] = int(board_seq_raw)
            except Exception:
                pass

        await websocket.send_json(sync_payload)
        logger.info(
            "full_state_sync sent to board for session %s (%d present) state=%s v=%d",
            session_id,
            len(present_students),
            state,
            version,
        )
    except Exception as e:
        logger.warning("Board sync failed for session %s: %s", session_id, e)


@router.websocket("/api/v1/websocket/board/{board_id}")
async def board_websocket(websocket: WebSocket, board_id: str):
    """SmartBoard Flutter client connects here with ?ticket= from POST /api/v1/websocket/ticket."""
    ticket = websocket.query_params.get("ticket")
    if not ticket:
        await websocket.accept()
        await websocket.close(code=1008, reason="Missing ticket")
        logger.warning("BOARD WS AUTH FAILED: board=%s missing ticket", board_id)
        return

    try:
        from app.core.redis import redis_client as ws_redis

        if not ws_redis:
            await websocket.accept()
            await websocket.close(code=1008, reason="Ticket auth unavailable")
            logger.warning("BOARD WS AUTH FAILED: board=%s Redis unavailable", board_id)
            return

        raw = await ws_redis.getdel(f"ws_ticket:{ticket}")
        if not raw:
            await websocket.accept()
            await websocket.close(code=1008, reason="Invalid or expired ticket")
            logger.warning("BOARD WS AUTH FAILED: board=%s invalid ticket", board_id)
            return

        ticket_data = json.loads(raw)
        role = ticket_data.get("role", "board")
        user_id = ticket_data.get("user_id", "")
        ticket_board_id = ticket_data.get("board_id", "")
        session_id = ticket_data.get("session_id", "")

        if role not in ("board", "smartboard"):
            await websocket.accept()
            await websocket.close(code=1008, reason=f"Invalid role: {role}")
            logger.warning("BOARD WS AUTH FAILED: board=%s role=%s", board_id, role)
            return

        # Validate that URL board_id matches ticket board_id (prevents cross-board subscription)
        effective_board_id = ticket_board_id or user_id
        if effective_board_id and effective_board_id != board_id:
            await websocket.accept()
            await websocket.close(code=1008, reason="Board ID mismatch")
            logger.warning(
                "BOARD WS AUTH FAILED: board=%s ticket_board_id=%s user_id=%s mismatch",
                board_id,
                ticket_board_id,
                user_id,
            )
            return

        # The session the ticket names must be running on THIS board and in
        # the board's own tenant. A client-supplied session_id would
        # otherwise let one tenant read another tenant's roster.
        if session_id:
            from app.core.tenancy.websocket_auth import session_is_visible, user_tenant

            caller_tenant = await user_tenant(user_id)
            if not await session_is_visible(
                session_id, tenant_id=caller_tenant, board_id=board_id
            ):
                await websocket.accept()
                await websocket.close(code=1008, reason="Session not accessible")
                logger.warning(
                    "BOARD WS AUTH FAILED: board=%s may not watch session=%s",
                    board_id,
                    session_id,
                )
                return

        logger.info("BOARD WS AUTH OK: board=%s user=%s role=%s", board_id, user_id, role)

        # Put the board's campus on the context for this socket.
        from app.core.tenancy.websocket_auth import bind_tenant_context

        await bind_tenant_context(str(user_id), role)

        await manager.connect(websocket)
        manager.join_room(websocket, f"board:{board_id}")

        # Track board presence in Redis with a unique connection token so
        # the finally block only deletes THIS connection's key (not a newer
        # connection's key from a reconnect race).
        _presence_token = uuid4().hex[:12]
        presence_key = f"presence:board:{board_id}"
        try:
            presence_data = json.dumps(
                {
                    "board_id": board_id,
                    "session_id": session_id or "",
                    "role": role,
                    "token": _presence_token,
                }
            )
            await ws_redis.setex(presence_key, 300, presence_data)
        except Exception as e:
            logger.warning("BOARD WS presence set failed: %s", e)

        if session_id:
            manager.join_room(websocket, f"attendance:{session_id}")
            logger.info(
                "BOARD WS JOINED: board=%s rooms=board:%s + attendance:%s",
                board_id,
                board_id,
                session_id,
            )
            await _send_board_sync(websocket, session_id, board_id=board_id)
            # Broadcast board_online to faculty room
            try:
                from app.repositories.session_repository import SessionRepository
                from app.services.system.broadcast_helper import build_board_status_payload

                sess = await SessionRepository().find_one(id=session_id)
                if sess and sess.faculty_id:
                    payload = build_board_status_payload(
                        board_id=board_id, status="online", session_id=session_id
                    )
                    await manager.broadcast_to_faculty(sess.faculty_id, payload)
                    logger.info(
                        "BOARD ONLINE: board=%s -> faculty=%s session=%s",
                        board_id,
                        sess.faculty_id,
                        session_id,
                    )
            except Exception as e:
                logger.warning("BOARD WS online broadcast failed: %s", e)
        else:
            # Auto-discover active session from Redis
            discovered_session = None
            try:
                raw = await ws_redis.get(f"board:session:{board_id}")
                if raw:
                    data = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
                    discovered_session = data.get("session_id")
                    session_status = data.get("status")
                    if discovered_session and session_status in ("active", "igniting"):
                        session_id = discovered_session
                        manager.join_room(websocket, f"attendance:{session_id}")
                        logger.info(
                            "BOARD WS AUTO-JOINED: board=%s attendance:%s", board_id, session_id
                        )
                        await _send_board_sync(websocket, session_id, board_id=board_id)
            except Exception as e:
                logger.warning("BOARD WS auto-join failed for board=%s: %s", board_id, e)

            if not session_id:
                logger.info(
                    "BOARD WS JOINED: board=%s room=board:%s (no session)", board_id, board_id
                )
                await websocket.send_json({"type": "board_connected", "board_id": board_id})

        try:
            while True:
                data = await websocket.receive_text()
                try:
                    message = json.loads(data)
                except (json.JSONDecodeError, ValueError) as e:
                    logger.warning("BOARD WS bad JSON from board=%s: %s", board_id, e)
                    continue
                msg_type = message.get("type")

                if msg_type == "ping":
                    await websocket.send_json({"type": "pong"})
                    # Refresh presence TTL on every ping
                    try:
                        presence_key = f"presence:board:{board_id}"
                        await ws_redis.expire(presence_key, 300)
                    except Exception as e:
                        logger.warning("BOARD WS presence TTL refresh failed: %s", e)

                elif msg_type == "attendance_submit":
                    sess_id = session_id or message.get("session_id")
                    await _handle_attendance_submit(websocket, message, sess_id, board_id)

                elif msg_type == "attendance_save_draft":
                    sess_id = session_id or message.get("session_id")
                    await _handle_attendance_save_draft(websocket, message, sess_id, board_id)

                elif msg_type == "attendance_tap":
                    sess_id = session_id or message.get("session_id")
                    await _handle_attendance_tap(websocket, message, sess_id, board_id)

                elif msg_type == "UPDATE_VERIFIED":
                    await _handle_update_verified(websocket, message, board_id)

                elif msg_type == "join_session":
                    sid = message.get("session_id") or ""
                    if not sid:
                        logger.warning(
                            "BOARD WS join_session: board=%s missing session_id", board_id
                        )
                        continue
                    try:
                        from app.repositories.session_repository import SessionRepository

                        sess = await SessionRepository().find_one(id=sid)
                        if not sess:
                            logger.warning(
                                "BOARD WS join_session: board=%s session=%s not found",
                                board_id,
                                sid,
                            )
                            continue
                        # SMARTBOARD-003: a board may only join its own session.
                        from app.services.board.board_mark_service import BoardMarkService

                        try:
                            await BoardMarkService.assert_board_session_binding(sess, board_id)
                        except ValueError as exc:
                            logger.warning(
                                "BOARD WS join_session denied: board=%s session=%s reason=%s",
                                board_id,
                                sid,
                                exc,
                            )
                            await websocket.send_json(
                                {"type": "error", "error_code": str(exc)}
                            )
                            continue
                        session_id = sid
                        manager.join_room(websocket, f"attendance:{session_id}")
                        try:
                            presence_key = f"presence:board:{board_id}"
                            presence_data = json.dumps(
                                {
                                    "board_id": board_id,
                                    "session_id": session_id,
                                    "role": "board",
                                    "token": _presence_token,
                                }
                            )
                            await ws_redis.setex(presence_key, 300, presence_data)
                        except Exception as e:
                            logger.warning("BOARD WS presence update failed: %s", e)
                        logger.info(
                            "BOARD WS JOINED SESSION: board=%s attendance:%s",
                            board_id,
                            session_id,
                        )
                        await _send_board_sync(websocket, session_id, board_id=board_id)
                    except Exception as e:
                        logger.warning(
                            "BOARD WS join_session failed: board=%s error=%s", board_id, e
                        )

        except WebSocketDisconnect as e:
            logger.info("BOARD WS DISCONNECTED: board=%s code=%d", board_id, e.code)
            # Broadcast board_offline to faculty room
            if session_id:
                try:
                    from app.repositories.session_repository import SessionRepository
                    from app.services.system.broadcast_helper import build_board_status_payload

                    sess = await SessionRepository().find_one(id=session_id)
                    if sess and sess.faculty_id:
                        payload = build_board_status_payload(
                            board_id=board_id, status="offline", session_id=session_id
                        )
                        await manager.broadcast_to_faculty(sess.faculty_id, payload)
                        logger.info(
                            "BOARD OFFLINE: board=%s -> faculty=%s session=%s",
                            board_id,
                            sess.faculty_id,
                            session_id,
                        )
                except Exception as e:
                    logger.warning("BOARD WS offline broadcast failed: %s", e)
        except Exception as e:
            logger.warning("BOARD WS ERROR: board=%s %s", board_id, e)
        finally:
            manager.disconnect(websocket)
            # Only remove presence key if this connection still owns it.
            # A newer connection may have overwritten it with a different token.
            try:
                raw_presence = await ws_redis.get(presence_key)
                if raw_presence:
                    pdata = json.loads(
                        raw_presence.decode() if isinstance(raw_presence, bytes) else raw_presence
                    )
                    if pdata.get("token") == _presence_token:
                        await ws_redis.delete(presence_key)
            except Exception:
                pass

    except Exception as e:
        logger.error("BOARD WS AUTH FAILED: board=%s error=%s", board_id, e)
        try:
            await websocket.accept()
            await websocket.close(code=1008, reason=f"Auth error: {str(e)}")
        except Exception as inner_e:
            logger.warning("BOARD WS failed to accept before close: %s", inner_e)


async def _handle_attendance_submit(
    websocket: WebSocket,
    message: dict,
    session_id: str | None = None,
    authenticated_board_id: str | None = None,
) -> None:
    """Process attendance_submit via BoardMarkService.

    Called from any WebSocket handler (session, board, or unified) when a
    board client sends an ``attendance_submit`` message.

    Writes to AttendanceRecord (PostgreSQL) — same correct table as faculty
    manual marks — instead of the old SessionAttendee path.
    """
    sid = message.get("session_id", session_id)
    if not sid:
        await websocket.send_json(
            {
                "type": "attendance_submit_ack",
                "success": False,
                "error": "MISSING_SESSION_ID",
            }
        )
        return

    present_ids = message.get("present_emails", message.get("present_students", []))
    absent_ids = message.get("absent_emails", message.get("absent_students", []))

    if not isinstance(present_ids, list) or not isinstance(absent_ids, list):
        await websocket.send_json(
            {
                "type": "attendance_submit_ack",
                "success": False,
                "error": "INVALID_PAYLOAD",
                "message": "present and absent lists must be arrays",
            }
        )
        return

    # SMARTBOARD-003: board identity comes from the authenticated socket,
    # never from the client message. Faculty callers (no board identity) keep
    # the legacy device label only for the audit trail.
    board_id = authenticated_board_id or message.get("board_id", "smartboard")

    try:
        from app.services.board.board_mark_service import BoardMarkService

        mark_kwargs = {
            "session_id": sid,
            "present_student_ids": present_ids,
            "absent_student_ids": absent_ids,
            "board_id": board_id,
        }
        if authenticated_board_id:
            mark_kwargs["enforce_binding"] = True
        result = await BoardMarkService.mark_students(**mark_kwargs)

        await websocket.send_json(
            {
                "type": "attendance_submit_ack",
                "success": result.get("success", True),
                "session_id": sid,
                "present": result["present"],
                "absent": result["absent"],
                "requested_total": result.get("requested_total", 0),
                "failed_count": result.get("failed_count", 0),
            }
        )

        logger.info(
            "WS attendance submitted: session=%s present=%d absent=%d failed=%d",
            sid,
            result["present"],
            result["absent"],
            result.get("failed_count", 0),
        )

    except ValueError as e:
        error_code = str(e)
        await websocket.send_json(
            {
                "type": "attendance_submit_ack",
                "success": False,
                "error": error_code,
            }
        )
    except Exception as e:
        logger.warning("Attendance submit failed: %s", e)
        await websocket.send_json(
            {
                "type": "attendance_submit_ack",
                "success": False,
                "error": "INTERNAL_ERROR",
            }
        )


async def _handle_attendance_save_draft(
    websocket: WebSocket,
    message: dict,
    session_id: str | None = None,
    authenticated_board_id: str | None = None,
) -> None:
    """Process attendance_save_draft — writes records without finalizing.

    Same payload format as attendance_submit, but calls mark_students()
    with finalize=False so the session remains editable.
    """
    sid = message.get("session_id", session_id)
    if not sid:
        await websocket.send_json(
            {
                "type": "attendance_save_draft_ack",
                "success": False,
                "error": "MISSING_SESSION_ID",
            }
        )
        return

    present_ids = message.get("present_emails", message.get("present_students", []))
    absent_ids = message.get("absent_emails", message.get("absent_students", []))

    if not isinstance(present_ids, list) or not isinstance(absent_ids, list):
        await websocket.send_json(
            {
                "type": "attendance_save_draft_ack",
                "success": False,
                "error": "INVALID_PAYLOAD",
                "message": "present and absent lists must be arrays",
            }
        )
        return

    # SMARTBOARD-003: never trust a client-supplied board_id on a board socket.
    board_id = authenticated_board_id or message.get("board_id", "smartboard")

    try:
        from app.services.board.board_mark_service import BoardMarkService

        mark_kwargs = {
            "session_id": sid,
            "present_student_ids": present_ids,
            "absent_student_ids": absent_ids,
            "board_id": board_id,
            "finalize": False,
        }
        if authenticated_board_id:
            mark_kwargs["enforce_binding"] = True
        result = await BoardMarkService.mark_students(**mark_kwargs)

        await websocket.send_json(
            {
                "type": "attendance_save_draft_ack",
                "success": result.get("success", True),
                "session_id": sid,
                "present": result["present"],
                "absent": result["absent"],
                "requested_total": result.get("requested_total", 0),
                "failed_count": result.get("failed_count", 0),
            }
        )

        logger.info(
            "WS attendance draft saved: session=%s present=%d absent=%d failed=%d",
            sid,
            result["present"],
            result["absent"],
            result.get("failed_count", 0),
        )

    except ValueError as e:
        error_code = str(e)
        await websocket.send_json(
            {
                "type": "attendance_save_draft_ack",
                "success": False,
                "error": error_code,
            }
        )
    except Exception as e:
        logger.warning("Attendance save draft failed: %s", e)
        await websocket.send_json(
            {
                "type": "attendance_save_draft_ack",
                "success": False,
                "error": "INTERNAL_ERROR",
            }
        )


async def _handle_attendance_tap(
    websocket: WebSocket,
    message: dict,
    session_id: str | None = None,
    authenticated_board_id: str | None = None,
) -> None:
    """Process attendance_tap — individual SmartBoard tap, persisted immediately.

    Each tap writes one record to AttendanceRecord and broadcasts
    student_verified so the faculty app sees the update in real-time.
    """
    sid = message.get("session_id", session_id)
    student_id = message.get("student_id") or message.get("email")
    card_uid = message.get("card_uid")

    # RFID tap: the board may send the chip UID instead of a student id.
    # Resolve it through the registry before any attendance row is written.
    if card_uid:
        try:
            from app.core.database import get_session_factory
            from app.modules.rfid.registry import RfidRegistryService

            expected_tenant = message.get("institution_id") or websocket.query_params.get(
                "institution_id"
            )
            async with get_session_factory()() as session:
                # A UID is global; the tap's tenant must come from the caller's
                # session (or an explicit claimed tenant), never from the card.
                if not expected_tenant and sid:
                    from sqlalchemy import select as _select

                    from app.models.attendance_session import AttendanceSession

                    expected_tenant = (
                        await session.execute(
                            _select(AttendanceSession.institution_id).where(
                                AttendanceSession.id == sid
                            )
                        )
                    ).scalar_one_or_none()
                # Board requests have no user TenantContext: bind the session
                # before any tenant-scoped RFID query (RLS backstop).
                from app.core.database import bind_session_tenant

                await bind_session_tenant(session, expected_tenant)
                identity = await RfidRegistryService.lookup_any(session, card_uid)
            if not identity.get("active"):
                await websocket.send_json(
                    {
                        "type": "attendance_tap_ack",
                        "success": False,
                        "error": "CARD_INACTIVE",
                        "message": f"Card is {identity.get('reason', 'inactive')}",
                    }
                )
                return
            if (
                not expected_tenant
                or not identity.get("institution_id")
                or str(identity["institution_id"]) != str(expected_tenant)
            ):
                await websocket.send_json(
                    {
                        "type": "attendance_tap_ack",
                        "success": False,
                        "error": "CARD_WRONG_TENANT",
                        "message": "Card does not belong to this institution",
                    }
                )
                return
            resolved_person = identity["person_id"]
            if student_id and student_id != resolved_person:
                await websocket.send_json(
                    {
                        "type": "attendance_tap_ack",
                        "success": False,
                        "error": "CARD_MISMATCH",
                        "message": "Card does not belong to the supplied student",
                    }
                )
                return
            student_id = resolved_person
        except Exception as exc:  # malformed UID / registry unavailable
            logger.warning("RFID tap resolution failed: %s", exc)
            await websocket.send_json(
                {
                    "type": "attendance_tap_ack",
                    "success": False,
                    "error": "INVALID_CARD",
                    "message": "Could not resolve card UID",
                }
            )
            return

    if not sid or not student_id:
        await websocket.send_json(
            {
                "type": "attendance_tap_ack",
                "success": False,
                "error": "MISSING_FIELDS",
                "message": "session_id and student_id are required",
            }
        )
        return

    status = message.get("status", "present")
    # SMARTBOARD-003: board identity from the authenticated socket only.
    board_id = authenticated_board_id or message.get("board_id", "smartboard")

    if authenticated_board_id:
        try:
            from app.repositories.session_repository import SessionRepository
            from app.services.board.board_mark_service import BoardMarkService

            sess = await SessionRepository().find_one(id=sid)
            if not sess:
                await websocket.send_json(
                    {"type": "attendance_tap_ack", "success": False, "error": "SESSION_NOT_FOUND"}
                )
                return
            await BoardMarkService.assert_board_session_binding(sess, authenticated_board_id)
        except ValueError as exc:
            await websocket.send_json(
                {"type": "attendance_tap_ack", "success": False, "error": str(exc)}
            )
            return

    try:
        from app.repositories.attendance_repository import AttendanceRepository
        from app.services.system.broadcast_helper import build_student_verified_payload
        from app.services.system.websocket_manager import manager

        repo = AttendanceRepository()
        await repo.create_attendance_record_pg(
            session_id=sid,
            student_id=student_id,
            status=status,
            confidence_score=1.0,
            device_id=f"SMARTBOARD_{board_id}",
        )

        # Broadcast student_verified for real-time faculty app sync
        try:
            from app.repositories.user_repository import UserRepository

            user = await UserRepository().get_by_id(student_id)
            resolved_name = (
                user.name if user and hasattr(user, "name") and user.name else student_id
            )
        except Exception:
            resolved_name = student_id

        payload = build_student_verified_payload(
            student_id=student_id,
            student_name=resolved_name,
            source="smartboard_tap",
            status=status.upper() if isinstance(status, str) else "PRESENT",
        )
        await manager.broadcast_to_attendance(sid, payload)

        await websocket.send_json(
            {
                "type": "attendance_tap_ack",
                "success": True,
                "student_id": student_id,
                "status": status,
            }
        )

        logger.debug("Board tap: student=%s session=%s status=%s", student_id, sid, status)

    except Exception as e:
        logger.warning("Attendance tap failed for %s: %s", student_id, e)
        await websocket.send_json(
            {
                "type": "attendance_tap_ack",
                "success": False,
                "student_id": student_id,
                "error": str(e),
            }
        )


async def _handle_update_verified(
    websocket: WebSocket,
    message: dict,
    authenticated_board_id: str | None,
) -> None:
    """Persist and fan out SmartBoard first-boot update verification."""
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.board_profile import BoardProfile
    from app.models.board_update_log import BoardUpdateLog

    board_id = authenticated_board_id or message.get("board_id")
    current_version = str(
        message.get("current_version") or message.get("target_version") or "unknown"
    )
    previous_version = message.get("previous_version")
    verified_at = datetime.now(UTC)

    if not board_id:
        await websocket.send_json(
            {
                "type": "UPDATE_VERIFIED_ACK",
                "success": False,
                "error": "MISSING_BOARD_ID",
            }
        )
        return

    factory = get_session_factory()
    async with factory() as db:
        result = await db.execute(scope_select(select(BoardProfile), BoardProfile).where(BoardProfile.user_id == board_id))
        profile = result.scalar_one_or_none()
        if profile:
            profile.app_version = current_version[:20]
            profile.status = "active"
            profile.screen_state = "updated"
            profile.last_heartbeat_at = verified_at
            profile.updated_at = verified_at.replace(tzinfo=None)

        db.add(
            BoardUpdateLog(
                board_id=board_id,
                current_version=current_version[:20],
                previous_version=str(previous_version)[:20] if previous_version else None,
                status="verified",
                stable_startups=1,
                rollback_count=0,
                recorded_at=verified_at,
            )
        )
        await db.commit()

    payload = {
        "type": "SMARTBOARD_UPDATE_VERIFIED",
        "event_type": "SMARTBOARD_UPDATE_VERIFIED",
        "board_id": board_id,
        "current_version": current_version,
        "previous_version": previous_version,
        "verified_at": verified_at.isoformat(),
        "status": "verified",
    }
    await manager.broadcast_to_global("admin_heatmap", payload)
    await websocket.send_json(
        {
            "type": "UPDATE_VERIFIED_ACK",
            "success": True,
            "board_id": board_id,
            "current_version": current_version,
            "verified_at": verified_at.isoformat(),
        }
    )
    logger.info(
        "UPDATE_VERIFIED board=%s version=%s previous=%s",
        board_id,
        current_version,
        previous_version,
    )


@router.websocket("/api/v1/websocket/session/{session_id}")
async def session_websocket(websocket: WebSocket, session_id: str):
    """Session-level WebSocket — clients connect to monitor a specific session.

    Query params:
      ticket  — short-lived ticket from POST /api/v1/websocket/ticket
    """
    ticket = websocket.query_params.get("ticket")
    if not ticket:
        await websocket.accept()
        await websocket.close(code=1008, reason="Missing ticket")
        logger.warning("SESSION WS AUTH FAILED: missing ticket session=%s", session_id)
        return

    try:
        from app.core.redis import redis_client as ws_redis

        if not ws_redis:
            await websocket.accept()
            await websocket.close(code=1008, reason="Ticket auth unavailable")
            logger.warning("SESSION WS AUTH FAILED: Redis unavailable session=%s", session_id)
            return

        raw = await ws_redis.getdel(f"ws_ticket:{ticket}")
        if not raw:
            await websocket.accept()
            await websocket.close(code=1008, reason="Invalid or expired ticket")
            logger.warning("SESSION WS AUTH FAILED: invalid ticket session=%s", session_id)
            return

        ticket_data = json.loads(raw)
        role = ticket_data.get("role", "board")
        user_id = ticket_data.get("user_id", "")
        ticket_session_id = ticket_data.get("session_id", "")

        if role not in ("board", "smartboard", "faculty"):
            await websocket.accept()
            await websocket.close(code=1008, reason=f"Invalid role: {role}")
            logger.warning("SESSION WS AUTH FAILED: session=%s role=%s", session_id, role)
            return

        # The session in the URL must be the session the ticket was issued
        # for. Without this, any valid ticket unlocks any session's roster.
        if ticket_session_id and str(ticket_session_id) != str(session_id):
            await websocket.accept()
            await websocket.close(code=1008, reason="Session mismatch")
            logger.warning(
                "SESSION WS AUTH FAILED: url_session=%s ticket_session=%s mismatch",
                session_id,
                ticket_session_id,
            )
            return

        # And it must be in the caller's own tenant.
        from app.core.tenancy.websocket_auth import session_is_visible, user_tenant

        caller_tenant = await user_tenant(user_id)
        if not await session_is_visible(session_id, tenant_id=caller_tenant):
            await websocket.accept()
            await websocket.close(code=1008, reason="Session not accessible")
            logger.warning(
                "SESSION WS AUTH FAILED: user=%s may not watch session=%s",
                user_id,
                session_id,
            )
            return

        logger.info("SESSION WS AUTH OK: user=%s role=%s session=%s", user_id, role, session_id)

        # Put the caller's campus on the context for this socket.
        from app.core.tenancy.websocket_auth import bind_tenant_context

        await bind_tenant_context(str(user_id), role)

        await manager.connect(websocket)
        manager.join_room(websocket, f"attendance:{session_id}")
        logger.info("SESSION WS JOINED: room=attendance:%s", session_id)
        await _send_board_sync(websocket, session_id)

        try:
            while True:
                data = await websocket.receive_text()
                try:
                    message = json.loads(data)
                except (json.JSONDecodeError, ValueError):
                    continue
                msg_type = message.get("type")

                if msg_type == "ping":
                    await websocket.send_json({"type": "pong"})

                elif msg_type == "join_session":
                    logger.debug("SESSION WS: already joined attendance:%s", session_id)

                elif msg_type == "attendance_submit":
                    await _handle_attendance_submit(websocket, message, session_id)

                elif msg_type == "attendance_save_draft":
                    await _handle_attendance_save_draft(websocket, message, session_id)

                elif msg_type == "attendance_tap":
                    await _handle_attendance_tap(websocket, message, session_id)

        except WebSocketDisconnect as e:
            logger.info("SESSION WS DISCONNECTED: session=%s code=%d", session_id, e.code)
        except Exception as e:
            logger.warning("SESSION WS ERROR: session=%s %s", session_id, e)
        finally:
            manager.disconnect(websocket)

    except Exception as e:
        logger.error("SESSION WS AUTH FAILED: session=%s error=%s", session_id, e)
        try:
            await websocket.accept()
            await websocket.close(code=1008, reason=f"Auth error: {str(e)}")
        except Exception as inner_e:
            logger.warning("SESSION WS failed to accept before close: %s", inner_e)


async def _redeem_ws_ticket(ticket: str) -> dict | None:
    """Redeem a single-use WS ticket -> resolved principal dict or None.

    QE-002: validates expiry/purpose, re-resolves the principal from the
    database and requires role + tenant to still match the ticket (fails
    closed on any mismatch). Ticket values are never logged. Legacy
    (pre-v2) board tickets skip DB re-resolution for transition
    compatibility — they are board-purpose only by construction.
    """

    try:
        from app.core.redis import redis_client as ws_redis
    except Exception:
        return None
    if not ws_redis:
        return None
    try:
        raw = await ws_redis.getdel(f"ws_ticket:{ticket}")
    except Exception:
        return None
    if not raw:
        return None
    try:
        payload = validate_ticket_payload(json.loads(raw))
    except (TicketError, ValueError, TypeError):
        return None

    purpose = payload.get("purpose", "")
    session_id = payload.get("session_id", "") or ""
    ticket_user_id = payload.get("user_id", "") or ""
    ticket_role = payload.get("role", "") or ""
    board_id = payload.get("board_id") or ticket_user_id

    if payload.get("legacy"):
        return {
            "user_id": ticket_user_id,
            "role": ticket_role,
            "tenant_id": "",
            "section_id": None,
            "faculty_id": ticket_user_id if ticket_role == "faculty" else None,
            "purpose": purpose,
            "session_id": session_id,
            "board_id": board_id,
        }

    uid = payload.get("uid", "") or ""
    ticket_tenant = payload.get("tenant_id", "") or ""

    if not ticket_tenant:
        # Platform principal: must still be an active platform admin.
        if purpose != "web" or not uid or ticket_role != "super_admin":
            return None
        from app.core.tenancy.platform_auth import resolve_platform_admin

        try:
            admin = await resolve_platform_admin(uid)
        except Exception:
            return None
        if admin is None:
            return None
        return {
            "user_id": ticket_user_id,
            "role": ticket_role,
            "tenant_id": "",
            "section_id": None,
            "faculty_id": None,
            "purpose": purpose,
            "session_id": session_id,
            "board_id": None,
        }

    user_repo = UserRepository()
    user_doc = None
    with system_context("ws-auth-ticket"):
        if uid:
            user_doc = await user_repo.get_user_by_firebase_uid(uid)
        if not user_doc and ticket_user_id:
            from app.core.database import get_session_factory
            from app.models.user import User

            # The ticket is minted server-side from the authenticated Firebase
            # connection. Scope the fallback read to that tenant; never fetch a
            # tenant-owned row by primary key across the tenant boundary.
            set_tenant_context(
                TenantContext(
                    tenant_id=ticket_tenant,
                    user_id=ticket_user_id,
                    role=ticket_role,
                )
            )
            factory = get_session_factory()
            async with factory() as s:
                stmt = scope_select(select(User), User).where(User.id == ticket_user_id)
                user_doc = (await s.execute(stmt)).scalar_one_or_none()
    if not user_doc:
        return None
    if (getattr(user_doc, "role", "") or "") != ticket_role:
        return None
    if str(getattr(user_doc, "institution_id", "") or "") != str(ticket_tenant):
        return None
    section_id = getattr(user_doc, "section_id", "") or None
    if ticket_role == "student" and not section_id:
        return None
    resolved_id = getattr(user_doc, "id", "") or ticket_user_id
    return {
        "user_id": resolved_id,
        "role": ticket_role,
        "tenant_id": ticket_tenant,
        "section_id": section_id,
        "faculty_id": resolved_id if ticket_role == "faculty" else None,
        "purpose": purpose,
        "session_id": session_id,
        "board_id": board_id if purpose == "board" else None,
    }


