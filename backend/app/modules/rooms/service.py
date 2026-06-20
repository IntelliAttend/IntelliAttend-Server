import logging


logger = logging.getLogger(__name__)


class RoomService:
    COLLECTION = "rooms"

    @staticmethod
    async def list_rooms() -> list[dict]:
        return []

    @staticmethod
    async def update_gps(room_id: str, lat: float, lng: float, radius: int) -> None:
        raise ValueError("ROOM_NOT_FOUND")
