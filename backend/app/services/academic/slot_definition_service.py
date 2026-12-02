"""
Slot Definition Service — Institution-wide time grid with Redis caching.

Reads from the `slot_definitions` table which explicitly defines
periods and breaks. No more synthesizing from timetable_slots.

Cache strategy:
  - slot_definitions rarely change, so we cache aggressively in Redis (1hr TTL)
  - On cache miss: fetch from PostgreSQL, populate cache, return
  - On write: invalidate Redis cache, re-fetch on next read
"""

import json
import logging
from datetime import time
from typing import Any

from app.core import time as time_mod
from app.core.tenancy.repository import scope_select

logger = logging.getLogger(__name__)

REDIS_SLOT_DEF_KEY = "slot_definitions:{institution_id}"
CACHE_TTL_SECONDS = 3600

DEFAULT_INSTITUTION: str | None = None  # deleted fallback — see _resolve_institution


def _resolve_institution(institution_id: str | None) -> str:
    """Tenant for this call: explicit param wins, else the request context.

    The old `"mrcet"` default silently bound every write to one tenant
    (MULTITENANCY.md hazard 4). No context + no param now raises.
    """
    if institution_id:
        return institution_id
    from app.core.tenancy.context import get_tenant_context

    ctx = get_tenant_context()
    if ctx is not None and ctx.tenant_id:
        return ctx.tenant_id
    raise ValueError(
        "SlotDefinitionService requires an institution_id or an authenticated "
        "request with a TenantContext — no default tenant exists."
    )


def _safe_json_dumps(data: Any) -> str:
    """Serialize to JSON, converting non-serializable types to strings."""

    class SafeEncoder(json.JSONEncoder):
        def default(self, obj):
            try:
                return super().default(obj)
            except TypeError:
                return str(obj)

    return json.dumps(data, cls=SafeEncoder)


def _time_to_str(t: time) -> str:
    """Convert time to HH:MM string."""
    return t.strftime("%H:%M") if t else ""


class SlotDefinitionService:
    """Service for managing the institution-wide time grid.

    Each slot definition represents one period or break in the daily schedule.
    The combination of (institution_id, period_number) uniquely identifies a slot.
    """

    @staticmethod
    async def get_definitions(institution_id: str | None = None, scope_type: str = 'institution', scope_id: str | None = None) -> dict[str, Any] | None:
        """Fetch slot definitions, preferring Redis cache.

        Returns:
            Dict with 'slots' array and 'settings' dict, or None if no definitions exist.
            Each slot has: id, period_number, period_name, start, end, is_break, slot_type, sort_order
        """
        from app.core.redis import redis_client

        inst = _resolve_institution(institution_id)
        cache_key = REDIS_SLOT_DEF_KEY.format(institution_id=inst) + f":{scope_type}:{scope_id or 'inst'}"

        # Try Redis first
        if redis_client:
            try:
                cached = await redis_client.get(cache_key)
                if cached:
                    parsed: dict[str, Any] = json.loads(cached)
                    logger.debug("Slot definitions cache HIT for %s", inst)
                    return parsed
            except Exception as e:
                logger.warning("Redis read failed for slot_definitions %s: %s", inst, e)

        try:
            from sqlalchemy import select

            from app.core.database import get_session_factory
            from app.models.slot_definition import SlotDefinition

            factory = get_session_factory()
            async with factory() as session:
                # Scope resolution: try most specific scope first, fall back to institution
                scopes_to_try = [(scope_type, scope_id)] if scope_id else []
                scopes_to_try.append(("institution", None))
                rows = []
                for st, sid in scopes_to_try:
                    q = select(SlotDefinition).where(
                        SlotDefinition.institution_id == inst,
                        SlotDefinition.scope_type == st,
                    )
                    if sid is not None:
                        q = q.where(SlotDefinition.scope_id == sid)
                    else:
                        q = q.where(SlotDefinition.scope_id.is_(None))
                    q = q.where(SlotDefinition.status == "published")
                    q = q.order_by(SlotDefinition.sort_order)
                    res = await session.execute(q)
                    rows = list(res.scalars().all())
                    if rows:
                        break
                if not rows:
                    # last resort: any published rows for institution
                    res = await session.execute(
                        select(SlotDefinition)
                        .where(SlotDefinition.institution_id == inst, SlotDefinition.status == "published")
                        .order_by(SlotDefinition.sort_order)
                    )
                    rows = list(res.scalars().all())
            if not rows:
                logger.warning("No slot definitions found in PG for %s", inst)
                return None

            slots_list = []
            for sd in rows:
                slots_list.append(
                    {
                        "id": sd.id,
                        "period_number": sd.period_number,
                        "period_name": sd.period_name,
                        "start": _time_to_str(sd.start_time),
                        "end": _time_to_str(sd.end_time),
                        "is_break": sd.is_break,
                        "slot_type": sd.slot_type,
                        "sort_order": sd.sort_order,
                    }
                )

            # Compute settings from slot definitions
            lecture_duration = 50  # default
            lab_duration = 180  # default

            # Find first non-break slot to compute lecture duration
            for slot in slots_list:
                if not slot["is_break"]:
                    start_parts = slot["start"].split(":")
                    end_parts = slot["end"].split(":")
                    if len(start_parts) == 2 and len(end_parts) == 2:
                        start_mins = int(start_parts[0]) * 60 + int(start_parts[1])
                        end_mins = int(end_parts[0]) * 60 + int(end_parts[1])
                        lecture_duration = end_mins - start_mins
                        break

            data = {
                "slots": slots_list,
                "settings": {
                    "lectureDuration": lecture_duration,
                    "labDuration": lab_duration,
                },
            }

            # Cache in Redis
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
            logger.error("Failed to fetch slot definitions for %s: %s", inst, e)
            return None

    @staticmethod
    async def save_definitions(institution_id: str, new_slots: list[dict]) -> list[int]:
        """Save slot definitions to the slot_definitions table.

        Args:
            institution_id: The institution ID
            new_slots: List of slot dicts with keys:
                - period_number: int
                - period_name: str
                - start: str (HH:MM)
                - end: str (HH:MM)
                - is_break: bool
                - slot_type: str ('regular', 'break', 'lab')
                - sort_order: int

        Returns:
            List of slot definition IDs that were created/updated.
        """
        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.models.slot_definition import SlotDefinition

        factory = get_session_factory()
        updated_ids: list[int] = []

        async with factory() as session:
            # Fetch existing definitions
            stmt = (
                scope_select(select(SlotDefinition), SlotDefinition)
                .where(SlotDefinition.institution_id == institution_id)
                .order_by(SlotDefinition.sort_order)
            )
            result = await session.execute(stmt)
            existing = {sd.period_number: sd for sd in result.scalars().all()}

            now = time_mod.utc_now()

            for slot_data in new_slots:
                period_number = slot_data.get("period_number")
                if period_number is None:
                    continue

                # Parse times
                start_str = slot_data.get("start", "00:00")
                end_str = slot_data.get("end", "00:00")
                try:
                    sh, sm = map(int, start_str.split(":"))
                    eh, em = map(int, end_str.split(":"))
                    start_time = time(sh, sm)
                    end_time = time(eh, em)
                except (ValueError, TypeError):
                    logger.warning("Invalid time format: %s-%s", start_str, end_str)
                    continue

                is_break = slot_data.get("is_break", False)
                slot_type = slot_data.get("slot_type", "break" if is_break else "regular")
                period_name = slot_data.get("period_name", f"Period {period_number}")
                sort_order = slot_data.get("sort_order", period_number)

                if period_number in existing:
                    # Update existing
                    sd = existing[period_number]
                    sd.period_name = period_name
                    sd.start_time = start_time
                    sd.end_time = end_time
                    sd.is_break = is_break
                    sd.slot_type = slot_type
                    sd.sort_order = sort_order
                    sd.updated_at = now
                    updated_ids.append(sd.id)
                else:
                    # Create new
                    sd = SlotDefinition(
                        institution_id=institution_id,
                        period_number=period_number,
                        period_name=period_name,
                        start_time=start_time,
                        end_time=end_time,
                        is_break=is_break,
                        slot_type=slot_type,
                        sort_order=sort_order,
                        created_at=now,
                        updated_at=now,
                    )
                    session.add(sd)
                    await session.flush()
                    updated_ids.append(sd.id)

            # Invalidate cache BEFORE commit to prevent stale reads on crash.
            # If commit fails, cache miss forces re-read from PG (old data).
            # If commit succeeds, next read populates fresh data.
            await SlotDefinitionService.invalidate_cache(institution_id)

            await session.commit()

        logger.info(
            "Slot definitions saved for %s (%d slots)",
            institution_id,
            len(updated_ids),
        )

        return updated_ids

    @staticmethod
    async def invalidate_cache(institution_id: str | None = None) -> None:
        """Force cache refresh on next read."""
        from app.core.redis import redis_client

        inst = _resolve_institution(institution_id)
        if redis_client:
            try:
                await redis_client.delete(REDIS_SLOT_DEF_KEY.format(institution_id=inst))
                logger.info("Slot definitions cache invalidated for %s", inst)
            except Exception as e:
                logger.warning("Cache invalidation failed for %s: %s", inst, e)

    @staticmethod
    def resolve_slot(slot_id: int, definitions: dict[str, Any]) -> dict[str, Any] | None:
        """Find a single slot definition by its ID.

        Args:
            slot_id: The slot definition ID (integer)
            definitions: The slot_definitions document dict with 'slots' array.

        Returns:
            The slot dict or None.
        """
        slots: list[dict[str, Any]] = definitions.get("slots", [])
        for s in slots:
            if s.get("id") == slot_id:
                return dict(s)
        return None

    @staticmethod
    def resolve_slot_by_period(
        period_number: int, definitions: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Find a single slot definition by its period number.

        Args:
            period_number: The period number (1, 2, 3...)
            definitions: The slot_definitions document dict with 'slots' array.

        Returns:
            The slot dict or None.
        """
        slots: list[dict[str, Any]] = definitions.get("slots", [])
        for s in slots:
            if s.get("period_number") == period_number:
                return dict(s)
        return None

    @staticmethod
    def get_start_minutes(slot_id: int, definitions: dict[str, Any]) -> int | None:
        """Resolve start time for a slot_id to minutes since midnight."""
        slot = SlotDefinitionService.resolve_slot(slot_id, definitions)
        if slot and slot.get("start"):
            return SlotDefinitionService._to_minutes(slot["start"])
        return None

    @staticmethod
    def get_end_minutes(slot_id: int, definitions: dict[str, Any]) -> int | None:
        """Resolve end time for a slot_id to minutes since midnight."""
        slot = SlotDefinitionService.resolve_slot(slot_id, definitions)
        if slot and slot.get("end"):
            return SlotDefinitionService._to_minutes(slot["end"])
        return None

    @staticmethod
    def is_break_slot(slot_id: int, definitions: dict[str, Any]) -> bool:
        """Check if a slot is a break (lunch, tea break, etc.)."""
        slot = SlotDefinitionService.resolve_slot(slot_id, definitions)
        return slot.get("is_break", False) if slot else False

    @staticmethod
    def _to_minutes(time_str: str) -> int:
        """Convert 'HH:MM' to minutes since midnight."""
        parts = time_str.split(":")
        return int(parts[0]) * 60 + int(parts[1])

    @staticmethod
    def _now_minutes() -> int:
        """Current tenant-local time in minutes since midnight."""
        return time_mod.minutes_since_midnight()

    @staticmethod
    def _get_today_day() -> str:
        return time_mod.today().strftime("%A")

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

        Can accept pre-fetched definitions or resolve them from Redis/PG.
        The assignment dict is mutated and returned with 'start_time' and 'end_time' added.
        """
        if definitions is None:
            definitions = await SlotDefinitionService.get_definitions(institution_id)
        if not definitions:
            assignment["start_time"] = ""
            assignment["end_time"] = ""
            return assignment

        slot_id = assignment.get("slot_definition_id") or assignment.get("slot_id", "")
        if slot_id:
            slot = SlotDefinitionService.resolve_slot(int(slot_id), definitions)
            if slot:
                assignment["start_time"] = slot.get("start", "")
                assignment["end_time"] = slot.get("end", "")
            else:
                assignment["start_time"] = ""
                assignment["end_time"] = ""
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
            slot_id = a.get("slot_definition_id") or a.get("slot_id", "")
            if slot_id:
                slot = SlotDefinitionService.resolve_slot(int(slot_id), definitions)
                if slot:
                    a["start_time"] = slot.get("start", "")
                    a["end_time"] = slot.get("end", "")
                else:
                    a["start_time"] = ""
                    a["end_time"] = ""
            else:
                a["start_time"] = ""
                a["end_time"] = ""

        return assignments
