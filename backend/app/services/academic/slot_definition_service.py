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

        try:
            from sqlalchemy import select

            from app.core.database import get_session_factory
            from app.models.enrollment import TimetableSlot

            factory = get_session_factory()
            async with factory() as session:
                stmt = select(TimetableSlot).order_by(
                    TimetableSlot.day_of_week, TimetableSlot.start_time
                )
                result = await session.execute(stmt)
                rows = list(result.scalars().all())

            seen: set[tuple[str, str]] = set()
            slots_list = []
            for ts in rows:
                if ts.slot_type not in ("regular", "break"):
                    continue
                key = (str(ts.start_time), str(ts.end_time))
                if key not in seen:
                    seen.add(key)
                    slots_list.append(
                        {
                            "id": str(ts.id),
                            "start": ts.start_time.strftime("%H:%M") if ts.start_time else "",
                            "end": ts.end_time.strftime("%H:%M") if ts.end_time else "",
                            "label": ts.slot_type,
                            "isBreak": ts.slot_type == "break",
                        }
                    )

            if not slots_list:
                logger.warning("No timetable slots found in PG for %s", inst)
                return None

            data = {
                "slots": slots_list,
                "settings": {
                    "lectureDuration": 1,
                    "labDuration": 3,
                },
            }
            if redis_client:
                try:
                    await redis_client.set(cache_key, _safe_json_dumps(data), ex=CACHE_TTL_SECONDS)
                    logger.debug(
                        "Slot definitions cache SET for %s (%d slots)", inst, len(slots_list)
                    )
                except Exception as e:
                    logger.warning("Redis cache set failed for %s: %s", inst, e)
            return data
        except Exception as e:
            logger.error("Failed to build slot definitions for %s: %s", inst, e)
            return None

    @staticmethod
    async def save_definitions(institution_id: str, new_slots: list[dict]) -> list[int]:
        """Save slot definitions and update matching timetable_slots rows.

        Returns a list of timetable_slot IDs that were updated.
        """
        old_data = await SlotDefinitionService.get_definitions(institution_id)
        old_slots = old_data.get("slots", []) if old_data else []

        changed_slot_ids = SlotDefinitionService._detect_time_changes(old_slots, new_slots)

        updated_ids: list[int] = []
        if changed_slot_ids:
            updated_ids = await SlotDefinitionService._update_matching_timetable_slots(
                changed_slot_ids, new_slots
            )

        logger.info(
            "Slot definitions saved for %s (%d slots) — cached in Redis",
            institution_id,
            len(new_slots),
        )

        await SlotDefinitionService.invalidate_cache(institution_id)

        return updated_ids

    @staticmethod
    def _detect_time_changes(old_slots: list[dict], new_slots: list[dict]) -> set[int]:
        """Detect which slot indices have changed start/end times."""
        old_by_idx: dict[int, dict] = {}
        new_by_idx: dict[int, dict] = {}
        for i, s in enumerate(old_slots):
            old_by_idx[i] = s
        for i, s in enumerate(new_slots):
            new_by_idx[i] = s

        changed: set[int] = set()
        for idx in range(max(len(old_slots), len(new_slots))):
            old = old_by_idx.get(idx)
            new = new_by_idx.get(idx)
            if old is None or new is None:
                continue
            old_start = old.get("start", "")
            old_end = old.get("end", "")
            new_start = new.get("start", "")
            new_end = new.get("end", "")
            if old_start != new_start or old_end != new_end:
                changed.add(idx)
        return changed

    @staticmethod
    async def _update_matching_timetable_slots(
        changed_slot_ids: set[int],
        new_slots: list[dict],
    ) -> list[int]:
        """Update timetable_slots rows that match the old times to new times.

        Matches by position: slot_idx 0 = first slot of the day, etc.
        """
        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.enrollment import TimetableSlot

        factory = get_session_factory()
        updated_ids: list[int] = []

        async with factory() as session:
            stmt = select(TimetableSlot).order_by(
                TimetableSlot.day_of_week, TimetableSlot.start_time
            )
            result = await session.execute(stmt)
            all_slots = list(result.scalars().all())

            day_groups: dict[int, list[list]] = {}
            for slot in all_slots:
                day_groups.setdefault(slot.day_of_week, []).append(slot)

            for day, day_slots in day_groups.items():
                day_slots.sort(key=lambda s: str(s.start_time) if s.start_time else "")

                for slot_idx_in_day in changed_slot_ids:
                    if slot_idx_in_day < len(day_slots):
                        slot = day_slots[slot_idx_in_day]
                        new_def = (
                            new_slots[slot_idx_in_day] if slot_idx_in_day < len(new_slots) else None
                        )
                        if new_def:
                            new_start = new_def.get("start", "")
                            new_end = new_def.get("end", "")
                            old_start_str = str(slot.start_time) if slot.start_time else ""
                            old_end_str = str(slot.end_time) if slot.end_time else ""
                            if old_start_str != new_start or old_end_str != new_end:
                                from datetime import time

                                try:
                                    sh, sm = map(int, new_start.split(":"))
                                    eh, em = map(int, new_end.split(":"))
                                    slot.start_time = time(sh, sm)
                                    slot.end_time = time(eh, em)
                                    updated_ids.append(slot.id)
                                except (ValueError, TypeError):
                                    logger.warning(
                                        "Invalid time format for slot %d: %s-%s",
                                        slot.id,
                                        new_start,
                                        new_end,
                                    )
            if updated_ids:
                await session.commit()
                logger.info(
                    "Updated %d timetable_slots rows to match new slot definitions",
                    len(updated_ids),
                )

        return updated_ids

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
        assignment: dict[str, Any],
        definitions: dict[str, Any] | None = None,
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
        assignments: list[dict[str, Any]],
        institution_id: str | None = None,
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
