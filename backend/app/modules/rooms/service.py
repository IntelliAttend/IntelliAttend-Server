import logging

from app.core.firebase import SERVER_TIMESTAMP, db

logger = logging.getLogger(__name__)


class RoomService:
    COLLECTION = "rooms"

    @staticmethod
    async def list_rooms() -> list[dict]:
        rooms: list[dict] = []
        async for doc in db.collection(RoomService.COLLECTION).stream():
            data = doc.to_dict() or {}
            rooms.append({
                "id": doc.id,
                "room_name": data.get("room_name", data.get("name", "")),
                "building": data.get("building", ""),
                "floor": data.get("floor", ""),
                "gps_coords": {
                    "lat": data.get("latitude", data.get("lat")),
                    "lng": data.get("longitude", data.get("lng")),
                    "radius": data.get("geofence_radius", 200),
                },
            })
        return rooms

    @staticmethod
    async def update_gps(room_id: str, lat: float, lng: float, radius: int) -> None:
        room_ref = db.collection(RoomService.COLLECTION).document(room_id)
        doc = await room_ref.get()
        if not doc.exists:
            raise ValueError("ROOM_NOT_FOUND")

        await room_ref.update({
            "latitude": lat,
            "longitude": lng,
            "geofence_radius": radius,
            "gps_updated_at": SERVER_TIMESTAMP,
        })
        logger.info("GPS updated for room=%s: lat=%f, lng=%f, radius=%d", room_id, lat, lng, radius)
