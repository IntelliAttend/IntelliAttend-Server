import logging

from app.core.firebase import db

logger = logging.getLogger(__name__)


class SubjectService:
    COLLECTION = "subjects"

    @staticmethod
    async def list_subjects() -> list[dict]:
        subjects: list[dict] = []
        async for doc in db.collection(SubjectService.COLLECTION).stream():
            data = doc.to_dict() or {}
            subjects.append({
                "id": doc.id,
                "name": data.get("name", ""),
                "code": data.get("code", ""),
                "department": data.get("department", ""),
                "year": data.get("year"),
            })
        return subjects
