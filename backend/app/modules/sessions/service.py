import logging

from google.cloud.firestore import FieldFilter

from app.core.firebase import db

logger = logging.getLogger(__name__)


class SessionService:
    COLLECTION = "sessions"

    @staticmethod
    async def list_sessions(
        limit: int = 100,
        offset: int = 0,
        status_filter: str | None = None,
    ) -> list[dict]:
        query = db.collection(SessionService.COLLECTION).order_by("created_at", direction="DESCENDING")
        if status_filter:
            query = query.where(filter=FieldFilter("status", "==", status_filter))

        sessions: list[dict] = []
        async for doc in query.limit(limit).offset(offset).stream():
            data = doc.to_dict() or {}
            sessions.append({
                "id": doc.id,
                "session_id": doc.id,
                "subject_name": data.get("subject_name", data.get("course_name", data.get("courseName", ""))),
                "faculty_id": data.get("faculty_id", data.get("faculty_name", data.get("facultyName", ""))),
                "faculty_name": data.get("faculty_name", data.get("facultyName", "")),
                "room_id": data.get("room_id", ""),
                "section_id": data.get("section_id", ""),
                "status": data.get("status", ""),
                "created_at": data.get("created_at", ""),
                "ignition_time": data.get("ignition_time", data.get("created_at", "")),
                "present_count": data.get("present_count", 0),
                "student_count": data.get("student_count", data.get("total_enrolled", data.get("studentCount", 0))),
            })
        return sessions

    @staticmethod
    async def list_active_sessions() -> list[dict]:
        return await SessionService.list_sessions(
            limit=50, offset=0, status_filter="active",
        )
