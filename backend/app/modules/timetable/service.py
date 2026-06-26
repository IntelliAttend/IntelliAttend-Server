import logging

from sqlalchemy import select

from app.core.database import get_session_factory
from app.models.department import Course, Department, Room, Section
from app.models.enrollment import TimetableSlot
from app.models.user import User

logger = logging.getLogger(__name__)

DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


class TimetableService:

    @staticmethod
    async def list_slots() -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(
                    TimetableSlot.id,
                    TimetableSlot.course_code,
                    TimetableSlot.section_id,
                    TimetableSlot.room_id,
                    TimetableSlot.day_of_week,
                    TimetableSlot.start_time,
                    TimetableSlot.end_time,
                    TimetableSlot.slot_type,
                    Course.name.label("course_name"),
                    Section.name.label("section_name"),
                    Department.name.label("department_name"),
                    User.name.label("faculty_name"),
                    Room.room_number,
                )
                .join(Course, TimetableSlot.course_code == Course.code)
                .join(Section, TimetableSlot.section_id == Section.id)
                .outerjoin(Department, Course.department_id == Department.id)
                .join(User, TimetableSlot.faculty_id == User.id)
                .outerjoin(Room, TimetableSlot.room_id == Room.id)
                .order_by(TimetableSlot.day_of_week, TimetableSlot.start_time)
            )
            result = await session.execute(stmt)
            rows = result.all()

            return [
                {
                    "id": str(row.id),
                    "course_code": row.course_code,
                    "subject_code": row.course_code,
                    "subject_name": row.course_name,
                    "section_id": row.section_id,
                    "section": row.section_name,
                    "department": row.department_name or "",
                    "class_teacher": row.faculty_name or "",
                    "room": row.room_number or "",
                    "room_id": row.room_id or "",
                    "day_of_week": DAY_NAMES[row.day_of_week - 1] if 1 <= row.day_of_week <= 7 else str(row.day_of_week),
                    "start_time": row.start_time.strftime("%H:%M") if row.start_time else "",
                    "end_time": row.end_time.strftime("%H:%M") if row.end_time else "",
                    "slot_type": row.slot_type,
                }
                for row in rows
            ]

    @staticmethod
    async def create_slot(data: dict) -> str:
        logger.warning("Timetable slot creation not yet implemented")
        raise ValueError("NOT_IMPLEMENTED")

    @staticmethod
    async def update_slot(slot_id: str, data: dict) -> None:
        logger.warning("Timetable slot update not yet implemented")
        raise ValueError("NOT_IMPLEMENTED")

    @staticmethod
    async def delete_slot(slot_id: str) -> None:
        logger.warning("Timetable slot deletion not yet implemented")
        raise ValueError("NOT_IMPLEMENTED")
