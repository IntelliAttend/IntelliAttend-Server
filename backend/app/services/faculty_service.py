"""
Faculty Service - Aggregates faculty data for mobile sync
"""

import asyncio
import logging
from datetime import datetime
from typing import Any

from google.cloud.firestore import FieldFilter

from app.core.config import settings
from app.core.firebase import db
from app.services.schedule_service import ScheduleService

logger = logging.getLogger(__name__)


class FacultyService:
    COLLECTION_VIEWS = "timetable_views"

    @staticmethod
    async def get_sync_data(faculty_id: str) -> dict[str, Any]:
        """
        Fetches all data needed for faculty mobile app synchronization.

        Phase 4 Optimization: Extreme Performance (Redis -> Firestore View -> Parallel Fetch)
        """
        import json

        from app.core.redis import redis_client

        cache_key = f"timetable:{faculty_id}"

        # 1. Tier 1: Redis Cache (The Ultra-Fast Path < 10ms)
        if redis_client:
            try:
                cached_data = await redis_client.get(cache_key)
                if cached_data:
                    logger.info("⚡ Tier 1 Hit: Returning timetable for %s from Redis", faculty_id)
                    data = json.loads(cached_data)
                    data["current_server_time"] = datetime.utcnow().isoformat()
                    return data
            except Exception as e:
                logger.error("Redis cache read error: %s", e)

        # 2. Tier 2: Pre-Computed Firestore View (The "True" Flatten Fix ~100ms)
        try:
            view_doc = (
                await db.collection(FacultyService.COLLECTION_VIEWS).document(faculty_id).get()
            )
            if view_doc.exists:
                logger.info(
                    "🚀 Tier 2 Hit: Returning pre-computed view for %s from Firestore", faculty_id
                )
                view_data = view_doc.to_dict()
                view_data["current_server_time"] = datetime.utcnow().isoformat()

                # Re-hydrate Redis in the background (Self-Healing)
                if redis_client:
                    asyncio.create_task(
                        redis_client.set(
                            cache_key,
                            json.dumps(view_data),
                            ex=settings.REDIS_CACHE_TTL_HOURS * 3600,
                        )
                    )
                return view_data
        except Exception as e:
            logger.error("Firestore View read error: %s", e)

        # 3. Tier 3: Parallel Fetch (The "Heavy" Fallback ~1.1s)
        logger.warning("⚠️ Tier 3 Fallback: Rebuilding view for %s on the fly", faculty_id)
        response_data = await FacultyService.rebuild_timetable_view(faculty_id, persist=True)
        return response_data

    @staticmethod
    async def rebuild_timetable_view(faculty_id: str, persist: bool = True) -> dict[str, Any]:
        """
        Stage 1 & 2 Parallel Fetch.
        Assembles the full timetable payload and optionally persists it as a View.
        """
        import json

        from app.core.redis import redis_client

        # Stage 1: Broad Parallel Fetch
        tasks = {
            "profile": db.collection("faculty").document(faculty_id).get(),
            "slots": db.collection("timetable_slots")
            .where(filter=FieldFilter("faculty_ids", "array_contains", faculty_id))
            .get(),
            "adhoc_sessions": ScheduleService.get_adhoc_sessions(faculty_id),
        }

        results = await asyncio.gather(*tasks.values(), return_exceptions=True)
        mapped = dict(zip(tasks.keys(), results))

        for key in ["profile", "slots"]:
            if isinstance(mapped[key], Exception):
                logger.error(f"Error fetching stage 1/{key} for {faculty_id}: {mapped[key]}")
                return {"error": "FETCH_ERROR"}

        profile_doc = mapped["profile"]
        if not profile_doc.exists:
            return {"error": "FACULTY_NOT_FOUND"}

        faculty_data = profile_doc.to_dict()
        prefetched_slots = mapped["slots"]
        adhoc_sessions = (
            mapped["adhoc_sessions"] if not isinstance(mapped["adhoc_sessions"], Exception) else []
        )

        # Stage 2: Deep Parallel Fetch
        enrichment_tasks = {
            "weekly_schedule": ScheduleService.get_full_week_schedule(
                faculty_id, prefetched_slots=prefetched_slots
            ),
            "cohorts": FacultyService._get_faculty_cohorts(
                faculty_id, prefetched_slots=prefetched_slots
            ),
        }

        enrich_results = await asyncio.gather(*enrichment_tasks.values(), return_exceptions=True)
        mapped_enrich = dict(zip(enrichment_tasks.keys(), enrich_results))

        # Assemble final response
        response_data = {
            "faculty_id": faculty_id,
            "name": faculty_data.get("name", "Unknown"),
            "email": faculty_data.get("email", ""),
            "department_id": faculty_data.get("department_id", ""),
            "designation": faculty_data.get("designation"),
            "cohorts": (
                mapped_enrich.get("cohorts", [])
                if not isinstance(mapped_enrich.get("cohorts"), Exception)
                else []
            ),
            "weekly_schedule": (
                mapped_enrich.get("weekly_schedule", [])
                if not isinstance(mapped_enrich.get("weekly_schedule"), Exception)
                else []
            ),
            "adhoc_sessions": adhoc_sessions,
            "current_server_time": datetime.utcnow().isoformat(),
            "timezone": "UTC",
        }

        if persist:
            # Update Firestore View (The "Golden" Document)
            await db.collection(FacultyService.COLLECTION_VIEWS).document(faculty_id).set(
                response_data
            )
            logger.info("📀 View Persisted: Timetable for %s saved to Firestore views", faculty_id)

            # Update Redis Cache
            if redis_client:
                try:
                    await redis_client.set(
                        f"timetable:{faculty_id}",
                        json.dumps(response_data),
                        ex=settings.REDIS_CACHE_TTL_HOURS * 3600,
                    )
                except Exception as e:
                    logger.error("Redis cache write during rebuild error: %s", e)

        return response_data

    @staticmethod
    async def invalidate_cache(faculty_id: str):
        """
        Forcefully invalidate the Redis cache for a specific faculty.
        As defined in Phase 3.1: Admin-driven cache eviction.
        """
        from app.core.redis import redis_client
        from app.services.notification_service import NotificationService

        cache_key = f"timetable:{faculty_id}"

        # 1. Clear Redis cache
        if redis_client:
            deleted = await redis_client.delete(cache_key)
            if deleted:
                logger.info("🗑️ Cache Evicted: Timetable for %s removed from Redis", faculty_id)

        # 1.1 Clear Firestore View (Tier 2) - Mandatory for real-time consistency
        try:
            await db.collection(FacultyService.COLLECTION_VIEWS).document(faculty_id).delete()
            logger.info(
                "📀 View Purged: Pre-computed timetable for %s deleted from Firestore", faculty_id
            )
        except Exception as e:
            logger.warning("Failed to clear Firestore view for %s: %s", faculty_id, e)

        # 2. Trigger Silent FCM Sync Ping (Pulse 3.2)
        # Mobile app Kotlin background worker will wake up and call /sync
        try:
            await NotificationService.send_silent_sync_ping(faculty_id)
            logger.info("📡 FCM: Triggered silent sync for faculty %s", faculty_id)
        except Exception as e:
            logger.error("Failed to send silent sync ping for %s: %s", faculty_id, e)

        return {"success": True, "faculty_id": faculty_id, "action": "cache_evicted_and_fcm_sent"}

    @staticmethod
    async def _get_faculty_cohorts(
        faculty_id: str, prefetched_slots: list = None
    ) -> list[dict[str, Any]]:
        """
        Internal helper to fetch unique cohorts (Year + Section + Subject).
        Optimized to avoid N+1 queries.
        """
        if prefetched_slots is None:
            slots_query = db.collection("timetable_slots").where(
                filter=FieldFilter("faculty_ids", "array_contains", faculty_id)
            )
            slots_stream = slots_query.stream()
            all_slots = [doc.to_dict() async for doc in slots_stream]
        else:
            all_slots = [
                doc.to_dict() if hasattr(doc, "to_dict") else doc for doc in prefetched_slots
            ]

        cohorts_map = {}
        subject_ids = set()
        section_ids = set()

        # Phase 1: Collect unique cohorts and IDs
        for data in all_slots:
            sub_id = data.get("subject_id")
            sec_id = data.get("section_id")
            if not sub_id or not sec_id:
                continue

            key = f"{sec_id}_{sub_id}"
            if key not in cohorts_map:
                cohorts_map[key] = {"subject_id": sub_id, "section_id": sec_id}
                subject_ids.add(sub_id)
                section_ids.add(sec_id)

        if not cohorts_map:
            return []

        # Phase 2: Batch fetch related data
        subjects_task = [db.collection("subjects").document(sid).get() for sid in subject_ids]
        sections_task = [db.collection("sections").document(sid).get() for sid in section_ids]

        all_lookups = await asyncio.gather(*subjects_task, *sections_task)
        lookup_map = {doc.id: (doc.to_dict() if doc.exists else {}) for doc in all_lookups}

        # Phase 3: Assemble results
        final_cohorts = []
        for key, ids in cohorts_map.items():
            sub_id = ids["subject_id"]
            sec_id = ids["section_id"]
            sub_data = lookup_map.get(sub_id, {})
            sec_data = lookup_map.get(sec_id, {})

            final_cohorts.append(
                {
                    "year": sec_data.get("year", 0),
                    "section_id": sec_id,
                    "section_name": sec_data.get("section_name", "Unknown"),
                    "subject_id": sub_id,
                    "subject_name": sub_data.get("subject_name", "Unknown"),
                    "subject_code": sub_data.get("subject_code", "Unknown"),
                }
            )

        return final_cohorts
