"""Session recovery helpers for late-joining WebSocket/REST clients."""

import json
import logging
from datetime import UTC, datetime
from typing import Any

from app.core.constants import SessionStatus
from app.services.system.broadcast_helper import build_section_event

logger = logging.getLogger(__name__)


def _decode_mapping(data: dict[Any, Any]) -> dict[str, Any]:
    return {
        k.decode() if isinstance(k, bytes) else str(k): v.decode() if isinstance(v, bytes) else v
        for k, v in data.items()
    }


def _status_to_section_event(status: str) -> str:
    normalized = (status or "").upper()
    if normalized == SessionStatus.ACTIVE:
        return "attendance_open"
    if normalized == SessionStatus.IGNITING:
        return "session_igniting"
    if normalized == SessionStatus.PREPARING:
        return "session_preparing"
    if normalized in (SessionStatus.CLOSED, "ENDED", "EXPIRED", "COMPLETED"):
        return "attendance_closed"
    return "NO_ACTIVE_SESSION"


def build_section_state_from_session(session: dict[str, Any]) -> dict[str, Any]:
    status = (session.get("status") or session.get("state") or "").upper()
    event = _status_to_section_event(status)
    if event == "NO_ACTIVE_SESSION":
        return {"type": "NO_ACTIVE_SESSION", "event": "NO_ACTIVE_SESSION"}

    geofence = session.get("geofence") or {}
    if isinstance(geofence, str):
        try:
            geofence = json.loads(geofence)
        except Exception:
            geofence = {}

    return build_section_event(
        event,
        session_id=session.get("session_id") or session.get("id"),
        status=status,
        state=status,
        subject_id=session.get("subject_id")
        or session.get("course_id")
        or session.get("course_code"),
        subject_name=session.get("subject_name") or session.get("course_name"),
        faculty_id=session.get("faculty_id"),
        faculty_name=session.get("faculty_name"),
        section_id=session.get("section_id") or session.get("class_id"),
        room_number=session.get("room_number")
        or session.get("room_id")
        or session.get("classroom_id"),
        geofence_lat=session.get("lat") or geofence.get("lat"),
        geofence_lng=session.get("lng") or geofence.get("lng"),
        geofence_radius=session.get("radius")
        or geofence.get("radius")
        or geofence.get("radius_meters"),
        version=int(datetime.now(UTC).timestamp() * 1000),
    )


async def persist_section_state(section_id: str | None, session: dict[str, Any]) -> None:
    if not section_id:
        return
    try:
        from app.core.redis import redis_client, tenant_key

        if not redis_client:
            return
        payload = build_section_state_from_session(session)
        # A section code is only unique inside a campus.
        await redis_client.set(
            tenant_key(f"session:state:{section_id}"), json.dumps(payload), ex=7200
        )
    except Exception as exc:
        logger.warning("Failed to persist section state for %s: %s", section_id, exc)


async def clear_section_state(section_id: str | None, session_id: str | None = None) -> None:
    if not section_id:
        return
    try:
        from app.core.redis import redis_client, tenant_key

        if not redis_client:
            return
        payload = {
            "type": "SESSION_ENDED",
            "event": "SESSION_ENDED",
            "session_id": session_id,
            "status": SessionStatus.CLOSED,
            "state": SessionStatus.CLOSED,
            "version": int(datetime.now(UTC).timestamp() * 1000),
        }
        await redis_client.set(
            tenant_key(f"session:state:{section_id}"), json.dumps(payload), ex=600
        )
    except Exception as exc:
        logger.warning("Failed to clear section state for %s: %s", section_id, exc)


async def get_section_state(section_id: str) -> dict[str, Any]:
    """Recover current state for a section from either Redis session layout."""
    try:
        from app.core.redis import redis_client, tenant_key
        from app.services.runtime_state_store import ACTIVE_SESSIONS_SET

        if not redis_client:
            return {"type": "NO_ACTIVE_SESSION", "event": "NO_ACTIVE_SESSION"}

        cached = await redis_client.get(tenant_key(f"session:state:{section_id}"))
        if cached:
            return json.loads(cached.decode() if isinstance(cached, bytes) else cached)  # type: ignore[no-any-return]

        # Namespaced per campus: never walk another campus's sessions.
        active_ids = await redis_client.smembers(tenant_key(ACTIVE_SESSIONS_SET))  # type: ignore
        for raw_sid in active_ids or []:
            sid = raw_sid.decode() if isinstance(raw_sid, bytes) else raw_sid
            data = await redis_client.hgetall(f"session:{sid}")  # type: ignore
            if not data:
                continue
            session = _decode_mapping(data)
            session["session_id"] = sid
            if (session.get("section_id") or session.get("class_id")) == section_id:
                payload = build_section_state_from_session(session)
                await persist_section_state(section_id, session)
                return payload

        async for key in redis_client.scan_iter(tenant_key("active_session:*")):
            cached_session = await redis_client.get(key)
            if not cached_session:
                continue
            session = json.loads(
                cached_session.decode() if isinstance(cached_session, bytes) else cached_session
            )
            if (session.get("section_id") or session.get("class_id")) == section_id:
                payload = build_section_state_from_session(session)
                await persist_section_state(section_id, session)
                return payload
    except Exception as exc:
        logger.debug("Section state recovery failed for %s: %s", section_id, exc)

    return {"type": "NO_ACTIVE_SESSION", "event": "NO_ACTIVE_SESSION"}
