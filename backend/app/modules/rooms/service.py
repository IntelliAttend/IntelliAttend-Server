import logging

from sqlalchemy import select

from app.core.database import get_session_factory
from app.models.department import Room

logger = logging.getLogger(__name__)


class RoomService:

    @staticmethod
    async def list_rooms() -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(
                    Room.id,
                    Room.room_number,
                    Room.building,
                    Room.floor,
                    Room.status,
                    Room.latitude,
                    Room.longitude,
                    Room.geofence_radius,
                )
                .where(Room.status == "active")
                .order_by(Room.building, Room.floor, Room.room_number)
            )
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
    async def update_gps(room_id: str, lat: float, lng: float, radius: int) -> None:
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(Room).where(Room.id == room_id)
            result = await session.execute(stmt)
            room = result.scalar_one_or_none()
            if not room:
                raise ValueError("ROOM_NOT_FOUND")
            room.latitude = lat
            room.longitude = lng
            room.geofence_radius = radius
            await session.commit()
