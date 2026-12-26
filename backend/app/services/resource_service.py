import json
import logging
from datetime import date as DateType
from typing import Any

from sqlalchemy import select, update

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.resource import Resource
from app.services.storage.r2_client import (
    compute_sha256,
    delete_from_r2,
    generate_presigned_url,
)
from app.services.storage.resource_cache_service import invalidate_resource_cache
from app.services.system.broadcast_helper import build_resource_ready_payload

logger = logging.getLogger(__name__)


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
    is_admin: bool = False,
) -> dict[str, Any]:
    if subject_code and not is_admin:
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
        with tenant_scope(institution_id, role="admin" if is_admin else "faculty"):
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
    faculty_id: str, scope: str = "faculty_private", subject_code: str | None = None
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
        return [_resource_to_dict(r) for r in resources]


async def list_college_resources(
    institution_id: str, subject_code: str | None = None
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
        return [_resource_to_dict(r) for r in resources]


async def deactivate_resource(
    resource_id: str, faculty_id: str, is_admin: bool = False
) -> dict[str, Any]:
    resource = await _get_resource_by_id(resource_id)
    if not resource:
        return {"success": False, "error": "RESOURCE_NOT_FOUND"}
    if not is_admin and resource.faculty_id != faculty_id:
        return {"success": False, "error": "ACCESS_DENIED"}

    factory = get_session_factory()
    async with factory() as session:
        stmt = update(Resource).where(Resource.id == resource_id).values(is_active=False)
        await session.execute(stmt)
        await session.commit()

    await invalidate_resource_cache()
    return {"success": True}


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

    # Try to find active session from Redis first
    from app.core.redis import redis_client, tenant_key
    from app.services.runtime_state_store import ACTIVE_SESSIONS_SET

    session_id = None
    room_id = None
    section_id = None

    if redis_client:
        try:
            # Namespaced per campus: the scan must not walk another
            # campus's sessions.
            active_ids = await redis_client.smembers(
                tenant_key(ACTIVE_SESSIONS_SET)
            )  # type: ignore
            for sid in active_ids:
                sid_str = sid.decode() if isinstance(sid, bytes) else sid
                session_data = await redis_client.hgetall(f"session:{sid_str}")  # type: ignore
                if session_data:
                    raw_faculty = session_data.get(b"faculty_id") or session_data.get("faculty_id")
                    if raw_faculty:
                        fac_id_str = (
                            raw_faculty.decode() if isinstance(raw_faculty, bytes) else raw_faculty
                        )
                        if fac_id_str == faculty_id:
                            session_id = sid_str
                            raw_room = session_data.get(b"room_id") or session_data.get("room_id")
                            if raw_room:
                                room_id = (
                                    raw_room.decode() if isinstance(raw_room, bytes) else raw_room
                                )
                            raw_section = session_data.get(b"section_id") or session_data.get(
                                "section_id"
                            )
                            if raw_section:
                                section_id = (
                                    raw_section.decode()
                                    if isinstance(raw_section, bytes)
                                    else raw_section
                                )
                            break
        except Exception as e:
            logger.warning("Redis session lookup failed for timetable push: %s", e)

    # Fallback: look up current timetable slot from DB
    if not room_id:
        from datetime import datetime as dt_type

        from app.models.enrollment import TimetableSlot

        now = dt_type.utcnow()
        day_of_week = now.isoweekday()  # 1=Monday, 7=Sunday
        current_time_str = now.strftime("%H:%M:%S")

        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(TimetableSlot), TimetableSlot).where(
                TimetableSlot.faculty_id == faculty_id,
                TimetableSlot.day_of_week == day_of_week,
            )
            result = await session.execute(stmt)
            slots = result.scalars().all()
            for slot in slots:
                if slot.start_time <= current_time_str <= slot.end_time:
                    room_id = slot.room_id
                    section_id = slot.section_id
                    break

    if not room_id:
        return {
            "success": False,
            "error": "NO_ACTIVE_ROOM: No current timetable slot or active session found",
        }

    # Find active boards in the room
    from app.models.board_profile import BoardProfile

    factory = get_session_factory()
    boards = []
    async with factory() as session:
        board_stmt = scope_select(select(BoardProfile), BoardProfile).where(
            BoardProfile.room_id == room_id,
            BoardProfile.status == "active",
        )
        board_result = await session.execute(board_stmt)
        boards = board_result.scalars().all()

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


def _resource_to_dict(r: Resource) -> dict[str, Any]:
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
        return [_resource_to_dict(r) for r in resources]


async def restore_resource(resource_id: str) -> dict[str, Any]:
    resource = await _get_resource_by_id(resource_id)
    if not resource:
        return {"success": False, "error": "RESOURCE_NOT_FOUND"}
    if resource.is_active:
        return {"success": False, "error": "ALREADY_ACTIVE"}

    factory = get_session_factory()
    async with factory() as session:
        stmt = update(Resource).where(Resource.id == resource_id).values(is_active=True)
        await session.execute(stmt)
        await session.commit()

    await invalidate_resource_cache()
    return {"success": True}


async def hard_delete_resource(resource_id: str) -> dict[str, Any]:
    resource = await _get_resource_by_id(resource_id)
    if not resource:
        return {"success": False, "error": "RESOURCE_NOT_FOUND"}

    if resource.storage_path:
        await delete_from_r2(resource.storage_path)

    factory = get_session_factory()
    async with factory() as session:
        from sqlalchemy import delete as sql_delete

        stmt = sql_delete(Resource).where(Resource.id == resource_id)
        await session.execute(stmt)
        await session.commit()

    await invalidate_resource_cache()
    return {"success": True}
