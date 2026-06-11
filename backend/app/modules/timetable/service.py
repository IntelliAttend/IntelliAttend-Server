import logging

from app.core.firebase import SERVER_TIMESTAMP, db

logger = logging.getLogger(__name__)


class TimetableService:
    COLLECTION = "timetable_slots"

    @staticmethod
    async def list_slots() -> list[dict]:
        slots: list[dict] = []
        async for doc in db.collection(TimetableService.COLLECTION).stream():
            data = doc.to_dict() or {}
            slots.append({
                "id": doc.id,
                "department": data.get("department", ""),
                "year": data.get("year"),
                "section": data.get("section", ""),
                "class_teacher": data.get("class_teacher", ""),
                "room": data.get("room", ""),
                "subject_name": data.get("subject_name", ""),
                "subject_code": data.get("subject_code", ""),
                "start_time": data.get("start_time", ""),
                "end_time": data.get("end_time", ""),
                "day_of_week": data.get("day_of_week", ""),
            })
        return slots

    @staticmethod
    async def create_slot(data: dict) -> str:
        data["created_at"] = SERVER_TIMESTAMP
        data["updated_at"] = SERVER_TIMESTAMP
        _, doc_ref = await db.collection(TimetableService.COLLECTION).add(data)
        return doc_ref.id

    @staticmethod
    async def update_slot(slot_id: str, data: dict) -> None:
        slot_ref = db.collection(TimetableService.COLLECTION).document(slot_id)
        doc = await slot_ref.get()
        if not doc.exists:
            raise ValueError("SLOT_NOT_FOUND")
        data["updated_at"] = SERVER_TIMESTAMP
        await slot_ref.update(data)

    @staticmethod
    async def delete_slot(slot_id: str) -> None:
        slot_ref = db.collection(TimetableService.COLLECTION).document(slot_id)
        doc = await slot_ref.get()
        if not doc.exists:
            raise ValueError("SLOT_NOT_FOUND")
        await slot_ref.delete()
