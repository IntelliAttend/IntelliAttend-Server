"""
Predictive Warming Service — Timetable-Aware Cache Pre-Heating + Session Lifecycle

Architecture
-----------
IntelliAttend traffic is deterministic: we know exactly which sections,
classrooms, and faculty will be active at any given time from the timetable.
This service proactively warms Redis caches BEFORE the class starts so that
the scan window hits Redis exclusively — zero Firestore reads during peak.

Two loops run as long-lived asyncio background tasks:

  1. Golden-hour hydration (8:30 AM IST + startup, with retry):
     - The ONE AND ONLY periodic Firestore read — fetches today's assignments
     - Everything else reads from Redis RAM for the rest of the day

  2. Lifecycle loop (every 300 s, Redis-only):
     - Reads assignments from Redis cache (zero Firestore reads)
     - If Redis cache is cold, skips and triggers re-hydration
     - Pre-create session docs + Redis state for slots starting within 10 min
     - Auto-terminate sessions past their scheduled end time
"""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler


logger = logging.getLogger(__name__)


def _safe_json_dumps(data: Any) -> str:
    """Serialize to JSON, converting non-serializable types (e.g. Firestore timestamps) to strings."""
    class SafeEncoder(json.JSONEncoder):
        def default(self, obj):
            try:
                return super().default(obj)
            except TypeError:
                return str(obj)
    return json.dumps(data, cls=SafeEncoder)

_WARMING_INTERVAL_SECONDS = 900  # 15 minutes
_LIFECYCLE_INTERVAL_SECONDS = 300  # 5 minutes — avoids Firestore quota exhaustion on Spark plan
_LOOKAHEAD_MINUTES = 60
_PRE_CREATE_LEAD_MINUTES = 10  # pre-create sessions 10 min before start
_CACHE_TTL_UPCOMING = 1800  # 30 min for upcoming slots cache


class WarmingService:

    _lifecycle_task: asyncio.Task | None = None
    _scheduler: AsyncIOScheduler | None = None
    _hydration_in_progress: bool = False

    @classmethod
    async def start(cls):
        """Start the lifecycle loop and schedule daily 8:30 AM IST hydration."""
        cls._lifecycle_task = asyncio.create_task(cls._lifecycle_loop())

        cls._scheduler = AsyncIOScheduler()
        cls._scheduler.add_job(
            cls.execute_golden_hour_hydration,
            "cron",
            hour=8,
            minute=30,
            timezone="Asia/Kolkata",
            id="golden_hour_hydration",
            replace_existing=True,
        )
        cls._scheduler.start()

        # Check if Redis has today's hydration data — if missing, hydrate immediately
        # Covers: server restarts mid-day, ephemeral Redis wipe, first deploy
        from app.core.redis import redis_client
        if redis_client:
            now_ist = datetime.now(ZoneInfo("Asia/Kolkata"))
            today_key = f"active_day_matrix:{now_ist.strftime('%A')}"
            try:
                exists = await redis_client.exists(today_key)
                if not exists:
                    logger.warning("WarmingService: Redis missing today's hydration — triggering immediate re-hydration")
                    asyncio.ensure_future(cls.execute_golden_hour_hydration())
            except Exception:
                asyncio.ensure_future(cls.execute_golden_hour_hydration())
        else:
            asyncio.ensure_future(cls.execute_golden_hour_hydration())

        logger.info("WarmingService: Started — daily 8:30 AM hydration + 300s lifecycle loop")

    @classmethod
    async def stop(cls):
        """Shutdown scheduler and cancel lifecycle loop."""
        if cls._scheduler:
            cls._scheduler.shutdown(wait=False)
            cls._scheduler = None
        if cls._lifecycle_task:
            cls._lifecycle_task.cancel()
            try:
                await cls._lifecycle_task
            except asyncio.CancelledError:
                pass
        cls._lifecycle_task = None
        logger.info("WarmingService: Stopped")

    _today_assignments_cache: dict[str, list[dict]] = {}  # day -> assignments (in-memory fallback)

    # ── 8:30 AM Golden Hour Hydration ──────────────────────────────────────

    @classmethod
    async def execute_golden_hour_hydration(cls):
        """Single daily fetch: pull today's assignments and hydrate Redis.

        Called by APScheduler at 8:30 AM IST and on startup if past 8:30 AM.
        This is the ONLY periodic Firestore read for schedule data —
        everything else reads from Redis RAM for the rest of the day.
        Retries up to 10 times with exponential backoff (max 300s delay).
        Uses a class-level guard to prevent overlapping hydration attempts.
        """
        if cls._hydration_in_progress:
            logger.debug("Hydration: Already in progress — skipping duplicate trigger")
            return
        cls._hydration_in_progress = True
        try:
            max_attempts = 10
            backoff = 2
            last_error = None
            for attempt in range(1, max_attempts + 1):
                try:
                    logger.info("Hydration: Attempt %d/%d", attempt, max_attempts)
                    await cls._execute_hydration_once()
                    return
                except Exception as e:
                    last_error = e
                    err_str = str(e)
                    if "429" in err_str or "Quota" in err_str or "RESOURCE_EXHAUSTED" in err_str or attempt < max_attempts:
                        wait = min(backoff ** attempt, 300)
                        logger.warning(
                            "Hydration: Attempt %d failed (%s) — retrying in %ds",
                            attempt, e, wait,
                        )
                        await asyncio.sleep(wait)
            logger.critical("Hydration: All %d attempts failed — last error: %s", max_attempts, last_error)
        finally:
            cls._hydration_in_progress = False

    @classmethod
    async def _execute_hydration_once(cls):
        """Single hydration attempt — called by execute_golden_hour_hydration."""
        from app.core.redis import redis_client
        from app.services.academic.timetable_assignment_service import TimetableAssignmentService

        if not redis_client:
            logger.warning("Hydration: Redis unavailable, skipping")
            return

        now_ist = datetime.now(ZoneInfo("Asia/Kolkata"))
        current_day = now_ist.strftime("%A")
        redis_key = f"active_day_matrix:{current_day}"

        today_assignments = await TimetableAssignmentService.find(
            filters={"day_of_week": current_day}
        )
        if not today_assignments:
            logger.error("Hydration: No assignments found for %s on production!", current_day)
            return

        definitions = None
        try:
            from app.services.academic.slot_definition_service import SlotDefinitionService
            definitions = await SlotDefinitionService.get_definitions()
        except Exception:
            pass

        await redis_client.set(redis_key, _safe_json_dumps({
            "assignments": today_assignments,
            "definitions": definitions,
            "hydrated_at": now_ist.isoformat(),
            "day": current_day,
        }), ex=50400)

        await cls.populate_redis_distinct_lookups(today_assignments, redis_client)
        logger.info("Hydration: Cached %d assignments for %s (14h TTL)", len(today_assignments), current_day)

    @staticmethod
    async def populate_redis_distinct_lookups(
        assignments: list[dict], redis_client
    ) -> None:
        """Extract distinct IDs from today's assignments into Redis sets.

        Eliminates the need for get_distinct_*() full-collection scans.
        """
        faculty_ids: set[str] = set()
        section_ids: set[str] = set()
        classroom_ids: set[str] = set()

        for a in assignments:
            fid = a.get("faculty_id")
            if fid:
                faculty_ids.add(fid)
            for email in a.get("faculty_emails", []):
                if email:
                    faculty_ids.add(email)
            sid = a.get("section_id")
            if sid:
                section_ids.add(sid)
            cid = a.get("classroom_id")
            if cid:
                classroom_ids.add(cid)

        pipeline = redis_client.pipeline()
        if faculty_ids:
            pipeline.delete("distinct:faculty_ids")
            pipeline.sadd("distinct:faculty_ids", *faculty_ids)
            pipeline.expire("distinct:faculty_ids", 50400)
        if section_ids:
            pipeline.delete("distinct:section_ids")
            pipeline.sadd("distinct:section_ids", *section_ids)
            pipeline.expire("distinct:section_ids", 50400)
        if classroom_ids:
            pipeline.delete("distinct:classroom_ids")
            pipeline.sadd("distinct:classroom_ids", *classroom_ids)
            pipeline.expire("distinct:classroom_ids", 50400)
        await pipeline.execute()

        logger.info(
            "Hydration: Cached distinct IDs — %d faculty, %d sections, %d classrooms",
            len(faculty_ids), len(section_ids), len(classroom_ids),
        )

    # ── Loop 2: Session Lifecycle (frequent) ────────────────────────────────

    @classmethod
    async def _lifecycle_loop(cls):
        """Pre-create sessions + auto-terminate expired ones.

        Reads ALL data from Redis cache — ZERO Firestore reads.
        If Redis cache is cold (hydration missing), skips the cycle and
        triggers a re-hydration attempt instead of falling through to Firestore.
        Applies exponential backoff on 429 (quota) errors from writes.
        """
        lock_key = "lifecycle:lock"
        lock_ttl = _LIFECYCLE_INTERVAL_SECONDS
        backoff = 1
        hydrate_cycle_count = 0
        while True:
            try:
                from app.core.redis import redis_client
                if redis_client:
                    acquired = await redis_client.set(lock_key, "1", nx=True, ex=lock_ttl)
                    if acquired:
                        now = datetime.now(UTC)
                        day_key = f"active_day_matrix:{now.strftime('%A')}"
                        hydration_exists = await redis_client.exists(day_key)
                        if not hydration_exists:
                            hydrate_cycle_count += 1
                            # Retry hydration on every 3rd cycle (every ~15 min)
                            # and always on the first miss.
                            if hydrate_cycle_count == 1 or hydrate_cycle_count % 3 == 0:
                                logger.warning("Lifecycle: Redis hydration missing — triggering re-hydration")
                                asyncio.ensure_future(cls.execute_golden_hour_hydration())
                        else:
                            hydrate_cycle_count = 0
                            await cls._pre_create_upcoming_sessions(now)
                            await cls._auto_terminate_expired_sessions(now)
                            backoff = 1
                    else:
                        logger.debug("Lifecycle: Lock held by another instance")
                else:
                    hydrate_cycle_count = 0
                    now = datetime.now(UTC)
                    await cls._pre_create_upcoming_sessions(now)
                    await cls._auto_terminate_expired_sessions(now)
                    backoff = 1
            except Exception as e:
                err_str = str(e)
                if "429" in err_str or "Quota" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                    backoff = min(backoff * 2, 3600)
                    logger.warning("Lifecycle: Firestore quota error — backing off %ds: %s", backoff, e)
                    await asyncio.sleep(backoff)
                    continue
                logger.error("Lifecycle: Error in lifecycle cycle: %s", e)
                backoff = 1
            await asyncio.sleep(_LIFECYCLE_INTERVAL_SECONDS)

    @classmethod
    async def _cache_today_assignments(cls):
        """Pre-cache today's assignments in Redis with day-filtered query.

        Falls back to the hydrated daily matrix key if available.
        Cache key: `warming:today_assignments:{day_of_week}`
        TTL: 2 hours (refresh-safe window)
        """
        from app.core.redis import redis_client
        from app.services.academic.timetable_assignment_service import TimetableAssignmentService

        if not redis_client:
            return

        now = datetime.now(UTC)
        day = now.strftime("%A")
        cache_key = f"warming:today_assignments:{day}"

        try:
            existing = await redis_client.get(cache_key)
            ttl = await redis_client.ttl(cache_key)
            if existing and ttl > 600:
                logger.debug("Today's assignments cache still fresh (TTL=%ds), skipping", ttl)
                return
        except Exception:
            pass

        try:
            assignments = await TimetableAssignmentService.find(
                filters={"day_of_week": day}
            )
            if assignments:
                data = json.dumps(assignments)
                await redis_client.set(cache_key, data, ex=7200)
                logger.debug("Cached %d today's assignments in Redis (day-filtered)", len(assignments))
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
        from app.services.academic.slot_definition_service import SlotDefinitionService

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
        """Fetch upcoming class assignments from Redis cache ONLY.

        Returns assignments from Redis (populated by golden-hour hydration).
        If Redis cache is unavailable or cold, returns empty list — caller
        should skip the cycle rather than falling through to Firestore.
        """
        from app.core.redis import redis_client
        from app.services.academic.slot_definition_service import SlotDefinitionService

        if not redis_client:
            return []

        day_of_week = now.strftime("%A")
        current_time = now.strftime("%H:%M")
        window_end = (now + timedelta(minutes=_LOOKAHEAD_MINUTES)).strftime("%H:%M")

        assignments = None
        try:
            redis_data = await redis_client.get(f"active_day_matrix:{day_of_week}")
            if redis_data:
                matrix = json.loads(redis_data)
                all_today = matrix.get("assignments", [])
                definitions = matrix.get("definitions")
            else:
                cache_key = f"warming:today_assignments:{day_of_week}"
                cached = await redis_client.get(cache_key)
                all_today = json.loads(cached) if cached else []
                definitions = None

            if all_today:
                if not definitions:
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
            await redis_client.set(cache_key, _safe_json_dumps(slots_list), ex=_CACHE_TTL_UPCOMING)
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

        Reads all data from Redis cache — ZERO Firestore reads for lookups.
        Only Firestore writes for actual session creation.

        For each upcoming assignment:
          1. Compute deterministic session_id from assignment doc_id + date
          2. Skip if session already exists (checked via Redis cache)
          3. Skip break slots
          4. Create ActiveSessions doc with full metadata + status=SCHEDULED
          5. Hydrate Redis: roster:{id}, devices:{id} (but NOT session:{id} HSET
             — that requires session_secret_half1, which is generated only at
             faculty ignition time, never pre-created)
          6. Store precreated:{id} flag for ignition check
        """
        from app.core.redis import redis_client
        from app.core.session_id import generate_deterministic_session_id

        if not redis_client:
            return

        window_end = now + timedelta(minutes=_PRE_CREATE_LEAD_MINUTES)
        day_of_week = now.strftime("%A")
        today_date = now.strftime("%Y-%m-%d")

        assignments = await WarmingService._fetch_upcoming_assignments(now)
        if not assignments:
            return

        # ── Load cancelled slots from Redis cache ─────────────────────────
        # Cached by the golden-hour hydration or the cancel endpoint.
        cancelled_slots: set[str] = set()
        try:
            cached_cancelled = await redis_client.get(f"cancelled_slots:{today_date}")
            if cached_cancelled:
                cancelled_slots = set(json.loads(cached_cancelled))
        except Exception as e:
            logger.debug("Pre-create: Failed to read cancelled slots cache: %s", e)

        for a in assignments:
            try:
                assignment_id = a.get("id", a.get("slot_id", ""))
                session_id = generate_deterministic_session_id(slot_id=assignment_id)

                # Skip if slot is cancelled
                if assignment_id in cancelled_slots:
                    logger.info(
                        "Pre-create: Skipping cancelled slot %s (session=%s)",
                        assignment_id, session_id,
                    )
                    continue

                # Fast path: check Redis precreated flag to avoid Firestore read
                precreated_exists = await redis_client.exists(f"precreated:{session_id}")
                if precreated_exists:
                    continue

                # Check Redis session status cache (populated on first check)
                raw_cache = await redis_client.hget(f"session_status_cache:{today_date}", session_id)
                cached_status = raw_cache.decode() if isinstance(raw_cache, bytes) else raw_cache
                if cached_status and cached_status not in ("ended", "expired", "completed", ""):
                    continue

                # Cache miss — check Firestore exactly once and cache the result
                existing = await db.collection("sessions").document(session_id).get()
                if existing.exists:
                    status = (existing.to_dict() or {}).get("status", "")
                    await redis_client.hset(f"session_status_cache:{today_date}", session_id, status)
                    await redis_client.expire(f"session_status_cache:{today_date}", 86400)
                    if status not in (None, "ended", "expired", "completed", ""):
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

                # Resolve smartboard_id from classroom assignment (cached)
                smartboard_id = None
                try:
                    from app.core.doc_cache import get_cached_doc
                    classroom_doc = await get_cached_doc("classrooms", classroom_id)
                    if classroom_doc:
                        smartboard_id = classroom_doc.get("smartboard_id")
                except Exception:
                    pass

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
                    _safe_json_dumps(precreated),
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

        Reads ALL data from Redis cache — ZERO Firestore reads for lookups.
        Only Firestore writes for actual session termination.

        The SmartBoard starts a force-prompt to take attendance at T-5
        (5 minutes before scheduled end). Faculty may overrun the schedule.
        We grant a 10-minute grace period after the scheduled end_time before
        auto-terminating, giving faculty room to wrap up even if they start
        late or run over.

        Uses timetable_assignments + slot_definitions for time resolution.
        Skips break slots.
        """
        from app.core.redis import redis_client
        from app.core.session_id import generate_deterministic_session_id
        from app.services.auth.active_sessions_service import ActiveSessionsService

        if not redis_client:
            return

        day_of_week = now.strftime("%A")
        current_time = now.strftime("%H:%M")
        time_window_start = (now - timedelta(hours=1)).strftime("%H:%M")
        grace_cutoff = (now - timedelta(minutes=10)).strftime("%H:%M")
        today_date = now.strftime("%Y-%m-%d")

        # Use Redis cache for today's assignments (returns None if cache miss)
        assignments = await cls._get_cached_time_range_assignments(
            day_of_week=day_of_week,
            time_start=time_window_start,
            time_end=current_time,
        )

        if not assignments:
            return

        for a in assignments:
            try:
                if a.get("_is_break", False):
                    continue
                slot_end = a.get("end_time", "")
                if slot_end > grace_cutoff:
                    continue

                assignment_id = a.get("id", a.get("slot_id", ""))
                session_id = generate_deterministic_session_id(slot_id=assignment_id)

                # Check session status from Redis cache (avoids Firestore read)
                raw_status = await redis_client.hget(f"session_status_cache:{today_date}", session_id)
                cached_status = raw_status.decode() if isinstance(raw_status, bytes) else raw_status
                if cached_status and cached_status not in ("active", "scheduled", "igniting"):
                    continue
                if not cached_status:
                    # Cache miss — check Firestore once and cache result
                    session_doc = await db.collection("sessions").document(session_id).get()
                    if not session_doc.exists:
                        await redis_client.hset(f"session_status_cache:{today_date}", session_id, "nonexistent")
                        continue
                    cached_status = (session_doc.to_dict() or {}).get("status", "")
                    await redis_client.hset(f"session_status_cache:{today_date}", session_id, cached_status)
                    await redis_client.expire(f"session_status_cache:{today_date}", 86400)
                    if cached_status not in ("active", "scheduled", "igniting"):
                        continue

                logger.info(
                    "Auto-terminate: Ending session %s (assign=%s, status=%s, end_time=%s)",
                    session_id, assignment_id, cached_status, slot_end,
                )
                await ActiveSessionsService.end_active_session(session_id)

            except Exception as e:
                logger.warning("Auto-terminate: Failed for assign %s: %s", a.get("id", "?"), e)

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

        roster = set()
        try:
            from app.core.database import get_session_factory
            from app.models.user import User
            from app.models.student_profile import StudentProfile
            from sqlalchemy import select

            factory = get_session_factory()
            async with factory() as session:
                stmt = (
                    select(User.id)
                    .join(StudentProfile, StudentProfile.user_id == User.id)
                    .where(StudentProfile.section_id == section_id)
                    .where(User.is_active == True)
                )
                result = await session.execute(stmt)
                for row in result.all():
                    roster.add(row[0])
        except Exception as e:
            logger.warning("WarmingService: PG roster fetch failed for section %s: %s", section_id, e)
            return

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

        device_map = {}
        try:
            from app.core.database import get_session_factory
            from app.models.user import User
            from app.models.student_profile import StudentProfile
            from app.models.department import Device as DeviceModel
            from sqlalchemy import select

            factory = get_session_factory()
            async with factory() as session:
                stmt = (
                    select(User.firebase_uid, DeviceModel.device_fingerprint)
                    .join(StudentProfile, StudentProfile.user_id == User.id)
                    .outerjoin(DeviceModel, DeviceModel.user_id == User.id)
                    .where(StudentProfile.section_id == section_id)
                    .where(User.is_active == True)
                    .where(DeviceModel.device_fingerprint.isnot(None))
                )
                result = await session.execute(stmt)
                for fb_uid, fp in result.all():
                    if fb_uid and fp:
                        device_map[fb_uid] = fp
        except Exception as e:
            logger.warning("WarmingService: PG device fetch failed for section %s: %s", section_id, e)
            return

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
            await redis_client.set(geofence_key, _safe_json_dumps(geofence), ex=86400)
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
