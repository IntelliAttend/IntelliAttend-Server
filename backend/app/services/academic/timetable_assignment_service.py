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

from google.cloud.firestore import FieldFilter

from app.core.firebase import db

logger = logging.getLogger(__name__)


class TimetableAssignmentService:

    COLLECTION = "timetable_assignments"

    @staticmethod
    def _doc_to_dict(doc) -> dict[str, Any]:
        data = doc.to_dict() or {}
        data["id"] = doc.id
        return data

    @staticmethod
    async def get_by_id(assignment_id: str) -> dict[str, Any] | None:
        from app.core.doc_cache import get_cached_doc
        return await get_cached_doc(TimetableAssignmentService.COLLECTION, assignment_id)

    @staticmethod
    async def find(
        filters: dict[str, Any] | None = None,
        limit: int | None = None,
        order_by: str | None = None,
        descending: bool = False,
    ) -> list[dict[str, Any]]:
        """Generic query for timetable_assignments.

        Args:
            filters: dict of field:value pairs (AND logic via chained where clauses).
            limit: max docs to return.
            order_by: field to order by.
            descending: whether to sort descending.

        Returns:
            List of assignment dicts (NOT enriched with times — caller should
            use SlotDefinitionService.enrich_assignments_batch if needed).
        """
        query = db.collection(TimetableAssignmentService.COLLECTION)
        if filters:
            for field, value in filters.items():
                query = query.where(filter=FieldFilter(field, "==", value))
        if order_by:
            query = query.order_by(order_by, direction="DESCENDING" if descending else "ASCENDING")
        if limit:
            query = query.limit(limit)

        results = []
        async for doc in query.stream():
            results.append(TimetableAssignmentService._doc_to_dict(doc))
        return results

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
        from app.services.academic.slot_definition_service import SlotDefinitionService

        seen_ids = set()
        assignments = []

        query1 = db.collection(TimetableAssignmentService.COLLECTION).where(
            filter=FieldFilter("faculty_emails", "array_contains", faculty_id)
        ).where(
            filter=FieldFilter("day_of_week", "==", day_of_week)
        )
        async for doc in query1.stream():
            aid = doc.id
            if aid not in seen_ids:
                assignments.append(TimetableAssignmentService._doc_to_dict(doc))
                seen_ids.add(aid)

        if not assignments:
            query2 = db.collection(TimetableAssignmentService.COLLECTION).where(
                filter=FieldFilter("faculty_id", "==", faculty_id)
            ).where(
                filter=FieldFilter("day_of_week", "==", day_of_week)
            )
            async for doc in query2.stream():
                aid = doc.id
                if aid not in seen_ids:
                    assignments.append(TimetableAssignmentService._doc_to_dict(doc))
                    seen_ids.add(aid)

        return await SlotDefinitionService.enrich_assignments_batch(assignments, institution_id)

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
        return await TimetableAssignmentService.find(
            filters={"section_id": section_id}
        )

    @staticmethod
    async def get_all_by_faculty(
        faculty_id: str, institution_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Get all assignments for a faculty across all days, enriched with times."""
        from app.services.academic.slot_definition_service import SlotDefinitionService

        seen_ids = set()
        assignments = []

        query1 = db.collection(TimetableAssignmentService.COLLECTION).where(
            filter=FieldFilter("faculty_emails", "array_contains", faculty_id)
        )
        async for doc in query1.stream():
            aid = doc.id
            if aid not in seen_ids:
                assignments.append(TimetableAssignmentService._doc_to_dict(doc))
                seen_ids.add(aid)

        if not assignments:
            query2 = db.collection(TimetableAssignmentService.COLLECTION).where(
                filter=FieldFilter("faculty_id", "==", faculty_id)
            )
            async for doc in query2.stream():
                aid = doc.id
                if aid not in seen_ids:
                    assignments.append(TimetableAssignmentService._doc_to_dict(doc))
                    seen_ids.add(aid)

        return await SlotDefinitionService.enrich_assignments_batch(assignments, institution_id)

    @staticmethod
    async def get_all_by_classroom(
        classroom_id: str, institution_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Get all assignments for a classroom across all days, enriched with times."""
        from app.services.academic.slot_definition_service import SlotDefinitionService

        assignments = await TimetableAssignmentService.find(
            filters={"classroom_id": classroom_id}
        )
        return await SlotDefinitionService.enrich_assignments_batch(assignments, institution_id)

    @staticmethod
    async def get_all_raw() -> list[dict[str, Any]]:
        """Fetch ALL timetable_assignments without enrichment."""
        results = []
        async for doc in db.collection(TimetableAssignmentService.COLLECTION).stream():
            results.append(TimetableAssignmentService._doc_to_dict(doc))
        return results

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
        assignments = await TimetableAssignmentService.find(
            filters={"day_of_week": day_of_week}
        )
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
            if (slot_start <= end_min and slot_end >= start_min) or \
               (slot_start >= start_min and slot_start <= end_min):
                a["start_time"] = slot.get("start", "")
                a["end_time"] = slot.get("end", "")
                a["_is_break"] = slot.get("isBreak", False)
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
        assignments = await TimetableAssignmentService.find(
            filters={"day_of_week": day_of_week}
        )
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
            if (slot_start <= end_min and slot_end >= start_min) or \
               (slot_start >= start_min and slot_start <= end_min):
                pairs.add((a.get("section_id", ""), slot_id))

        return pairs

    @staticmethod
    async def get_distinct_faculty_ids() -> list[str]:
        """Get all distinct faculty_id values — reads from Redis cache first.

        Falls back to a day-filtered Firestore query (not full scan).
        """
        from app.core.redis import redis_client
        if redis_client:
            try:
                cached = await redis_client.smembers("distinct:faculty_ids")
                if cached:
                    return list(cached)
            except Exception:
                pass
                
        # Scoped fallback query (current day in IST to avoid full scan)
        from datetime import datetime, timezone, timedelta
        ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
        current_day = ist_now.strftime("%A")
        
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
        from app.core.redis import redis_client
        if redis_client:
            try:
                cached = await redis_client.smembers("distinct:section_ids")
                if cached:
                    return list(cached)
            except Exception:
                pass
                
        # Scoped fallback query (current day in IST to avoid full scan)
        from datetime import datetime, timezone, timedelta
        ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
        current_day = ist_now.strftime("%A")
        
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
        from app.core.redis import redis_client
        if redis_client:
            try:
                cached = await redis_client.smembers("distinct:classroom_ids")
                if cached:
                    return list(cached)
            except Exception:
                pass
                
        # Scoped fallback query (current day in IST to avoid full scan)
        from datetime import datetime, timezone, timedelta
        ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
        current_day = ist_now.strftime("%A")
        
        seen = set()
        assignments = await TimetableAssignmentService.find(filters={"day_of_week": current_day})
        for a in assignments:
            cid = a.get("classroom_id")
            if cid:
                seen.add(cid)
        return list(seen)
