import logging

from google.cloud.firestore import FieldFilter

from app.core.firebase import db

logger = logging.getLogger(__name__)


class FacultyService:
    COLLECTION = "users"

    @staticmethod
    async def list_faculties(
        limit: int = 100,
        offset: int = 0,
        department: str | None = None,
    ) -> list[dict]:
        query = (
            db.collection(FacultyService.COLLECTION)
            .where(filter=FieldFilter("role", "in", ["faculty", "hod"]))
        )
        if department:
            query = query.where(filter=FieldFilter("department", "==", department))

        faculties: list[dict] = []
        async for doc in query.limit(limit).offset(offset).stream():
            data = doc.to_dict() or {}
            is_active = data.get("account_status") or data.get("status", "ACTIVE")
            faculties.append({
                "id": doc.id,
                "full_name": data.get("full_name", data.get("name", "")),
                "name": data.get("name", ""),
                "email": data.get("email", ""),
                "employee_id": data.get("employee_id", doc.id),
                "department": data.get("department", ""),
                "department_id": data.get("department", ""),
                "designation": data.get("designation", ""),
                "subjects": data.get("subjects", []),
                "status": is_active,
                "account_status": is_active,
                "role": data.get("role", "faculty"),
            })
        return faculties
