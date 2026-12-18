import logging
import uuid
from datetime import UTC, datetime, timezone

from sqlalchemy import func, select

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.department import Room

logger = logging.getLogger(__name__)


def _trusted_tenant_id(explicit: str | None, data: dict) -> str:
    """Tenant for a write, from trusted server context only (see allocation)."""
    trusted = explicit
    if not trusted:
        from app.core.tenancy.context import get_tenant_context

        ctx = get_tenant_context()
        trusted = ctx.tenant_id if ctx and ctx.tenant_id else None
    if not trusted:
        raise ValueError("TENANT_REQUIRED")
    claimed = data.get("institution_id")
    if claimed is not None and claimed != trusted:
        raise ValueError("TENANT_MISMATCH")
    return trusted


async def _require_tenant_department(session, department_id: str) -> None:
    from app.models.department import Department

    stmt = scope_select(select(Department), Department).where(Department.id == department_id)
    if (await session.execute(stmt)).scalar_one_or_none() is None:
        raise ValueError("DEPARTMENT_NOT_FOUND")


def _generate_room_id(building: str, room_number: str) -> str:
    prefix = "".join(c for c in building if c.isalnum())[:3].upper()
    suffix = "".join(c for c in room_number if c.isalnum())[:6].upper()
    return f"{prefix}-{suffix}"


class RoomService:
    @staticmethod
    async def list_rooms(include_archived: bool = False, resource_ids: set[str] | None = None) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(
                Room.id,
                Room.room_number,
                Room.building,
                Room.floor,
                Room.status,
                Room.latitude,
                Room.longitude,
                Room.geofence_radius,
                Room.department_id,
            ), Room)
            if resource_ids:
                stmt = stmt.where(Room.department_id.in_(resource_ids))
            if not include_archived:
                stmt = stmt.where(Room.status == "active")
            stmt = stmt.order_by(Room.building, Room.floor, Room.room_number)
            result = await session.execute(stmt)
            rows = result.all()

            return [
                {
                    "id": row.id,
                    "room_number": row.room_number,
                    "building": row.building or "",
                    "floor": row.floor or "",
                    "status": row.status,
                    "latitude": row.latitude,
                    "longitude": row.longitude,
                    "geofence_radius": row.geofence_radius,
                }
                for row in rows
            ]

    @staticmethod
    async def create_room(data: dict, institution_id: str | None = None) -> dict:
        from app.models.board_profile import BoardProfile

        trusted_tenant = _trusted_tenant_id(institution_id, data)
        factory = get_session_factory()
        async with factory() as session:
            if data.get("department_id"):
                await _require_tenant_department(session, data["department_id"])
            existing = await session.execute(
                scope_select(select(Room), Room).where(
                    Room.room_number == data["room_number"],
                    Room.building == data["building"],
                )
            )
            if existing.scalar_one_or_none():
                raise ValueError("ROOM_EXISTS")

            room_id = _generate_room_id(data["building"], data["room_number"])
            now = datetime.now(UTC)
            room = Room(
                id=room_id,
                institution_id=trusted_tenant,
                department_id=data.get("department_id"),
                room_number=data["room_number"],
                building=data["building"],
                floor=data.get("floor"),
                campus_id=data.get("campus_id"),
                latitude=data.get("latitude"),
                longitude=data.get("longitude"),
                geofence_radius=data.get("geofence_radius", 200),
                status="active",
                created_at=now,
                updated_at=now,
            )
            session.add(room)
            await session.commit()
            await session.refresh(room)

            return {
                "id": room.id,
                "room_number": room.room_number,
                "building": room.building,
                "floor": room.floor,
                "status": room.status,
            }

    @staticmethod
    async def update_room(room_id: str, data: dict) -> None:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(Room), Room).where(Room.id == room_id)
            result = await session.execute(stmt)
            room = result.scalar_one_or_none()
            if not room:
                raise ValueError("ROOM_NOT_FOUND")

            if data.get("institution_id") not in (None, room.institution_id):
                raise ValueError("TENANT_MISMATCH")
            if data.get("department_id"):
                await _require_tenant_department(session, data["department_id"])

            for key, value in data.items():
                if value is not None and hasattr(room, key):
                    setattr(room, key, value)
            room.updated_at = datetime.now(UTC)
            await session.commit()

    @staticmethod
    async def delete_room(room_id: str) -> None:
        from app.models.attendance_session import AttendanceSession
        from app.models.board_profile import BoardProfile

        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(Room), Room).where(Room.id == room_id)
            result = await session.execute(stmt)
            room = result.scalar_one_or_none()
            if not room:
                raise ValueError("ROOM_NOT_FOUND")

            active_count = await session.execute(
                select(func.count())
                .select_from(AttendanceSession)
                .where(
                    AttendanceSession.room_id == room_id,
                    AttendanceSession.status.in_(["active", "pending"]),
                )
            )
            if active_count.scalar() > 0:
                raise ValueError("ROOM_HAS_ACTIVE_SESSIONS")

            room.status = "archived"
            room.updated_at = datetime.now(UTC)
            await session.commit()

    @staticmethod
    async def get_room_detail(room_id: str) -> dict | None:
        from app.models.attendance_session import AttendanceSession
        from app.models.board_profile import BoardProfile

        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(Room), Room).where(Room.id == room_id)
            result = await session.execute(stmt)
            room = result.scalar_one_or_none()
            if not room:
                return None

            board_count = await session.execute(
                select(func.count())
                .select_from(BoardProfile)
                .where(BoardProfile.room_id == room_id)
            )
            active_sessions = await session.execute(
                select(func.count())
                .select_from(AttendanceSession)
                .where(
                    AttendanceSession.room_id == room_id,
                    AttendanceSession.status.in_(["active", "pending"]),
                )
            )

            return {
                "id": room.id,
                "room_number": room.room_number,
                "building": room.building or "",
                "floor": room.floor,
                "department_id": room.department_id,
                "campus_id": room.campus_id,
                "status": room.status,
                "latitude": room.latitude,
                "longitude": room.longitude,
                "geofence_radius": room.geofence_radius,
                "board_count": board_count.scalar() or 0,
                "active_sessions": active_sessions.scalar() or 0,
                "created_at": room.created_at.isoformat() if room.created_at else None,
                "updated_at": room.updated_at.isoformat() if room.updated_at else None,
            }

    @staticmethod
    async def update_gps(room_id: str, lat: float, lng: float, radius: int) -> None:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(Room), Room).where(Room.id == room_id)
            result = await session.execute(stmt)
            room = result.scalar_one_or_none()
            if not room:
                raise ValueError("ROOM_NOT_FOUND")
            room.latitude = lat
            room.longitude = lng
            room.geofence_radius = radius
            room.updated_at = datetime.now(UTC)
            await session.commit()
