import logging

from google.cloud.firestore import FieldFilter

from app.core.firebase import SERVER_TIMESTAMP, db

logger = logging.getLogger(__name__)


class StudentService:
    COLLECTION = "users"

    @staticmethod
    async def list_students(
        limit: int = 100,
        offset: int = 0,
        department: str | None = None,
        section: str | None = None,
    ) -> list[dict]:
        query = (
            db.collection(StudentService.COLLECTION)
            .where(filter=FieldFilter("role", "==", "student"))
        )
        if department:
            query = query.where(filter=FieldFilter("department", "==", department))
        if section:
            query = query.where(filter=FieldFilter("section_id", "==", section))

        students: list[dict] = []
        async for doc in query.limit(limit).offset(offset).stream():
            data = doc.to_dict() or {}
            students.append({
                "id": doc.id,
                "full_name": data.get("full_name", data.get("name", "")),
                "name": data.get("name", ""),
                "email": data.get("email", ""),
                "roll_number": data.get("roll_number", doc.id),
                "department": data.get("department", ""),
                "department_id": data.get("department", ""),
                "section": data.get("section_id", ""),
                "section_id": data.get("section_id", ""),
                "year": data.get("year"),
                "attendance_percentage": data.get("attendance_percentage", 0),
                "attendance": data.get("attendance_percentage"),
                "status": data.get("account_status") or data.get("status", "ACTIVE"),
                "account_status": data.get("account_status") or data.get("status", "ACTIVE"),
                "device_info": data.get("device_info"),
            })
        return students

    @staticmethod
    async def reset_device(student_id: str, admin_uid: str) -> None:
        student_ref = db.collection(StudentService.COLLECTION).document(student_id)
        doc = await student_ref.get()
        if not doc.exists:
            raise ValueError("STUDENT_NOT_FOUND")

        await student_ref.update({
            "device_fingerprint": "",
            "device_id": "",
            "device_unbound_at": SERVER_TIMESTAMP,
            "device_unbound_by": admin_uid,
            "permit_device_swap": True,
            "updated_at": SERVER_TIMESTAMP,
        })
        logger.info("Device reset for student=%s by admin=%s", student_id, admin_uid)

    @staticmethod
    async def toggle_status(user_id: str, new_status: str, admin_uid: str) -> str:
        user_ref = db.collection(StudentService.COLLECTION).document(user_id)
        doc = await user_ref.get()
        if not doc.exists:
            raise ValueError("USER_NOT_FOUND")

        resolved = "ACTIVE" if new_status in ("LOCKED", "BLOCKED") else "LOCKED"
        await user_ref.update({
            "account_status": resolved,
            "status_updated_by": admin_uid,
            "status_updated_at": SERVER_TIMESTAMP,
            "updated_at": SERVER_TIMESTAMP,
        })
        logger.info("Status toggled for user=%s → %s by admin=%s", user_id, resolved, admin_uid)
        return resolved
