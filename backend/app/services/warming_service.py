"""
Predictive Warming Service — Timetable-Aware Cache Pre-Heating + Session Lifecycle

Architecture
------------
IntelliAttend traffic is deterministic: we know exactly which sections,
classrooms, and faculty will be active at any given time from the timetable.
This service proactively warms Redis caches BEFORE the class starts so that
the scan window hits Redis exclusively — zero Firestore reads during peak.

Two loops run as long-lived asyncio background tasks:

  1. Cache-warming loop (every 15 min, Redis-locked):
     - Query timetable_assignments for slots starting in the next 60 min
     - Resolve times from slot_definitions
     - Skip break slots (isBreak)
     - Warm roster_cache, devices_cache, geofence for each section/classroom
     - Store upcoming slot list in Redis for other services

  2. Lifecycle loop (every 60 s):
     - Pre-create session docs + Redis state for slots starting within 10 min
     - Auto-terminate sessions past their scheduled end time
"""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta

logger = logging.getLogger(__name__)

_WARMING_INTERVAL_SECONDS = 900  # 15 minutes
_LIFECYCLE_INTERVAL_SECONDS = 60  # 1 minute
_LOOKAHEAD_MINUTES = 60
_PRE_CREATE_LEAD_MINUTES = 10  # pre-create sessions 10 min before start
_CACHE_TTL_UPCOMING = 1800  # 30 min for upcoming slots cache


class WarmingService:

    _warming_task: asyncio.Task | None = None
    _lifecycle_task: asyncio.Task | None = None

    @classmethod
    async def start(cls):
        """Start both background loops."""
        logger.info(
            "WarmingService: Starting cache warming (interval=%ds) and lifecycle (interval=%ds)",
            _WARMING_INTERVAL_SECONDS, _LIFECYCLE_INTERVAL_SECONDS,
        )
        cls._warming_task = asyncio.create_task(cls._warming_loop())
        cls._lifecycle_task = asyncio.create_task(cls._lifecycle_loop())

    @classmethod
    async def stop(cls):
        """Cancel both loops on shutdown."""
        for task in (cls._warming_task, cls._lifecycle_task):
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        cls._warming_task = None
        cls._lifecycle_task = None
        logger.info("WarmingService: Stopped")

    _today_assignments_cache: dict[str, list[dict]] = {}  # day -> assignments (in-memory fallback)

    # ── Loop 1: Cache Warming (infrequent, locked) ─────────────────────────

    @classmethod
    async def _warming_loop(cls):
        """Periodic loop: fetch upcoming assignments and warm caches.

        Also pre-caches ALL today's assignments in Redis so the lifecycle
        loop (every 60s) reads from Redis instead of Firestore — avoids
        scanning hundreds of docs every minute.

        Uses a Redis distributed lock so only ONE Cloud Run instance performs
        warming — prevents redundant Firestore reads from multiple instances.
        """
        lock_key = "warming:lock"
        lock_ttl = _WARMING_INTERVAL_SECONDS
        while True:
            try:
                from app.core.redis import redis_client
                if redis_client:
                    acquired = await redis_client.set(lock_key, "1", nx=True, ex=lock_ttl)
                    if acquired:
                        logger.debug("WarmingService: Acquired lock, running warming cycle")
                        await cls._cache_today_assignments()
                        await cls.warm_upcoming_slots()
                    else:
                        logger.debug("WarmingService: Lock held by another instance, skipping")
                else:
                    await cls._cache_today_assignments()
                    await cls.warm_upcoming_slots()
            except Exception as e:
                logger.error("WarmingService: Error in warming cycle: %s", e)
            await asyncio.sleep(_WARMING_INTERVAL_SECONDS)

    # ── Loop 2: Session Lifecycle (frequent) ────────────────────────────────

    @classmethod
    async def _lifecycle_loop(cls):
        """Fast loop: pre-create sessions + auto-terminate expired ones.

        Uses a separate Redis lock since pre-creation writes to Firestore.
        Reads assignments from Redis cache (populated by _warming_loop) to
        avoid scanning Firestore every 60s.
        """
        lock_key = "lifecycle:lock"
        lock_ttl = _LIFECYCLE_INTERVAL_SECONDS
        while True:
            try:
                from app.core.redis import redis_client
                if redis_client:
                    acquired = await redis_client.set(lock_key, "1", nx=True, ex=lock_ttl)
                    if acquired:
                        now = datetime.now(UTC)
                        await cls._pre_create_upcoming_sessions(now)
                        await cls._auto_terminate_expired_sessions(now)
                    else:
                        logger.debug("Lifecycle: Lock held by another instance")
                else:
                    now = datetime.now(UTC)
                    await cls._pre_create_upcoming_sessions(now)
                    await cls._auto_terminate_expired_sessions(now)
            except Exception as e:
                logger.error("Lifecycle: Error in lifecycle cycle: %s", e)
            await asyncio.sleep(_LIFECYCLE_INTERVAL_SECONDS)

    @classmethod
    async def _cache_today_assignments(cls):
        """Pre-cache ALL today's assignments in Redis.

        The warming loop (every 15 min) calls this so the lifecycle loop
        (every 60s) can read from Redis instead of Firestore.
        Cache key: `warming:today_assignments:{day_of_week}`
        TTL: 30 min (covers 2 warming cycles)
        """
        from app.core.redis import redis_client
        from app.services.timetable_assignment_service import TimetableAssignmentService

        if not redis_client:
            return

        now = datetime.now(UTC)
        day = now.strftime("%A")
        cache_key = f"warming:today_assignments:{day}"

        try:
            assignments = await TimetableAssignmentService.get_all_raw()
            if assignments:
                data = json.dumps(assignments)
                await redis_client.set(cache_key, data, ex=1800)
                logger.debug("Cached %d today's assignments in Redis", len(assignments))
        except Exception as e:
            logger.warning("Failed to cache today's assignments: %s", e)

    @classmethod
    async def _get_cached_time_range_assignments(
        cls, day_of_week: str, time_start: str, time_end: str
    ) -> list[dict] | None:
        """Read today's assignments from Redis cache and filter by time range.

        Returns list of assignments filtered to the time window, or None if
        cache is unavailable/empty (caller should fall back to Firestore).
        """
        from app.core.redis import redis_client
        from app.services.slot_definition_service import SlotDefinitionService

        if not redis_client:
            return None

        try:
            cache_key = f"warming:today_assignments:{day_of_week}"
            cached = await redis_client.get(cache_key)
            if not cached:
                return None

            all_today = json.loads(cached)
            definitions = await SlotDefinitionService.get_definitions()
            if not definitions:
                return None

            filtered = []
            for a in all_today:
                slot_id = a.get("slot_id", "")
                slot = SlotDefinitionService.resolve_slot(slot_id, definitions)
                if not slot or slot.get("isBreak", False):
                    continue
                slot_start = SlotDefinitionService._to_minutes(slot.get("start", ""))
                slot_end = SlotDefinitionService._to_minutes(slot.get("end", ""))
                start_min = SlotDefinitionService._to_minutes(time_start)
                end_min = SlotDefinitionService._to_minutes(time_end)
                if slot_start < end_min and slot_end > start_min:
                    a["start_time"] = slot.get("start", "")
                    a["end_time"] = slot.get("end", "")
                    filtered.append(a)

            return filtered
        except Exception as e:
            logger.debug("Redis time-range read failed: %s", e)
            return None

    # ── Warming: Timetable Query + Cache Pre-Heat ───────────────────────────

    @staticmethod
    async def _fetch_upcoming_assignments(now: datetime) -> list[dict]:
        """Fetch upcoming class assignments, preferring Redis cache.

        Priority:
          1. Redis cache (warming:today_assignments:{day}) — populated by _cache_today_assignments
          2. TimetableAssignmentService query (new schema)
          3. Legacy timetable_slots fallback

        Resolves times from slot_definitions, filters by time window, skips breaks.
        """
        from app.core.redis import redis_client
        from app.services.slot_definition_service import SlotDefinitionService

        day_of_week = now.strftime("%A")
        current_time = now.strftime("%H:%M")
        window_end = (now + timedelta(minutes=_LOOKAHEAD_MINUTES)).strftime("%H:%M")

        # Priority 1: Redis cache (avoids scanning hundreds of Firestore docs every 60s)
        assignments = None
        if redis_client:
            try:
                cache_key = f"warming:today_assignments:{day_of_week}"
                cached = await redis_client.get(cache_key)
                if cached:
                    all_today = json.loads(cached)
                    definitions = await SlotDefinitionService.get_definitions()
                    if definitions:
                        assignments = []
                        for a in all_today:
                            slot_id = a.get("slot_id", "")
                            slot = SlotDefinitionService.resolve_slot(slot_id, definitions)
                            if not slot or slot.get("isBreak", False):
                                continue
                            slot_start = SlotDefinitionService._to_minutes(slot.get("start", ""))
                            slot_end = SlotDefinitionService._to_minutes(slot.get("end", ""))
                            now_min = SlotDefinitionService._to_minutes(current_time)
                            end_min = SlotDefinitionService._to_minutes(window_end)
                            if (slot_start <= end_min and slot_end >= now_min) or \
                               (slot_start >= now_min and slot_start <= end_min):
                                a["start_time"] = slot.get("start", "")
                                a["end_time"] = slot.get("end", "")
                                assignments.append(a)
            except Exception as e:
                logger.debug("Redis cache read failed: %s", e)

        # Priority 2: TimetableAssignmentService (new schema, direct Firestore)
        if not assignments:
            from app.services.timetable_assignment_service import TimetableAssignmentService
            try:
                assignments = await TimetableAssignmentService.get_by_time_range(
                    day_of_week=day_of_week,
                    time_start=current_time,
                    time_end=window_end,
                )
                assignments = [a for a in assignments if not a.get("_is_break", False)]
            except Exception as e:
                logger.debug("New schema query failed: %s", e)

        # Priority 3: Legacy timetable_slots fallback
        if not assignments:
            from app.core.firebase import db
            from google.cloud.firestore_v1.base_query import FieldFilter
            try:
                slots_ref = db.collection("timetable_slots")
                query = (
                    slots_ref
                    .where(filter=FieldFilter("day_of_week", "==", day_of_week))
                    .where(filter=FieldFilter("start_time", ">=", current_time))
                    .where(filter=FieldFilter("start_time", "<=", window_end))
                )
                slot_docs = [doc async for doc in query.stream()]
                assignments = []
                for doc in slot_docs:
                    data = doc.to_dict() or {}
                    assignments.append({
                        "id": doc.id,
                        "slot_id": doc.id,
                        "section_id": data.get("section_id"),
                        "classroom_id": data.get("classroom_id"),
                        "subject_id": data.get("subject_id"),
                        "faculty_emails": data.get("faculty_emails", []),
                        "start_time": data.get("start_time"),
                        "end_time": data.get("end_time"),
                        "faculty_id": data.get("faculty_id", ""),
                        "faculty_name": data.get("faculty_name", ""),
                        "subject_name": data.get("subject_name", ""),
                        "is_lab": data.get("is_lab", False),
                        "smartboard_id": data.get("smartboard_id"),
                        "_is_legacy": True,
                    })
            except Exception as e:
                logger.warning("All query paths failed: %s", e)

        return assignments or []

    @staticmethod
    async def warm_upcoming_slots(now: datetime | None = None):
        """
        Query timetable_assignments for upcoming classes and pre-warm all caches.

        Args:
            now: Override current time (for testing / Cloud Scheduler invocation).
        """
        now = now or datetime.now(UTC)
        window_end = now + timedelta(minutes=_LOOKAHEAD_MINUTES)

        from app.core.firebase import db
        from app.core.redis import redis_client

        if not redis_client:
            logger.warning("WarmingService: Redis unavailable, skipping")
            return

        day_of_week = now.strftime("%A")
        current_time = now.strftime("%H:%M")
        end_time = window_end.strftime("%H:%M")

        assignments = await WarmingService._fetch_upcoming_assignments(now)
        if not assignments:
            logger.debug("WarmingService: No upcoming slots found in next %d min", _LOOKAHEAD_MINUTES)
            return

        slots_list = []
        section_ids: set[str] = set()
        classroom_ids: set[str] = set()

        for a in assignments:
            slots_list.append({
                "slot_id": a.get("id", a.get("slot_id", "")),
                "section_id": a.get("section_id"),
                "classroom_id": a.get("classroom_id"),
                "subject_id": a.get("subject_id"),
                "faculty_emails": a.get("faculty_emails", []),
                "start_time": a.get("start_time"),
                "end_time": a.get("end_time"),
            })
            if a.get("section_id"):
                section_ids.add(a["section_id"])
            if a.get("classroom_id"):
                classroom_ids.add(a["classroom_id"])

        cache_key = f"warming:upcoming_slots:{day_of_week}:{current_time}"
        try:
            await redis_client.set(cache_key, json.dumps(slots_list), ex=_CACHE_TTL_UPCOMING)
        except Exception as e:
            logger.debug("WarmingService: Failed to cache upcoming slots: %s", e)

        logger.info(
            "WarmingService: Found %d upcoming slots (%d sections, %d classrooms)",
            len(slots_list), len(section_ids), len(classroom_ids),
        )

        for section_id in section_ids:
            try:
                await WarmingService._warm_roster(section_id, redis_client)
            except Exception as e:
                logger.warning("WarmingService: Roster warm failed for section %s: %s", section_id, e)

        for section_id in section_ids:
            try:
                await WarmingService._warm_devices(section_id, redis_client)
            except Exception as e:
                logger.warning("WarmingService: Device warm failed for section %s: %s", section_id, e)

        for classroom_id in classroom_ids:
            try:
                await WarmingService._warm_geofence(classroom_id, redis_client)
            except Exception as e:
                logger.warning("WarmingService: Geofence warm failed for classroom %s: %s", classroom_id, e)

    # ── Pre-Creation: Session Documents ──────────────────────────────────────

    @staticmethod
    async def _pre_create_upcoming_sessions(now: datetime) -> None:
        """Pre-create ActiveSessions docs for slots starting within lead time.

        Queries timetable_assignments (with slot_definitions time resolution)
        instead of the legacy timetable_slots. Falls back to legacy if needed.

        For each upcoming assignment:
          1. Compute deterministic session_id from assignment doc_id + date
          2. Skip if session already exists (ACTIVE, IGNITING, SCHEDULED, etc.)
          3. Skip break slots
          4. Create ActiveSessions doc with full metadata + status=SCHEDULED
          5. Hydrate Redis: roster:{id}, devices:{id} (but NOT session:{id} HSET
             — that requires session_secret_half1, which is generated only at
             faculty ignition time, never pre-created)
          6. Store precreated:{id} flag for ignition check
        """
        from app.core.firebase import SERVER_TIMESTAMP, db
        from app.core.redis import redis_client
        from app.core.session_id import generate_deterministic_session_id
        from app.services.timetable_assignment_service import TimetableAssignmentService

        if not redis_client:
            return

        window_end = now + timedelta(minutes=_PRE_CREATE_LEAD_MINUTES)
        day_of_week = now.strftime("%A")
        current_time = now.strftime("%H:%M")
        end_time = window_end.strftime("%H:%M")

        assignments = await WarmingService._fetch_upcoming_assignments(now)
        if not assignments:
            return

        # ── Build set of cancelled slot_ids for today ────────────────────
        # Skip slots that have an APPROVED CANCELLATION override.
        # Uses date-only query + in-memory filtering to avoid needing a
        # composite index on [date, type].
        today_date = now.strftime("%Y-%m-%d")
        cancelled_slots: set[str] = set()
        try:
            overrides = (
                db.collection("timetable_overrides")
                .where(filter=FieldFilter("date", "==", today_date))
                .stream()
            )
            async for override_doc in overrides:
                od = override_doc.to_dict() or {}
                if od.get("type") == "CANCELLATION" and od.get("status") == "APPROVED":
                    cancelled_slots.add(od.get("slot_id"))
        except Exception as e:
            logger.warning("Pre-create: Failed to fetch timetable_overrides: %s", e)

        for a in assignments:
            try:
                assignment_id = a.get("id", a.get("slot_id", ""))
                session_id = generate_deterministic_session_id(slot_id=assignment_id)

                # Skip if slot is cancelled via timetable_overrides
                if assignment_id in cancelled_slots:
                    logger.info(
                        "Pre-create: Skipping cancelled slot %s (session=%s)",
                        assignment_id, session_id,
                    )
                    continue

                # Skip if session already exists in any active state
                existing = await db.collection("sessions").document(session_id).get()
                if existing.exists:
                    status = (existing.to_dict() or {}).get("status")
                    if status not in (None, "ended", "expired", "completed"):
                        continue

                section_id = a.get("section_id") or ""
                classroom_id = a.get("classroom_id") or ""
                faculty_id = a.get("faculty_id") or ""
                faculty_name = a.get("faculty_name") or faculty_id
                subject_id = a.get("subject_id") or ""
                subject_name = a.get("subject_name") or subject_id
                faculty_emails = a.get("faculty_emails", [])
                start_time = a.get("start_time", "")
                end_time_field = a.get("end_time", "")

                # Resolve roster count from cache
                roster_count = 0
                try:
                    cached = await redis_client.scard(f"roster_cache:{section_id}")
                    if cached:
                        roster_count = int(cached)
                except Exception:
                    pass

                # Resolve geofence from cache
                geofence_dict = None
                try:
                    raw = await redis_client.get(f"geofence:{classroom_id}")
                    if raw:
                        gf = json.loads(raw)
                        if gf.get("lat") is not None and gf.get("lng") is not None:
                            geofence_dict = {
                                "lat": gf["lat"],
                                "lng": gf["lng"],
                                "radius_meters": gf.get("radius", 40),
                            }
                except Exception:
                    pass

                # Resolve smartboard_id from classroom assignment
                smartboard_id = None
                try:
                    classroom_doc = await db.collection("classrooms").document(classroom_id).get()
                    if classroom_doc.exists:
                        smartboard_id = classroom_doc.to_dict().get("smartboard_id")
                except Exception:
                    pass

                # ── Firestore: ActiveSessions doc with status=SCHEDULED ──
                session_doc = {
                    "session_id": session_id,
                    "status": "scheduled",
                    "faculty_id": faculty_id,
                    "faculty_name": faculty_name,
                    "classroom_id": classroom_id,
                    "section_id": section_id,
                    "subject_id": subject_id,
                    "subject_name": subject_name,
                    "faculty_emails": faculty_emails,
                    "slot_id": assignment_id,
                    "present_count": 0,
                    "expected_count": roster_count,
                    "rotation_sequence": 0,
                    "start_time": start_time,
                    "end_time": end_time_field,
                    "scheduled_at": SERVER_TIMESTAMP,
                }
                if geofence_dict:
                    session_doc["geofence"] = geofence_dict
                if smartboard_id:
                    session_doc["smart_board_id"] = smartboard_id

                await db.collection("sessions").document(session_id).set(
                    session_doc, merge=True,
                )
                logger.info(
                    "Pre-create: Session %s scheduled (slot=%s, faculty=%s, section=%s)",
                    session_id, assignment_id, faculty_id, section_id,
                )

                # ── Redis: Hydrate roster:{id} SET + devices:{id} HASH ──
                pipeline = redis_client.pipeline()

                try:
                    cached_roster = await redis_client.smembers(f"roster_cache:{section_id}")
                    if cached_roster:
                        pipeline.sadd(f"roster:{session_id}", *cached_roster)
                        pipeline.expire(f"roster:{session_id}", 7200)
                except Exception:
                    pass

                try:
                    cached_devices = await redis_client.hgetall(f"devices_cache:{section_id}")
                    if cached_devices:
                        pipeline.hset(f"devices:{session_id}", mapping=cached_devices)
                        pipeline.expire(f"devices:{session_id}", 7200)
                except Exception:
                    pass

                await pipeline.execute()

                # ── Redis: Mark session as pre-created (NO half1) ──────
                precreated = {
                    "faculty_id": faculty_id,
                    "classroom_id": classroom_id,
                    "section_id": section_id,
                    "subject_id": subject_id,
                    "slot_id": assignment_id,
                    "smartboard_id": smartboard_id or "",
                }
                if geofence_dict:
                    precreated["geofence"] = geofence_dict

                await redis_client.set(
                    f"precreated:{session_id}",
                    json.dumps(precreated),
                    ex=7200,
                )

                if smartboard_id:
                    await redis_client.set(
                        f"board:session:{smartboard_id}",
                        json.dumps({"session_id": session_id, "status": "scheduled"}),
                        ex=7200,
                    )

            except Exception as e:
                logger.warning("Pre-create: Failed for assignment %s: %s", a.get("id", "unknown"), e)

    # ── Auto-Termination ────────────────────────────────────────────────────

    @classmethod
    async def _auto_terminate_expired_sessions(cls, now: datetime) -> None:
        """End sessions that are past their scheduled end time + 10 min grace.

        The SmartBoard starts a force-prompt to take attendance at T-5
        (5 minutes before scheduled end). Faculty may overrun the schedule.
        We grant a 10-minute grace period after the scheduled end_time before
        auto-terminating, giving faculty room to wrap up even if they start
        late or run over.

        Uses timetable_assignments + slot_definitions for time resolution.
        Falls back to legacy timetable_slots if new collections are empty.
        Skips break slots.
        """
        from app.core.firebase import db
        from app.core.session_id import generate_deterministic_session_id
        from app.services.active_sessions_service import ActiveSessionsService
        from app.services.slot_definition_service import SlotDefinitionService
        from app.services.timetable_assignment_service import TimetableAssignmentService

        day_of_week = now.strftime("%A")
        current_time = now.strftime("%H:%M")
        time_window_start = (now - timedelta(hours=1)).strftime("%H:%M")
        grace_cutoff = (now - timedelta(minutes=10)).strftime("%H:%M")

        # Use Redis cache for today's assignments if available
        assignments = await cls._get_cached_time_range_assignments(
            day_of_week=day_of_week,
            time_start=time_window_start,
            time_end=current_time,
        )

        if assignments is None:
            assignments = await TimetableAssignmentService.get_by_time_range(
                day_of_week=day_of_week,
                time_start=time_window_start,
                time_end=current_time,
            )

        if assignments:
            for a in assignments:
                try:
                    if a.get("_is_break", False):
                        continue
                    slot_end = a.get("end_time", "")
                    if slot_end > grace_cutoff:
                        continue

                    assignment_id = a.get("id", a.get("slot_id", ""))
                    session_id = generate_deterministic_session_id(slot_id=assignment_id)
                    session_doc = await db.collection("sessions").document(session_id).get()
                    if not session_doc.exists:
                        continue

                    status = (session_doc.to_dict() or {}).get("status")
                    if status not in ("active", "scheduled", "igniting"):
                        continue

                    logger.info(
                        "Auto-terminate: Ending session %s (assign=%s, status=%s, end_time=%s)",
                        session_id, assignment_id, status, slot_end,
                    )
                    await ActiveSessionsService.end_active_session(session_id)

                except Exception as e:
                    logger.warning("Auto-terminate: Failed for assign %s: %s", a.get("id", "?"), e)
        else:
            # Legacy fallback: query timetable_slots directly
            try:
                slots_ref = db.collection("timetable_slots")
                from google.cloud.firestore_v1.base_query import FieldFilter
                query = (
                    slots_ref
                    .where(filter=FieldFilter("day_of_week", "==", day_of_week))
                    .where(filter=FieldFilter("end_time", ">=", time_window_start))
                    .where(filter=FieldFilter("end_time", "<=", current_time))
                )
                slot_docs = [doc async for doc in query.stream()]
            except Exception as e:
                logger.warning("Auto-terminate: Legacy timetable query failed: %s", e)
                return

            for doc in slot_docs:
                try:
                    data = doc.to_dict() or {}
                    slot_end = data.get("end_time", "")
                    if slot_end > grace_cutoff:
                        continue

                    session_id = generate_deterministic_session_id(slot_id=doc.id)
                    session_doc = await db.collection("sessions").document(session_id).get()
                    if not session_doc.exists:
                        continue

                    status = (session_doc.to_dict() or {}).get("status")
                    if status not in ("active", "scheduled", "igniting"):
                        continue

                    logger.info(
                        "Auto-terminate: Ending session %s (slot=%s, status=%s, end_time=%s)",
                        session_id, doc.id, status, slot_end,
                    )
                    await ActiveSessionsService.end_active_session(session_id)

                except Exception as e:
                    logger.warning("Auto-terminate: Failed for slot %s: %s", doc.id, e)

    # ── Cache Warming Helpers ────────────────────────────────────────────────

    @staticmethod
    async def _warm_roster(section_id: str, redis_client) -> None:
        """Pre-populate roster_cache:{section_id} if not already cached."""
        section_cache_key = f"roster_cache:{section_id}"
        try:
            cached = await redis_client.smembers(section_cache_key)
            if cached:
                logger.debug("WarmingService: Roster already cached for section %s (%d students)", section_id, len(cached))
                return
        except Exception:
            pass

        from app.core.firebase import db
        from google.cloud.firestore_v1.base_query import FieldFilter
        roster = set()
        async for doc in db.collection("students").where(filter=FieldFilter("section_id", "==", section_id)).stream():
            roster.add(doc.id)

        if roster:
            await redis_client.sadd(section_cache_key, *roster)
            await redis_client.expire(section_cache_key, 86400)
            logger.info("WarmingService: Cached roster for section %s (%d students)", section_id, len(roster))

    @staticmethod
    async def _warm_devices(section_id: str, redis_client) -> None:
        """Pre-populate devices_cache:{section_id} if not already cached."""
        device_cache_key = f"devices_cache:{section_id}"
        try:
            cached = await redis_client.hgetall(device_cache_key)
            if cached:
                logger.debug("WarmingService: Devices already cached for section %s (%d devices)", section_id, len(cached))
                return
        except Exception:
            pass

        from app.core.firebase import db
        from google.cloud.firestore_v1.base_query import FieldFilter
        device_map = {}
        async for doc in db.collection("users").where(filter=FieldFilter("section_id", "==", section_id)).stream():
            data = doc.to_dict()
            device_id = data.get("device_id") or data.get("deviceId")
            if device_id:
                device_map[doc.id] = device_id

        if device_map:
            await redis_client.hset(device_cache_key, mapping=device_map)
            await redis_client.expire(device_cache_key, 86400)
            logger.info("WarmingService: Cached devices for section %s (%d devices)", section_id, len(device_map))

    @staticmethod
    async def _warm_geofence(classroom_id: str, redis_client) -> None:
        """Pre-populate geofence cache for a classroom."""
        geofence_key = f"geofence:{classroom_id}"
        try:
            cached = await redis_client.get(geofence_key)
            if cached:
                logger.debug("WarmingService: Geofence already cached for classroom %s", classroom_id)
                return
        except Exception:
            pass

        from app.core.geofence import fetch_room_geofence
        geofence = await fetch_room_geofence(classroom_id)
        if geofence:
            await redis_client.set(geofence_key, json.dumps(geofence), ex=86400)
            logger.info("WarmingService: Cached geofence for classroom %s", classroom_id)

    @staticmethod
    async def warm_all_for_section(section_id: str, classroom_id: str | None = None) -> None:
        """Explicitly warm all caches for a given section (called during ignition fallback)."""
        from app.core.redis import redis_client
        if not redis_client:
            return
        await WarmingService._warm_roster(section_id, redis_client)
        await WarmingService._warm_devices(section_id, redis_client)
        if classroom_id:
            await WarmingService._warm_geofence(classroom_id, redis_client)
