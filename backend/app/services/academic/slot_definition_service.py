"""
Slot Definition Service - Universal time grid resolution + Redis caching.

slot_definitions/{institution_id} defines the institution-wide time grid.
This service resolves timetable_assignments (which only carry slot_id)
to concrete start_time and end_time values.

Cache strategy:
  - slot_definitions rarely change, so we cache aggressively in Redis (1hr TTL)
  - On cache miss: fetch from Firestore, populate cache, return
  - On write: invalidate Redis cache, re-fetch on next read
"""

import json
import logging
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)

REDIS_SLOT_DEF_KEY = "slot_definitions:{institution_id}"
CACHE_TTL_SECONDS = 3600


def _safe_json_dumps(data: Any) -> str:
    """Serialize to JSON, converting non-serializable types (e.g. Firestore timestamps) to strings."""
    class SafeEncoder(json.JSONEncoder):
        def default(self, obj):
            try:
                return super().default(obj)
            except TypeError:
                return str(obj)
    return json.dumps(data, cls=SafeEncoder)


class SlotDefinitionService:

    COLLECTION = "slot_definitions"
    DEFAULT_INSTITUTION = "default"

    @staticmethod
    def _to_minutes(time_str: str) -> int:
        """Convert 'HH:MM' to minutes since midnight."""
        parts = time_str.split(":")
        return int(parts[0]) * 60 + int(parts[1])

    @staticmethod
    def _now_minutes() -> int:
        """Current local time in minutes since midnight."""
        now = datetime.now()
        return now.hour * 60 + now.minute

    @staticmethod
    def _get_today_day() -> str:
        days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        return days[datetime.now().weekday()]

    @staticmethod
    async def get_definitions(institution_id: str | None = None) -> dict[str, Any] | None:
        """Fetch slot_definitions doc, preferring Redis cache.

        Returns the full document dict with 'slots' array.
        """
        from app.core.firebase import db
        from app.core.redis import redis_client

        inst = institution_id or SlotDefinitionService.DEFAULT_INSTITUTION
        cache_key = REDIS_SLOT_DEF_KEY.format(institution_id=inst)

        # Try Redis first
        if redis_client:
            try:
                cached = await redis_client.get(cache_key)
                if cached:
                    parsed = json.loads(cached)
                    logger.debug("Slot definitions cache HIT for %s", inst)
                    return parsed
            except Exception as e:
                logger.warning("Redis read failed for slot_definitions %s: %s", inst, e)

        # Fetch from Firestore
        try:
            doc = await db.collection(SlotDefinitionService.COLLECTION).document(inst).get()
            if doc.exists:
                data = doc.to_dict()
                # Populate Redis cache
                if redis_client:
                    try:
                        await redis_client.set(cache_key, _safe_json_dumps(data), ex=CACHE_TTL_SECONDS)
                        logger.debug("Slot definitions cache SET for %s", inst)
                    except Exception as e:
                        logger.warning("Redis cache set failed for %s: %s", inst, e)
                return data
        except Exception as e:
            logger.error("Failed to fetch slot_definitions for %s: %s", inst, e)

        return None

    @staticmethod
    async def invalidate_cache(institution_id: str | None = None) -> None:
        """Force cache refresh on next read. Call this when slot_definitions are updated."""
        from app.core.redis import redis_client

        inst = institution_id or SlotDefinitionService.DEFAULT_INSTITUTION
        if redis_client:
            try:
                await redis_client.delete(REDIS_SLOT_DEF_KEY.format(institution_id=inst))
                logger.info("Slot definitions cache invalidated for %s", inst)
            except Exception as e:
                logger.warning("Cache invalidation failed for %s: %s", inst, e)

    @staticmethod
    def resolve_slot(slot_id: str, definitions: dict[str, Any]) -> dict[str, Any] | None:
        """Find a single slot definition by its ID.

        Args:
            slot_id: e.g. "S1", "B1", "S2"
            definitions: The slot_definitions document dict with 'slots' array.

        Returns:
            The slot dict with 'id', 'start', 'end', 'label', 'isBreak' or None.
        """
        slots = definitions.get("slots", [])
        for s in slots:
            if s.get("id") == slot_id:
                return s
        return None

    @staticmethod
    def get_start_minutes(slot_id: str, definitions: dict[str, Any]) -> int | None:
        """Resolve start time for a slot_id to minutes since midnight."""
        slot = SlotDefinitionService.resolve_slot(slot_id, definitions)
        if slot and slot.get("start"):
            return SlotDefinitionService._to_minutes(slot["start"])
        return None

    @staticmethod
    def get_end_minutes(slot_id: str, definitions: dict[str, Any]) -> int | None:
        """Resolve end time for a slot_id to minutes since midnight."""
        slot = SlotDefinitionService.resolve_slot(slot_id, definitions)
        if slot and slot.get("end"):
            return SlotDefinitionService._to_minutes(slot["end"])
        return None

    @staticmethod
    def is_break_slot(slot_id: str, definitions: dict[str, Any]) -> bool:
        """Check if a slot is a break (lunch, tea break, etc.)."""
        slot = SlotDefinitionService.resolve_slot(slot_id, definitions)
        return slot.get("isBreak", False) if slot else False

    @staticmethod
    def format_time(minutes: int) -> str:
        """Convert minutes since midnight back to 'HH:MM' string."""
        h = minutes // 60
        m = minutes % 60
        return f"{h:02d}:{m:02d}"

    @staticmethod
    async def enrich_assignment(
        assignment: dict[str, Any], definitions: dict[str, Any] | None = None,
        institution_id: str | None = None,
    ) -> dict[str, Any]:
        """Enrich a timetable_assignment with resolved start/end times.

        Can accept pre-fetched definitions or resolve them from Firestore/Redis.
        The assignment dict is mutated and returned with 'start_time' and 'end_time' added.
        """
        if definitions is None:
            definitions = await SlotDefinitionService.get_definitions(institution_id)
        if not definitions:
            assignment["start_time"] = ""
            assignment["end_time"] = ""
            return assignment

        slot_id = assignment.get("slot_id", "")
        slot = SlotDefinitionService.resolve_slot(slot_id, definitions)
        if slot:
            assignment["start_time"] = slot.get("start", "")
            assignment["end_time"] = slot.get("end", "")
        else:
            assignment["start_time"] = ""
            assignment["end_time"] = ""

        return assignment

    @staticmethod
    async def enrich_assignments_batch(
        assignments: list[dict[str, Any]], institution_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Enrich a batch of assignments with resolved times in one shot."""
        definitions = await SlotDefinitionService.get_definitions(institution_id)
        if not definitions:
            for a in assignments:
                a["start_time"] = ""
                a["end_time"] = ""
            return assignments

        for a in assignments:
            slot_id = a.get("slot_id", "")
            slot = SlotDefinitionService.resolve_slot(slot_id, definitions)
            if slot:
                a["start_time"] = slot.get("start", "")
                a["end_time"] = slot.get("end", "")
            else:
                a["start_time"] = ""
                a["end_time"] = ""

        return assignments
