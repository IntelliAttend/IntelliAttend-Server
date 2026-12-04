"""
Timetable Assignment Service - Query layer for timetable_assignments collection.

timetable_assignments/{docId} maps sections to slot definition IDs.
This service replaces direct timetable_slots queries with the new
normalized schema: assignments carry NO start_time/end_time —
those are resolved via SlotDefinitionService.

All results are enriched with resolved start_time/end_time before
being returned to callers.
"""

import asyncio
import logging
from typing import Any

from app.core.tenancy.repository import scope_select

logger = logging.getLogger(__name__)


def _current_weekday_name() -> str:
    """The current weekday in the tenant's own timezone.

    Cache-fill fallbacks used to hardcode a fixed India offset, which silently
    picked the wrong day for any other campus. Clock resolves the tenant
    zone (or the platform default when no request context is on the stack).
    """
    from app.core.time import weekday_name
    from app.core.timekernel.clock import context_clock

    return weekday_name(context_clock().now_local())


class TimetableAssignmentService:
    COLLECTION = "timetable_assignments"

    @staticmethod
    def _doc_to_dict(doc) -> dict[str, Any]:
        data = doc.to_dict() or {}
        data["id"] = doc.id
        return data

    @staticmethod
    async def get_by_id(assignment_id: str) -> dict[str, Any] | None:
        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.department import Course
        from app.models.enrollment import TimetableSlot
        from app.models.user import User

        DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

        try:
            slot_pk = int(assignment_id)
        except (ValueError, TypeError):
            logger.warning("Invalid slot_id (non-integer): %s", assignment_id)
            return None

        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(
                    TimetableSlot,
                    Course.name.label("course_name"),
                ), TimetableSlot)
                .outerjoin(Course, TimetableSlot.course_code == Course.code)
                .where(TimetableSlot.id == slot_pk)
            )
            result = await session.execute(stmt)
            row = result.one_or_none()
            if not row:
                return None

            ts = row[0]
            course_name = row[1] or ""

            fname, femail = "", ""
            if ts.faculty_id:
                f_result = await session.execute(
                    scope_select(select(User.name, User.email), User).where(User.id == ts.faculty_id)
                )
                frow = f_result.one_or_none()
                if frow:
                    fname, femail = frow[0], frow[1]

            return {
                "id": str(ts.id),
                "slot_id": str(ts.id),
                "section_id": ts.section_id,
                "faculty_id": ts.faculty_id or "",
                "faculty_emails": [femail] if femail else [],
                "faculty_name": fname,
                "classroom_id": ts.room_id or "",
                "subject_id": ts.course_code,
                "subject_name": course_name,
                "day_of_week": DAY_NAMES[ts.day_of_week]
                if 0 <= ts.day_of_week < 7
                else str(ts.day_of_week),
                "start_time": ts.start_time.strftime("%H:%M") if ts.start_time else "",
                "end_time": ts.end_time.strftime("%H:%M") if ts.end_time else "",
                "slot_type": ts.slot_type,
            }

    @staticmethod
    async def find(
        filters: dict[str, Any] | None = None,
        limit: int | None = None,
        order_by: str | None = None,
        descending: bool = False,
    ) -> list[dict[str, Any]]:
        """Query timetable_slots (PG), returning assignment-like dicts.

        Args:
            filters: supports day_of_week (str name or int 0-6), section_id,
                     classroom_id/room_id, faculty_id.
            limit: max rows to return.
            order_by: TimetableSlot column to order by.
            descending: sort descending.

        Returns:
            List of assignment dicts with fields matching the old Firestore schema
            (id, slot_id, section_id, faculty_id, faculty_emails, faculty_name,
             classroom_id, subject_id, subject_name, day_of_week (str),
             start_time, end_time, slot_type).
        """
        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.department import Course
        from app.models.enrollment import TimetableSlot
        from app.models.user import User

        DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        DAY_MAP = {name: i for i, name in enumerate(DAY_NAMES)}

        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(
                TimetableSlot,
                Course.name.label("course_name"),
            ), TimetableSlot).outerjoin(Course, TimetableSlot.course_code == Course.code)

            if filters:
                day_val = filters.get("day_of_week")
                if day_val is not None:
                    if isinstance(day_val, str):
                        day_val = DAY_MAP.get(day_val)
                    if day_val is not None:
                        stmt = stmt.where(TimetableSlot.day_of_week == day_val)

                section_id = filters.get("section_id")
                if section_id is not None:
                    stmt = stmt.where(TimetableSlot.section_id == section_id)

                room_id = filters.get("classroom_id") or filters.get("room_id")
                if room_id is not None:
                    stmt = stmt.where(TimetableSlot.room_id == room_id)

                faculty_id = filters.get("faculty_id")
                if faculty_id is not None:
                    stmt = stmt.where(TimetableSlot.faculty_id == faculty_id)

            if order_by:
                col = getattr(TimetableSlot, order_by, None)
                if col is not None:
                    stmt = stmt.order_by(col.desc() if descending else col)
            else:
                stmt = stmt.order_by(TimetableSlot.day_of_week, TimetableSlot.start_time)

            if limit:
                stmt = stmt.limit(limit)

            result = await session.execute(stmt)
            rows = list(result.all())

            faculty_ids = {r[0].faculty_id for r in rows if r[0].faculty_id}
            faculty_map: dict[str, tuple[str, str]] = {}
            if faculty_ids:
                f_result = await session.execute(
                    scope_select(select(User.id, User.name, User.email), User).where(User.id.in_(faculty_ids))
                )
                for fid, fname, femail in f_result.all():
                    faculty_map[fid] = (fname, femail)

            assignments = []
            for row in rows:
                ts = row[0]
                course_name = row[1] or ""
                fname, femail = faculty_map.get(ts.faculty_id, ("", ""))

                a = {
                    "id": str(ts.id),
                    "slot_id": str(ts.id),
                    "section_id": ts.section_id,
                    "faculty_id": ts.faculty_id or "",
                    "faculty_emails": [femail] if femail else [],
                    "faculty_name": fname,
                    "classroom_id": ts.room_id or "",
                    "subject_id": ts.course_code,
                    "subject_name": course_name,
                    "day_of_week": DAY_NAMES[ts.day_of_week]
                    if 0 <= ts.day_of_week < 7
                    else str(ts.day_of_week),
                    "start_time": ts.start_time.strftime("%H:%M") if ts.start_time else "",
                    "end_time": ts.end_time.strftime("%H:%M") if ts.end_time else "",
                    "slot_type": ts.slot_type,
                }
                assignments.append(a)

            return assignments

    @staticmethod
    async def get_by_section_and_day(
        section_id: str, day_of_week: str, institution_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Get all assignments for a section on a given day, enriched with times."""
        from app.services.academic.slot_definition_service import SlotDefinitionService

        assignments = await TimetableAssignmentService.find(
            filters={"section_id": section_id, "day_of_week": day_of_week}
        )
        return await SlotDefinitionService.enrich_assignments_batch(assignments, institution_id)

    @staticmethod
    async def get_by_faculty_and_day(
        faculty_id: str, day_of_week: str, institution_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Get all assignments for a faculty on a given day, enriched with times.

        Matches on both faculty_emails array and faculty_id string field.
        Deduplicates by document ID.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def get_by_classroom_and_day(
        classroom_id: str, day_of_week: str, institution_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Get all assignments for a classroom on a given day, enriched with times."""
        from app.services.academic.slot_definition_service import SlotDefinitionService

        assignments = await TimetableAssignmentService.find(
            filters={"classroom_id": classroom_id, "day_of_week": day_of_week}
        )
        return await SlotDefinitionService.enrich_assignments_batch(assignments, institution_id)

    @staticmethod
    async def get_all_by_section(section_id: str) -> list[dict[str, Any]]:
        """Get all assignments for a section across all days (no time enrichment)."""
        return await TimetableAssignmentService.find(filters={"section_id": section_id})

    @staticmethod
    async def get_all_by_faculty(
        faculty_id: str, institution_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Get all assignments for a faculty across all days, enriched with times."""
        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.department import Course
        from app.models.enrollment import TimetableSlot

        DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(
                    TimetableSlot,
                    Course.name.label("course_name"),
                ), TimetableSlot)
                .outerjoin(Course, TimetableSlot.course_code == Course.code)
                .where(TimetableSlot.faculty_id == faculty_id)
                .order_by(TimetableSlot.day_of_week, TimetableSlot.start_time)
            )
            result = await session.execute(stmt)
            rows = list(result.all())

        assignments = []
        for row in rows:
            ts = row[0]
            course_name = row[1] or ""

            a = {
                "id": str(ts.id),
                "slot_id": str(ts.id),
                "section_id": ts.section_id,
                "faculty_id": ts.faculty_id or "",
                "classroom_id": ts.room_id or "",
                "subject_id": ts.course_code,
                "subject_name": course_name,
                "day_of_week": DAY_NAMES[ts.day_of_week]
                if 0 <= ts.day_of_week < 7
                else str(ts.day_of_week),
                "start_time": ts.start_time.strftime("%H:%M") if ts.start_time else "",
                "end_time": ts.end_time.strftime("%H:%M") if ts.end_time else "",
                "slot_type": ts.slot_type,
            }
            assignments.append(a)
        return assignments

    @staticmethod
    async def get_all_by_classroom(
        classroom_id: str, institution_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Get all assignments for a classroom across all days, enriched with times."""
        from app.services.academic.slot_definition_service import SlotDefinitionService

        assignments = await TimetableAssignmentService.find(filters={"classroom_id": classroom_id})
        return await SlotDefinitionService.enrich_assignments_batch(assignments, institution_id)

    @staticmethod
    async def get_all_raw() -> list[dict[str, Any]]:
        """Fetch ALL timetable_assignments without enrichment."""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def get_by_time_range(
        day_of_week: str,
        time_start: str,
        time_end: str,
        institution_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Get assignments whose resolved times fall within a range.

        Since timetable_assignments don't store times, we fetch all assignments
        for the given day, resolve times from slot_definitions, and filter in-memory.

        This is used by WarmingService and SessionSweeper which previously
        queried timetable_slots by time range directly.
        """
        assignments = await TimetableAssignmentService.find(filters={"day_of_week": day_of_week})
        if not assignments:
            return []

        definitions = None
        from app.services.academic.slot_definition_service import SlotDefinitionService

        definitions = await SlotDefinitionService.get_definitions(institution_id)
        if not definitions:
            logger.warning("Cannot filter by time range: no slot_definitions found")
            return []

        start_min = SlotDefinitionService._to_minutes(time_start)
        end_min = SlotDefinitionService._to_minutes(time_end)
        matching = []

        for a in assignments:
            slot_id = a.get("slot_id", "")
            slot = SlotDefinitionService.resolve_slot(slot_id, definitions)
            if not slot:
                continue
            slot_start = SlotDefinitionService._to_minutes(slot.get("start", ""))
            slot_end = SlotDefinitionService._to_minutes(slot.get("end", ""))
            # Check overlap: slot starts within range OR slot ends within range
            if (slot_start <= end_min and slot_end >= start_min) or (
                slot_start >= start_min and slot_start <= end_min
            ):
                a["start_time"] = slot.get("start", "")
                a["end_time"] = slot.get("end", "")
                a["_is_break"] = slot.get("is_break", False)
                matching.append(a)

        return matching

    @staticmethod
    async def get_section_day_pairs_for_time_range(
        day_of_week: str,
        time_start: str,
        time_end: str,
        institution_id: str | None = None,
    ) -> set[tuple[str, str]]:
        """Get unique (section_id, slot_id) pairs with resolved times in a time range.

        Lightweight: returns only the pairs, no full enrichment.
        Useful for queries that just need to know which sections have
        active sessions at a given time.
        """
        assignments = await TimetableAssignmentService.find(filters={"day_of_week": day_of_week})
        if not assignments:
            return set()

        definitions = None
        from app.services.academic.slot_definition_service import SlotDefinitionService

        definitions = await SlotDefinitionService.get_definitions(institution_id)
        if not definitions:
            return set()

        start_min = SlotDefinitionService._to_minutes(time_start)
        end_min = SlotDefinitionService._to_minutes(time_end)
        pairs = set()

        for a in assignments:
            slot_id = a.get("slot_id", "")
            slot = SlotDefinitionService.resolve_slot(slot_id, definitions)
            if not slot:
                continue
            slot_start = SlotDefinitionService._to_minutes(slot.get("start", ""))
            slot_end = SlotDefinitionService._to_minutes(slot.get("end", ""))
            if (slot_start <= end_min and slot_end >= start_min) or (
                slot_start >= start_min and slot_start <= end_min
            ):
                pairs.add((a.get("section_id", ""), slot_id))

        return pairs

    @staticmethod
    async def get_distinct_faculty_ids() -> list[str]:
        """Get all distinct faculty_id values — reads from Redis cache first.

        Falls back to a day-filtered Firestore query (not full scan).
        """
        from app.core.redis import redis_client, tenant_key

        if redis_client:
            try:
                cached = await redis_client.smembers(tenant_key("distinct:faculty_ids"))  # type: ignore[misc]
                if cached:
                    return list(cached)
            except Exception as e:
                logger.warning("Failed to read distinct:faculty_ids from Redis: %s", e)

        # Tenant-local current day keeps the fallback scoped without a full scan.
        current_day = _current_weekday_name()

        seen = set()
        assignments = await TimetableAssignmentService.find(filters={"day_of_week": current_day})
        for a in assignments:
            fid = a.get("faculty_id")
            if fid:
                seen.add(fid)
            for email in a.get("faculty_emails", []):
                if email:
                    seen.add(email)
        return list(seen)

    @staticmethod
    async def get_distinct_section_ids() -> list[str]:
        """Get all distinct section_id values — reads from Redis cache first."""
        from app.core.redis import redis_client, tenant_key

        if redis_client:
            try:
                cached = await redis_client.smembers(tenant_key("distinct:section_ids"))  # type: ignore[misc]
                if cached:
                    return list(cached)
            except Exception as e:
                logger.warning("Failed to read distinct:section_ids from Redis: %s", e)

        # Tenant-local current day keeps the fallback scoped without a full scan.
        current_day = _current_weekday_name()

        seen = set()
        assignments = await TimetableAssignmentService.find(filters={"day_of_week": current_day})
        for a in assignments:
            sid = a.get("section_id")
            if sid:
                seen.add(sid)
        return list(seen)

    @staticmethod
    async def get_distinct_classroom_ids() -> list[str]:
        """Get all distinct classroom_id values — reads from Redis cache first."""
        from app.core.redis import redis_client, tenant_key

        if redis_client:
            try:
                cached = await redis_client.smembers(tenant_key("distinct:classroom_ids"))  # type: ignore[misc]
                if cached:
                    return list(cached)
            except Exception as e:
                logger.warning("Failed to read distinct:classroom_ids from Redis: %s", e)

        # Tenant-local current day keeps the fallback scoped without a full scan.
        current_day = _current_weekday_name()

        seen = set()
        assignments = await TimetableAssignmentService.find(filters={"day_of_week": current_day})
        for a in assignments:
            cid = a.get("classroom_id")
            if cid:
                seen.add(cid)
        return list(seen)
