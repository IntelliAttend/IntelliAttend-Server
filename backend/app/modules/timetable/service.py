import logging


logger = logging.getLogger(__name__)


class TimetableService:
    COLLECTION = "timetable_slots"

    @staticmethod
    async def list_slots() -> list[dict]:
        return []

    @staticmethod
    async def create_slot(data: dict) -> str:
        return ""

    @staticmethod
    async def update_slot(slot_id: str, data: dict) -> None:
        raise ValueError("SLOT_NOT_FOUND")

    @staticmethod
    async def delete_slot(slot_id: str) -> None:
        raise ValueError("SLOT_NOT_FOUND")
