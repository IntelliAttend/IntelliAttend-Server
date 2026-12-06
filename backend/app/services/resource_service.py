import json
import logging
from datetime import UTC, datetime
from datetime import date as DateType
from typing import Any

from sqlalchemy import func, select, update

from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.audit import record_tenant_audit
from app.core.tenancy.repository import scope_select
from app.models.artifact import Artifact
from app.models.resource import Resource
from app.services.storage.r2_client import (
    compute_sha256,
    delete_from_r2,
    generate_presigned_url,
)
from app.services.storage.resource_cache_service import invalidate_resource_cache
from app.services.system.broadcast_helper import build_resource_ready_payload

logger = logging.getLogger(__name__)


def _permitted(permissions: set[str] | frozenset[str], permission: Permission) -> bool:
    """Permission check driven by the institution's resolved RBAC grants."""
    return permission.value in permissions


def board_render_kind_for(mime_type: str) -> str:
    """Derive the board renderer from validated server-side metadata."""
    mime = (mime_type or "").lower()
    if mime == "application/pdf":
        return "pdf"
    if mime in {
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/vnd.ms-powerpoint",
    }:
        return "slide"
    if mime.startswith("image/"):
        return "image"
    return "download"


async def _validate_faculty_teaches_course(faculty_id: str, subject_code: str) -> bool:
    """Verify faculty is allocated to teach this course (via faculty_allocations or timetable_slots)."""
    from app.models.enrollment import TimetableSlot
    from app.models.faculty_allocation import FacultyAllocation

    factory = get_session_factory()
    async with factory() as session:
        # Check faculty_allocations first
        alloc_stmt = (
            scope_select(select(FacultyAllocation.id), FacultyAllocation)
            .where(
                FacultyAllocation.faculty_id == faculty_id,
                FacultyAllocation.course_code == subject_code,
                FacultyAllocation.is_active.is_(True),
            )
            .limit(1)
        )
        alloc_res = await session.execute(alloc_stmt)
        if alloc_res.scalar_one_or_none():
            return True

        # Fallback to timetable_slots
        slot_stmt = (
            scope_select(select(TimetableSlot.id), TimetableSlot)
            .where(
                TimetableSlot.faculty_id == faculty_id,
                TimetableSlot.course_code == subject_code,
            )
            .limit(1)
        )
        slot_res = await session.execute(slot_stmt)
        return slot_res.scalar_one_or_none() is not None


async def _validate_faculty_teaches_section(faculty_id: str, section_id: str) -> bool:
    """Verify faculty is allocated to teach in this section (via faculty_allocations or timetable_slots)."""
    from app.models.enrollment import TimetableSlot
    from app.models.faculty_allocation import FacultyAllocation

    factory = get_session_factory()
    async with factory() as session:
        # Check faculty_allocations first
        alloc_stmt = (
            scope_select(select(FacultyAllocation.id), FacultyAllocation)
            .where(
                FacultyAllocation.faculty_id == faculty_id,
                FacultyAllocation.section_id == section_id,
                FacultyAllocation.is_active.is_(True),
            )
            .limit(1)
        )
        alloc_res = await session.execute(alloc_stmt)
        if alloc_res.scalar_one_or_none():
            return True

        # Fallback to timetable_slots
        slot_stmt = (
            scope_select(select(TimetableSlot.id), TimetableSlot)
            .where(
                TimetableSlot.faculty_id == faculty_id,
                TimetableSlot.section_id == section_id,
            )
            .limit(1)
        )
        slot_res = await session.execute(slot_stmt)
        return slot_res.scalar_one_or_none() is not None


async def upload_resource(
    institution_id: str,
    faculty_id: str,
    file_data: bytes,
    file_name: str,
    mime_type: str,
    scope: str = "faculty_private",
    allowed_sections: list[str] | None = None,
    subject_code: str | None = None,
    permissions: frozenset[str] | set[str] = frozenset(),
) -> dict[str, Any]:
    manage_any = _permitted(permissions, Permission.RESOURCE_MANAGE_ANY)
    if subject_code and not manage_any:
        if not await _validate_faculty_teaches_course(faculty_id, subject_code):
            return {"success": False, "error": "ACCESS_DENIED: Not assigned to teach this subject"}

    # Shared college assets may reuse an identical object. Private files must
    # never inherit another faculty member's storage path — the old pipeline
    # deduped across all owners of a tenant, which leaked private objects.
    sha256 = compute_sha256(file_data)
    existing = await _find_existing_by_hash(institution_id, sha256, scope) if scope == "college_shared" else None
    if existing:
        logger.info(
            "Dedup hit — reusing existing resource %s for faculty %s", existing.id, faculty_id
        )
        new_resource = await _create_resource_pointer(
            institution_id=institution_id,
            faculty_id=faculty_id,
            file_name=file_name,
            storage_path=existing.storage_path,
            file_size=len(file_data),
            mime_type=mime_type,
            sha256_hash=sha256,
            scope=scope,
            allowed_sections=allowed_sections,
            security_status=existing.security_status,
            subject_code=subject_code,
        )
        return {"success": True, "resource_id": new_resource.id, "dedup": True}

    # Bytes now go through the artifact engine: one policy, one scan, one
    # quota ledger, one audit trail. The legacy Resource row is still written
    # so every existing client (web, mobile, boards) keeps working unchanged.
    from app.core.tenancy.context import get_tenant_context, tenant_scope
    from app.services.storage.artifact_service import ArtifactService, ArtifactServiceError

    async def _store() -> Any:
        factory = get_session_factory()
        async with factory() as session:
            try:
                artifact = await ArtifactService.upload(
                    session,
                    data=file_data,
                    file_name=file_name,
                    mime_type=mime_type,
                    kind="resource",
                    entity_type="resource",
                    entity_id=None,
                    owner_id=faculty_id,
                    actor_id=faculty_id,
                )
                await session.commit()
                return artifact
            except ArtifactServiceError as exc:
                return {"success": False, "error": exc.code}

    current_ctx = get_tenant_context()
    if current_ctx is None or current_ctx.tenant_id != institution_id:
        with tenant_scope(institution_id, role="admin" if manage_any else "faculty"):
            artifact = await _store()
    else:
        artifact = await _store()

    if isinstance(artifact, dict):
        return artifact

    storage_path = artifact.storage_path
    security_status = artifact.security_status

    resource = await _create_resource_ledger(
        institution_id=institution_id,
        faculty_id=faculty_id,
        file_name=file_name,
        storage_path=storage_path,
        file_size=len(file_data),
        mime_type=mime_type,
        sha256_hash=artifact.sha256,
        scope=scope,
        allowed_sections=allowed_sections,
        security_status=security_status,
        subject_code=subject_code,
    )

    await invalidate_resource_cache()
    return {"success": True, "resource_id": resource.id, "dedup": False}


async def _find_existing_by_hash(institution_id: str, sha256: str, scope: str) -> Resource | None:
    factory = get_session_factory()
    async with factory() as session:
        stmt = (
            scope_select(select(Resource), Resource)
            .where(
                Resource.institution_id == institution_id,
                Resource.sha256_hash == sha256,
                Resource.scope == scope,
                Resource.is_active == True,
            )
            .limit(1)
        )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()  # type: ignore[no-any-return]


async def _create_resource_ledger(
    institution_id: str,
    faculty_id: str,
    file_name: str,
    storage_path: str,
    file_size: int,
    mime_type: str,
    sha256_hash: str,
    scope: str,
    allowed_sections: list[str] | None,
    security_status: str,
    subject_code: str | None = None,
) -> Resource:
    factory = get_session_factory()
    async with factory() as session:
        resource = Resource(
            institution_id=institution_id,
            faculty_id=faculty_id,
            file_name=file_name,
            storage_path=storage_path,
            file_size=file_size,
            mime_type=mime_type,
            sha256_hash=sha256_hash,
            scope=scope,
            allowed_sections=(",".join(allowed_sections) if allowed_sections else None),
            security_status=security_status,
            subject_code=subject_code,
        )
        session.add(resource)
        await session.commit()
        await session.refresh(resource)
        return resource


async def _create_resource_pointer(
    institution_id: str,
    faculty_id: str,
    file_name: str,
    storage_path: str,
    file_size: int,
    mime_type: str,
    sha256_hash: str,
    scope: str,
    allowed_sections: list[str] | None,
    security_status: str,
    subject_code: str | None = None,
) -> Resource:
    return await _create_resource_ledger(
        institution_id=institution_id,
        faculty_id=faculty_id,
        file_name=file_name,
        storage_path=storage_path,
        file_size=file_size,
        mime_type=mime_type,
        sha256_hash=sha256_hash,
        scope=scope,
        allowed_sections=allowed_sections,
        security_status=security_status,
        subject_code=subject_code,
    )


async def get_presigned_url_for_resource(resource_id: str, faculty_id: str) -> dict[str, Any]:
    resource = await _get_resource_by_id(resource_id)
    if not resource:
        return {"success": False, "error": "RESOURCE_NOT_FOUND"}
    if not resource.is_active:
        return {"success": False, "error": "RESOURCE_INACTIVE"}
    if resource.scope == "faculty_private" and resource.faculty_id != faculty_id:
        return {"success": False, "error": "ACCESS_DENIED"}

    url = await generate_presigned_url(resource.storage_path)
    if not url:
        return {"success": False, "error": "URL_GENERATION_FAILED"}
    return {
        "success": True,
        "url": url,
        "resource_id": resource.id,
        "file_name": resource.file_name,
        "mime_type": resource.mime_type,
        "expires_in": 3600,
    }


async def _get_resource_by_id(resource_id: str) -> Resource | None:
    factory = get_session_factory()
    async with factory() as session:
        stmt = scope_select(select(Resource), Resource).where(Resource.id == resource_id)
        result = await session.execute(stmt)
        return result.scalar_one_or_none()  # type: ignore[no-any-return]


async def list_faculty_resources(
    faculty_id: str,
    scope: str = "faculty_private",
    subject_code: str | None = None,
    permissions: frozenset[str] | set[str] = frozenset(),
) -> list[dict[str, Any]]:
    factory = get_session_factory()
    async with factory() as session:
        conditions = [
            Resource.faculty_id == faculty_id,
            Resource.scope == scope,
            Resource.is_active == True,
        ]
        if subject_code:
            conditions.append(Resource.subject_code == subject_code)

        stmt = scope_select(select(Resource), Resource).where(*conditions).order_by(Resource.created_at.desc())
        result = await session.execute(stmt)
        resources = result.scalars().all()
        return [
            _resource_to_dict(r, viewer_id=faculty_id, permissions=permissions)
            for r in resources
        ]


async def list_college_resources(
    institution_id: str,
    faculty_id: str | None = None,
    subject_code: str | None = None,
    permissions: frozenset[str] | set[str] = frozenset(),
) -> list[dict[str, Any]]:
    factory = get_session_factory()
    async with factory() as session:
        conditions = [
            Resource.institution_id == institution_id,
            Resource.scope == "college_shared",
            Resource.is_active == True,
        ]
        if subject_code:
            conditions.append(Resource.subject_code == subject_code)

        stmt = scope_select(select(Resource), Resource).where(*conditions).order_by(Resource.created_at.desc())
        result = await session.execute(stmt)
        resources = result.scalars().all()
        return [
            _resource_to_dict(r, viewer_id=faculty_id, permissions=permissions)
            for r in resources
        ]


async def deactivate_resource(
    resource_id: str,
    faculty_id: str,
    permissions: frozenset[str] | set[str] = frozenset(),
    actor_id: str | None = None,
) -> dict[str, Any]:
    resource = await _get_resource_by_id(resource_id)
    if not resource:
        return {"success": False, "error": "RESOURCE_NOT_FOUND"}
    owner = resource.faculty_id == faculty_id
    allowed = _permitted(permissions, Permission.RESOURCE_DELETE_ANY) or (
        owner and _permitted(permissions, Permission.RESOURCE_DELETE_OWN)
    )
    if not allowed:
        return {"success": False, "error": "ACCESS_DENIED"}

    actor = actor_id or faculty_id
    factory = get_session_factory()
    async with factory() as session:
        await session.execute(
            update(Resource)
            .where(Resource.id == resource_id)
            .values(
                is_active=False,
                board_visible=False,
                board_visible_updated_at=datetime.now(UTC),
            )
        )
        artifact = await session.scalar(
            select(Artifact).where(
                Artifact.institution_id == resource.institution_id,
                Artifact.storage_path == resource.storage_path,
            )
        )
        if artifact is not None:
            artifact.is_active = False
        await record_tenant_audit(
            session,
            institution_id=resource.institution_id,
            actor_id=actor,
            action="RESOURCE_DELETED",
            target_id=resource_id,
            detail={"file_name": resource.file_name, "scope": resource.scope},
        )
        await session.commit()

    await invalidate_resource_cache()
    await broadcast_resource_event(resource, "resource_deleted")
    return {"success": True}


async def set_board_visibility(
    resource_id: str,
    actor_id: str,
    permissions: frozenset[str] | set[str],
    enabled: bool,
) -> dict[str, Any]:
    """Turn a single file's board visibility on or off."""
    resource = await _get_resource_by_id(resource_id)
    if not resource or not resource.is_active:
        return {"success": False, "error": "RESOURCE_NOT_FOUND"}

    owner = resource.faculty_id == actor_id
    allowed = _permitted(permissions, Permission.RESOURCE_TOGGLE_BOARD_ANY) or (
        owner and _permitted(permissions, Permission.RESOURCE_TOGGLE_BOARD)
    )
    if not allowed:
        return {"success": False, "error": "ACCESS_DENIED"}

    timestamp = datetime.now(UTC)
    factory = get_session_factory()
    async with factory() as session:
        await session.execute(
            update(Resource)
            .where(Resource.id == resource_id)
            .values(board_visible=enabled, board_visible_updated_at=timestamp)
        )
        artifact_id = await session.scalar(
            select(Artifact.id).where(
                Artifact.institution_id == resource.institution_id,
                Artifact.storage_path == resource.storage_path,
            )
        )
        await record_tenant_audit(
            session,
            institution_id=resource.institution_id,
            actor_id=actor_id,
            action="RESOURCE_BOARD_VISIBILITY",
            target_id=resource_id,
            detail={
                "enabled": enabled,
                "file_name": resource.file_name,
                "faculty_id": resource.faculty_id,
            },
        )
        await session.commit()

    await invalidate_resource_cache()
    resource.board_visible = enabled
    resource.board_visible_updated_at = timestamp
    await broadcast_resource_event(
        resource,
        "resource_visibility_changed",
        detail={"visible": enabled, "artifact_id": artifact_id},
    )
    return {"success": True, "visible": enabled, "artifact_id": artifact_id}


async def list_board_visible_resources(
    institution_id: str,
    faculty_id: str,
    permissions: frozenset[str] | set[str] = frozenset(),
) -> list[dict[str, Any]]:
    """Descriptors for the files a board may show for this faculty."""
    if not _permitted(permissions, Permission.RESOURCE_BOARD_VIEW):
        return []
    factory = get_session_factory()
    async with factory() as session:
        stmt = (
            select(Resource, Artifact.id)
            .join(Artifact, Artifact.storage_path == Resource.storage_path, isouter=True)
            .where(
                Resource.institution_id == institution_id,
                Resource.faculty_id == faculty_id,
                Resource.is_active.is_(True),
                Resource.board_visible.is_(True),
            )
            .order_by(Resource.created_at.desc())
        )
        rows = (await session.execute(scope_select(stmt, Resource))).all()
        return [
            {
                "resource_id": resource.id,
                "artifact_id": artifact_id,
                "file_name": resource.file_name,
                "mime_type": resource.mime_type,
                "board_render_kind": board_render_kind_for(resource.mime_type),
                "sha256_hash": resource.sha256_hash,
                "size_bytes": resource.file_size,
                "faculty_id": resource.faculty_id,
                "version": (
                    resource.board_visible_updated_at.isoformat()
                    if resource.board_visible_updated_at
                    else None
                ),
            }
            for resource, artifact_id in rows
        ]


async def get_resources_for_sections(
    institution_id: str, section_ids: list[str], scope: str | None = None
) -> list[dict[str, Any]]:
    factory = get_session_factory()
    async with factory() as session:
        conditions = [
            Resource.institution_id == institution_id,
            Resource.is_active == True,
        ]
        if scope:
            conditions.append(Resource.scope == scope)
        stmt = scope_select(select(Resource), Resource).where(*conditions).order_by(Resource.created_at.desc())
        result = await session.execute(stmt)
        resources = result.scalars().all()

        matched = []
        for r in resources:
            # New section_id FK-based matching
            if r.section_id:
                if r.section_id in section_ids:
                    matched.append(r)
                continue

            # Legacy comma-separated allowed_sections matching
            if not r.allowed_sections:
                if r.scope == "college_shared":
                    matched.append(r)
                continue
            allowed = [s.strip() for s in r.allowed_sections.split(",")]
            if any(sid in allowed for sid in section_ids):
                matched.append(r)

        return [_resource_to_dict(r) for r in matched]


async def push_resource_to_session(
    resource_id: str,
    session_id: str,
    faculty_id: str,
) -> dict[str, Any]:
    resource = await _get_resource_by_id(resource_id)
    if not resource or not resource.is_active:
        return {"success": False, "error": "RESOURCE_NOT_FOUND"}
    if resource.faculty_id != faculty_id and resource.scope != "college_shared":
        return {"success": False, "error": "ACCESS_DENIED"}

    from app.models.attendance_session import AttendanceSession
    from app.models.board_profile import BoardProfile

    factory = get_session_factory()
    async with factory() as session:
        stmt = scope_select(select(AttendanceSession), AttendanceSession).where(AttendanceSession.id == session_id)
        result = await session.execute(stmt)
        attn_session = result.scalar_one_or_none()
        if not attn_session:
            return {"success": False, "error": "SESSION_NOT_FOUND"}
        if attn_session.faculty_id != faculty_id:
            return {"success": False, "error": "NOT_YOUR_SESSION"}

        section_id = attn_session.section_id
        room_id = attn_session.room_id

        boards = []
        if room_id:
            board_stmt = scope_select(select(BoardProfile), BoardProfile).where(
                BoardProfile.room_id == room_id,
                BoardProfile.status == "active",
            )
            board_result = await session.execute(board_stmt)
            boards = board_result.scalars().all()

    url_result = await get_presigned_url_for_resource(resource_id, faculty_id)
    if not url_result.get("success"):
        return {"success": False, "error": url_result.get("error", "URL_GENERATION_FAILED")}

    from app.services.system.websocket_manager import manager as ws_manager

    payload = build_resource_ready_payload(
        resource_id=resource.id,
        file_name=resource.file_name,
        mime_type=resource.mime_type,
        presigned_url=url_result["url"],
        scope=resource.scope,
        session_id=session_id,
    )

    broadcast_count = 0
    await ws_manager.broadcast_to_section(section_id, payload)
    broadcast_count += 1
    for board in boards:
        await ws_manager.broadcast_to_board(board.user_id, payload)
        broadcast_count += 1

    return {"success": True, "broadcast_count": broadcast_count}


async def push_resource_to_section(
    resource_id: str,
    section_id: str,
    faculty_id: str,
) -> dict[str, Any]:
    resource = await _get_resource_by_id(resource_id)
    if not resource or not resource.is_active:
        return {"success": False, "error": "RESOURCE_NOT_FOUND"}
    if resource.faculty_id != faculty_id and resource.scope != "college_shared":
        return {"success": False, "error": "ACCESS_DENIED"}

    if not await _validate_faculty_teaches_section(faculty_id, section_id):
        return {"success": False, "error": "ACCESS_DENIED: Not assigned to teach this section"}

    url_result = await get_presigned_url_for_resource(resource_id, faculty_id)
    if not url_result.get("success"):
        return {"success": False, "error": url_result.get("error", "URL_GENERATION_FAILED")}

    from app.services.system.websocket_manager import manager as ws_manager

    payload = build_resource_ready_payload(
        resource_id=resource.id,
        file_name=resource.file_name,
        mime_type=resource.mime_type,
        presigned_url=url_result["url"],
        scope=resource.scope,
    )

    await ws_manager.broadcast_to_section(section_id, payload)

    return {"success": True, "broadcast_count": 1}


async def resolve_faculty_board_target(faculty_id: str) -> dict[str, Any]:
    """Resolve the room and boards where a faculty is currently teaching.

    Active session state in Redis wins; the timetable is the fallback. The
    board is never trusted to supply its own faculty or room.
    """
    from app.core.redis import redis_client, tenant_key
    from app.models.board_profile import BoardProfile
    from app.models.enrollment import TimetableSlot
    from app.services.runtime_state_store import ACTIVE_SESSIONS_SET

    session_id: str | None = None
    room_id: str | None = None
    section_id: str | None = None

    if redis_client:
        try:
            active_ids = await redis_client.smembers(
                tenant_key(ACTIVE_SESSIONS_SET)
            )  # type: ignore
            for sid in active_ids:
                sid_str = sid.decode() if isinstance(sid, bytes) else sid
                session_data = await redis_client.hgetall(f"session:{sid_str}")  # type: ignore
                if not session_data:
                    continue
                raw_faculty = session_data.get(b"faculty_id") or session_data.get("faculty_id")
                if not raw_faculty:
                    continue
                fac_id_str = (
                    raw_faculty.decode() if isinstance(raw_faculty, bytes) else raw_faculty
                )
                if fac_id_str != faculty_id:
                    continue
                session_id = sid_str
                for key, attr in (
                    (b"room_id", "room_id"),
                    (b"section_id", "section_id"),
                ):
                    raw = session_data.get(key) or session_data.get(attr)
                    if raw:
                        value = raw.decode() if isinstance(raw, bytes) else raw
                        if attr == "room_id":
                            room_id = value
                        else:
                            section_id = value
                break
        except Exception as exc:  # pragma: no cover - Redis outage
            logger.warning("Redis session lookup failed for board target: %s", exc)

    if not room_id:
        now = datetime.now(UTC)
        current_time_str = now.strftime("%H:%M:%S")
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(TimetableSlot), TimetableSlot).where(
                TimetableSlot.faculty_id == faculty_id,
                TimetableSlot.day_of_week == now.isoweekday(),
            )
            result = await session.execute(stmt)
            for slot in result.scalars().all():
                if slot.start_time <= current_time_str <= slot.end_time:
                    room_id = slot.room_id
                    section_id = slot.section_id
                    break

    boards: list[BoardProfile] = []
    if room_id:
        factory = get_session_factory()
        async with factory() as session:
            board_stmt = scope_select(select(BoardProfile), BoardProfile).where(
                BoardProfile.room_id == room_id,
                BoardProfile.status == "active",
            )
            boards = list((await session.execute(board_stmt)).scalars().all())

    return {
        "session_id": session_id,
        "room_id": room_id,
        "section_id": section_id,
        "boards": boards,
    }


async def broadcast_resource_event(
    resource: Resource,
    event: str,
    *,
    detail: dict[str, Any] | None = None,
) -> int:
    """Notify the boards in the owning faculty's current room."""
    target = await resolve_faculty_board_target(resource.faculty_id)
    boards = target["boards"]
    if not boards:
        return 0

    payload = {
        "type": event,
        "event": event,
        "resource_id": resource.id,
        "faculty_id": resource.faculty_id,
        "board_render_kind": board_render_kind_for(resource.mime_type),
        "version": (resource.board_visible_updated_at.isoformat()
                    if resource.board_visible_updated_at else None),
    }
    if detail:
        payload.update(detail)

    from app.services.system.websocket_manager import manager as ws_manager

    for board in boards:
        await ws_manager.broadcast_to_board(board.user_id, payload)
    return len(boards)


async def push_resource_to_current_smartboard(
    resource_id: str,
    faculty_id: str,
) -> dict[str, Any]:
    """Push resource to the SmartBoard in the faculty's current timetable room.

    Resolves the target by:
    1. Finding the current active session for this faculty (from Redis)
    2. Looking up the room_id from the session
    3. Finding active boards in that room
    4. Broadcasting resource_ready to those boards
    """
    resource = await _get_resource_by_id(resource_id)
    if not resource or not resource.is_active:
        return {"success": False, "error": "RESOURCE_NOT_FOUND"}
    if resource.faculty_id != faculty_id and resource.scope != "college_shared":
        return {"success": False, "error": "ACCESS_DENIED"}

    target = await resolve_faculty_board_target(faculty_id)
    session_id = target["session_id"]
    room_id = target["room_id"]
    section_id = target["section_id"]
    boards = target["boards"]

    if not room_id:
        return {
            "success": False,
            "error": "NO_ACTIVE_ROOM: No current timetable slot or active session found",
        }

    if not boards:
        return {
            "success": False,
            "error": "NO_BOARD_IN_ROOM: No active SmartBoard found in the current room",
        }

    url_result = await get_presigned_url_for_resource(resource_id, faculty_id)
    if not url_result.get("success"):
        return {"success": False, "error": url_result.get("error", "URL_GENERATION_FAILED")}

    from app.services.system.websocket_manager import manager as ws_manager

    payload = build_resource_ready_payload(
        resource_id=resource.id,
        file_name=resource.file_name,
        mime_type=resource.mime_type,
        presigned_url=url_result["url"],
        scope=resource.scope,
        session_id=session_id,
    )

    broadcast_count = 0
    for board in boards:
        await ws_manager.broadcast_to_board(board.user_id, payload)
        broadcast_count += 1

    # Also broadcast to section if available
    if section_id:
        await ws_manager.broadcast_to_section(section_id, payload)
        broadcast_count += 1

    return {
        "success": True,
        "broadcast_count": broadcast_count,
        "room_id": room_id,
        "boards_found": len(boards),
    }


def _resource_to_dict(
    r: Resource,
    *,
    viewer_id: str | None = None,
    permissions: frozenset[str] | set[str] = frozenset(),
) -> dict[str, Any]:
    owner = viewer_id is not None and r.faculty_id == viewer_id
    can_delete_any = _permitted(permissions, Permission.RESOURCE_DELETE_ANY)
    can_toggle_any = _permitted(permissions, Permission.RESOURCE_TOGGLE_BOARD_ANY)
    return {
        "id": r.id,
        "institution_id": r.institution_id,
        "faculty_id": r.faculty_id,
        "file_name": r.file_name,
        "file_size": r.file_size,
        "mime_type": r.mime_type,
        "sha256_hash": r.sha256_hash,
        "scope": r.scope,
        "allowed_sections": r.allowed_sections.split(",") if r.allowed_sections else [],
        "subject_code": r.subject_code,
        "security_status": r.security_status,
        "is_active": r.is_active,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "can_delete": can_delete_any or (
            owner and _permitted(permissions, Permission.RESOURCE_DELETE_OWN)
        ),
        "can_toggle": can_toggle_any or (
            owner and _permitted(permissions, Permission.RESOURCE_TOGGLE_BOARD)
        ),
        "board_visible": bool(r.board_visible),
        "board_render_kind": board_render_kind_for(r.mime_type),
    }


# ═══════════════════════════════════════════════════════════════════════════
# ADMIN: Full resource management
# ═══════════════════════════════════════════════════════════════════════════


async def admin_list_all_resources(
    institution_id: str,
    scope: str | None = None,
    is_active: bool | None = None,
    subject_code: str | None = None,
    faculty_id: str | None = None,
    permissions: frozenset[str] | set[str] = frozenset(),
) -> list[dict[str, Any]]:
    factory = get_session_factory()
    async with factory() as session:
        conditions = [Resource.institution_id == institution_id]
        if scope:
            conditions.append(Resource.scope == scope)
        if is_active is not None:
            conditions.append(Resource.is_active == is_active)
        if subject_code:
            conditions.append(Resource.subject_code == subject_code)
        if faculty_id:
            conditions.append(Resource.faculty_id == faculty_id)

        stmt = scope_select(select(Resource), Resource).where(*conditions).order_by(Resource.created_at.desc())
        result = await session.execute(stmt)
        resources = result.scalars().all()
        return [_resource_to_dict(r, permissions=permissions) for r in resources]


async def restore_resource(
    resource_id: str, actor_id: str | None = None
) -> dict[str, Any]:
    resource = await _get_resource_by_id(resource_id)
    if not resource:
        return {"success": False, "error": "RESOURCE_NOT_FOUND"}
    if resource.is_active:
        return {"success": False, "error": "ALREADY_ACTIVE"}

    factory = get_session_factory()
    async with factory() as session:
        await session.execute(
            update(Resource).where(Resource.id == resource_id).values(is_active=True)
        )
        artifact = await session.scalar(
            select(Artifact).where(
                Artifact.institution_id == resource.institution_id,
                Artifact.storage_path == resource.storage_path,
            )
        )
        if artifact is not None:
            artifact.is_active = True
        await record_tenant_audit(
            session,
            institution_id=resource.institution_id,
            actor_id=actor_id or resource.faculty_id,
            action="RESOURCE_RESTORED",
            target_id=resource_id,
            detail={"file_name": resource.file_name},
        )
        await session.commit()

    await invalidate_resource_cache()
    return {"success": True}


async def hard_delete_resource(
    resource_id: str, actor_id: str | None = None
) -> dict[str, Any]:
    resource = await _get_resource_by_id(resource_id)
    if not resource:
        return {"success": False, "error": "RESOURCE_NOT_FOUND"}

    factory = get_session_factory()
    async with factory() as session:
        from sqlalchemy import delete as sql_delete

        other_active = 0
        if resource.storage_path:
            other_active = int(
                await session.scalar(
                    select(func.count())
                    .select_from(Resource)
                    .where(
                        Resource.storage_path == resource.storage_path,
                        Resource.id != resource_id,
                        Resource.is_active.is_(True),
                    )
                )
                or 0
            )
        if resource.storage_path and other_active == 0:
            await delete_from_r2(resource.storage_path)
            await session.execute(
                sql_delete(Artifact).where(
                    Artifact.storage_path == resource.storage_path
                )
            )
        await record_tenant_audit(
            session,
            institution_id=resource.institution_id,
            actor_id=actor_id or resource.faculty_id,
            action="RESOURCE_HARD_DELETED",
            target_id=resource_id,
            detail={
                "file_name": resource.file_name,
                "bytes_removed": other_active == 0,
            },
        )
        await session.execute(sql_delete(Resource).where(Resource.id == resource_id))
        await session.commit()

    await invalidate_resource_cache()
    await broadcast_resource_event(resource, "resource_deleted")
    return {"success": True}
