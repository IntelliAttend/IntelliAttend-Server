"""
Faculty Service - Aggregates faculty data for mobile sync

v5.0 Manifest Architecture:
  Replaces nested subcollection reads with a single consolidated
  faculty_manifests/{email} document containing:
    - faculty_profile (embedded)
    - cohorts (embedded array)
    - rosters (embedded map of cohort_key → student arrays)
    - schedule (embedded map of day → slot arrays)
    - adhoc_sessions (embedded array)
    - manifest_hash (SHA-256 for client-side staleness check)
"""

import asyncio
import hashlib
import json as json_lib
import logging
from datetime import UTC, datetime, timezone
from typing import Any

from app.core.config import settings
from app.core.tenancy.repository import scope_select
from app.services.academic.schedule_service import ScheduleService

logger = logging.getLogger(__name__)


class FacultyService:
    COLLECTION_VIEWS = "timetable_views"
    COLLECTION_MANIFESTS = "faculty_manifests"

    @staticmethod
    async def get_incremental_sync(faculty_id: str, since: str) -> dict[str, Any]:
        """
        Return only data that changed after `since` timestamp.
        If since >= last_updated, returns {"unchanged": True}.
        Now reads last_updated from the meta doc.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def get_sync_data(faculty_id: str) -> dict[str, Any]:
        """
        Fetches all data needed for faculty mobile app synchronization.

        Tier 1: Redis cache (ultra-fast < 10ms)
        Tier 2: Firestore meta doc + subcollections assembled in parallel (~200ms)
        Tier 3: Full rebuild on the fly (~1.1s)
        """
        import json

        from app.core.redis import redis_client, tenant_key

        cache_key = tenant_key(f"timetable:{faculty_id}")

        # 1. Tier 1: Redis Cache
        if redis_client:
            try:
                cached_data = await redis_client.get(cache_key)
                if cached_data:
                    logger.info("⚡ Tier 1 Hit: Returning timetable for %s from Redis", faculty_id)
                    data = json.loads(cached_data)
                    data["current_server_time"] = datetime.now(UTC).isoformat()
                    return data  # type: ignore[no-any-return]
            except Exception as e:
                logger.error("Redis cache read error: %s", e)

        # 2. Tier 2: Redis only — Firestore subcollections removed
        # Fall through to Tier 3 which rebuilds from PG

        # 3. Tier 3: Full rebuild
        logger.warning("⚠️ Tier 3 Fallback: Rebuilding view for %s on the fly", faculty_id)
        response_data = await FacultyService.rebuild_timetable_view(faculty_id, persist=True)
        return response_data

    @staticmethod
    async def _assemble_full_view(faculty_id: str, meta_data: dict) -> dict[str, Any]:
        """Assemble the full sync payload from meta doc + subcollections."""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def rebuild_timetable_view(faculty_id: str, persist: bool = True) -> dict[str, Any]:
        """
        Stage 1 & 2 Parallel Fetch.
        Assembles the full timetable payload and persists as split subcollections:
          - Meta doc:  timetable_views/{faculty_id}              (profile + cohorts + timestamps)
          - Schedule:  timetable_views/{faculty_id}/schedule/{day} (per-day slot arrays)
          - Rosters:   timetable_views/{faculty_id}/rosters/{key}  (per-cohort student lists)
          - Adhoc:     timetable_views/{faculty_id}/adhoc/{id}     (adhoc session docs)
        """
        import json

        from app.core.redis import redis_client, tenant_key
        from app.services.academic.timetable_assignment_service import TimetableAssignmentService

        # Stage 1: Broad Parallel Fetch — try new schema first
        try:
            new_assignments = await TimetableAssignmentService.get_all_by_faculty(faculty_id)
        except Exception:
            new_assignments = []

        try:
            from sqlalchemy import select

            from app.core.database import get_session_factory
            from app.models.department import Department
            from app.models.faculty_profile import FacultyProfile as FP
            from app.models.user import User

            factory = get_session_factory()
            async with factory() as session:
                f_stmt = (
                    scope_select(select(User, FP, Department.name), User)
                    .outerjoin(FP, User.id == FP.user_id)
                    .outerjoin(Department, FP.department_id == Department.id)
                    .where(User.id == faculty_id)
                )
                f_result = await session.execute(f_stmt)
                f_row = f_result.one_or_none()

                if not f_row:
                    return {"error": "FACULTY_NOT_FOUND"}

                user, fp, dept_name = f_row
                faculty_data = {
                    "name": user.name,
                    "email": user.email,
                    "department_id": fp.department_id if fp else "",
                    "designation": fp.designation if fp else "",
                }
        except Exception as e:
            logger.error(f"Error fetching faculty {faculty_id}: {e}")
            return {"error": "FETCH_ERROR"}

        prefetched_slots = new_assignments if new_assignments else []
        adhoc_sessions = []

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

        cohorts = (
            mapped_enrich.get("cohorts", [])
            if not isinstance(mapped_enrich.get("cohorts"), Exception)
            else []
        )

        # Stage 3: Student Rosters (depends on cohorts from Stage 2)
        student_rosters = await FacultyService._get_student_rosters(cohorts)

        now_iso = datetime.now(UTC).isoformat()

        # ── Meta doc: profile + cohorts + timestamps ──
        meta_data = {
            "faculty_id": faculty_id,
            "name": faculty_data.get("name", "Unknown"),
            "email": faculty_data.get("email", ""),
            "department_id": faculty_data.get("department_id", ""),
            "designation": faculty_data.get("designation"),
            "cohorts": cohorts,
            "last_updated": now_iso,
            "timezone": "UTC",
        }

        weekly_schedule = (
            mapped_enrich.get("weekly_schedule", [])
            if not isinstance(mapped_enrich.get("weekly_schedule"), Exception)
            else []
        )

        # ── Assemble full payload for Redis cache ──
        full_payload = {
            "faculty_id": faculty_id,
            "name": meta_data["name"],
            "email": meta_data["email"],
            "department_id": meta_data["department_id"],
            "designation": meta_data["designation"],
            "cohorts": cohorts,
            "student_rosters": student_rosters,
            "weekly_schedule": weekly_schedule,
            "adhoc_sessions": adhoc_sessions,
            "current_server_time": now_iso,
            "last_updated": now_iso,
            "timezone": "UTC",
        }

        if persist:
            # Update Redis Cache (full payload for Tier 1)
            if redis_client:
                try:
                    await redis_client.set(
                        tenant_key(f"timetable:{faculty_id}"),
                        json.dumps(full_payload),
                        ex=settings.REDIS_CACHE_TTL_HOURS * 3600,
                    )
                except Exception as e:
                    logger.error("Redis cache write during rebuild error: %s", e)

            logger.info(
                "Timetable view rebuilt for %s (meta + %d schedule + %d rosters + %d adhoc) — cached in Redis",
                faculty_id,
                len(weekly_schedule),
                len(student_rosters),
                len(adhoc_sessions),
            )

        return full_payload

    @staticmethod
    async def invalidate_cache(faculty_id: str):
        """
        Forcefully invalidate cache and rebuild both manifest (v5.0) and
        legacy view. This bumps faculty_manifests manifest_hash so mobile
        apps detect the change on their next sync check.
        """
        from app.core.redis import redis_client, tenant_key
        from app.services.notification_service import NotificationService

        cache_key = tenant_key(f"timetable:{faculty_id}")

        # 1. Clear Redis cache
        if redis_client:
            deleted = await redis_client.delete(cache_key)
            if deleted:
                logger.info("🗑️ Cache Evicted: Timetable for %s removed from Redis", faculty_id)

        # 2. Rebuild v5.0 consolidated manifest (primary mobile data source)
        try:
            await FacultyService.rebuild_manifest(faculty_id)
            logger.info("📜 Manifest Rebuilt: faculty_manifests/%s", faculty_id)
        except Exception as e:
            logger.warning("Failed to rebuild manifest for %s: %s", faculty_id, e)

        # 3. Rebuild legacy subcollection view (backward compat for old app versions)
        try:
            await FacultyService.rebuild_timetable_view(faculty_id, persist=True)
            logger.info("📀 Legacy View Rebuilt: timetable_views/%s", faculty_id)
        except Exception as e:
            logger.warning("Failed to rebuild legacy view for %s: %s", faculty_id, e)

        # 4. Trigger Silent FCM Sync Ping
        try:
            await NotificationService.send_silent_sync_ping(faculty_id)
            logger.info("📡 FCM: Triggered silent sync for faculty %s", faculty_id)
        except Exception as e:
            logger.error("Failed to send silent sync ping for %s: %s", faculty_id, e)

        return {
            "success": True,
            "faculty_id": faculty_id,
            "action": "manifest_rebuilt_and_fcm_sent",
        }

    @staticmethod
    async def rebuild_manifest(faculty_email: str) -> dict[str, Any]:
        """
        Compiles profile data, assigned cohorts, and pre-joined student rosters
        into a single consolidated document inside the 'faculty_manifests' collection.

        v5.0 Manifest Architecture:
          - Single document fetch replaces 10-50 subcollection reads
          - SHA-256 hash enables client-side staleness check (1 read)
          - Atomic write prevents partial updates
        """
        from app.core.redis import redis_client

        try:
            from app.services.academic.timetable_assignment_service import (
                TimetableAssignmentService,
            )

            assignments = await TimetableAssignmentService.get_all_by_faculty(faculty_email)

            cohorts = []
            rosters: dict[str, list[dict[str, Any]]] = {}
            unique_sections: set[str] = set()

            for assignment in assignments:
                section_id = assignment.get("section_id")
                subject_id = assignment.get("subject_id")
                if not section_id or not subject_id:
                    continue
                cohort_key = f"{section_id}_{subject_id}"
                unique_sections.add(section_id)
                cohorts.append(
                    {
                        "cohort_key": cohort_key,
                        "section_id": section_id,
                        "section_name": assignment.get("section_name", ""),
                        "subject_id": subject_id,
                        "subject_name": assignment.get("subject_name", ""),
                        "subject_code": assignment.get("subject_code", ""),
                        "classroom_id": assignment.get("classroom_id"),
                        "day_of_week": assignment.get("day_of_week"),
                        "slot_id": assignment.get("slot_id"),
                        "start_time": assignment.get("start_time", ""),
                        "end_time": assignment.get("end_time", ""),
                    }
                )

            for section_id in unique_sections:
                from sqlalchemy import select

                from app.core.database import get_session_factory
                from app.models.student_profile import StudentProfile
                from app.models.user import User

                factory = get_session_factory()
                student_list = []
                async with factory() as session:
                    stmt = (
                        scope_select(select(User.id, User.name, User.email, StudentProfile.roll_number), User)
                        .join(StudentProfile, User.id == StudentProfile.user_id)
                        .where(StudentProfile.section_id == section_id)
                    )
                    rows = await session.execute(stmt)
                    for row in rows.all():
                        student_list.append(
                            {
                                "student_id": row.id,
                                "name": row.name or "Unknown",
                                "roll_number": row.roll_number or "",
                                "email": row.email or "",
                                "attendance_percentage": 0.0,
                            }
                        )

                for cohort in cohorts:
                    if cohort["section_id"] == section_id:
                        rosters[cohort["cohort_key"]] = student_list

            from sqlalchemy import select

            from app.core.database import get_session_factory
            from app.models.faculty_profile import FacultyProfile as FP
            from app.models.user import User

            factory = get_session_factory()
            profile_meta = {}
            async with factory() as session:
                stmt = (
                    scope_select(select(User, FP), User)
                    .outerjoin(FP, User.id == FP.user_id)
                    .where(User.id == faculty_email)
                )
                f_result = await session.execute(stmt)
                f_row = f_result.one_or_none()
                if f_row:
                    user, fp = f_row
                    profile_meta = {
                        "name": user.name,
                        "email": user.email,
                        "department": "",
                        "department_id": fp.department_id if fp else "",
                        "designation": fp.designation if fp else "",
                        "profileImage": None,
                    }

            manifest_payload: dict[str, Any] = {
                "faculty_profile": {
                    "name": profile_meta.get("name", ""),
                    "email": faculty_email,
                    "department": profile_meta.get("department", ""),
                    "department_id": profile_meta.get("department_id", ""),
                    "designation": profile_meta.get("designation", ""),
                    "profileImage": profile_meta.get("profileImage"),
                },
                "cohorts": cohorts,
                "rosters": rosters,
            }

            serialized = json_lib.dumps(
                {
                    "faculty_profile": manifest_payload["faculty_profile"],
                    "cohorts": sorted(manifest_payload["cohorts"], key=lambda c: c["cohort_key"]),
                    "rosters": {
                        k: sorted(v, key=lambda s: s["student_id"])
                        for k, v in manifest_payload["rosters"].items()
                    },
                },
                sort_keys=True,
                default=str,
                separators=(",", ":"),
            )
            generated_hash = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
            manifest_payload["manifest_hash"] = f"sha256:{generated_hash}"
            manifest_payload["manifest_version"] = 1
            manifest_payload["updated_at"] = datetime.now(UTC).isoformat()

            old_hash = None
            from app.core.redis import redis_client as _rc
            from app.core.redis import tenant_key as _tenant_key

            if _rc:
                try:
                    old_raw = await _rc.get(_tenant_key("manifest", faculty_email))
                    if old_raw:
                        old_data = json_lib.loads(old_raw)
                        manifest_payload["manifest_version"] = (
                            old_data.get("manifest_version") or 0
                        ) + 1
                        old_hash = old_data.get("manifest_hash")
                except Exception as e:
                    logger.warning("Failed to read old manifest hash for %s: %s", faculty_email, e)

            if manifest_payload.get("manifest_version") is None:
                manifest_payload["manifest_version"] = 1

            if old_hash == manifest_payload["manifest_hash"]:
                logger.info("Manifest unchanged for %s (hash identical)", faculty_email)
                return manifest_payload

            logger.info(
                "✅ Manifest rebuilt for %s: %d cohorts, %d unique sections, %d total students, hash=%s",
                faculty_email,
                len(cohorts),
                len(unique_sections),
                sum(len(v) for v in rosters.values()),
                manifest_payload["manifest_hash"][:16],
            )

            if redis_client:
                redis_key = _tenant_key("manifest", faculty_email)
                try:
                    cache_data = {
                        "manifest_hash": manifest_payload["manifest_hash"],
                        "manifest_version": manifest_payload["manifest_version"],
                        "updated_at": datetime.now(UTC).isoformat(),
                    }
                    await redis_client.set(redis_key, json_lib.dumps(cache_data), ex=3600 * 24)
                except Exception as e:
                    logger.error("Redis cache write error for manifest %s: %s", faculty_email, e)

            return manifest_payload

        except Exception as e:
            logger.error("Failed to compile manifest for %s: %s", faculty_email, str(e))
            raise

    @staticmethod
    async def deprecate_legacy_subcollections(faculty_email: str):
        """
        Clean up old nested subcollections under timetable_views to maintain
        a clean database footprint after migrating to faculty_manifests.

        Call this once per faculty after verifying the new manifest is working.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def _get_faculty_cohorts(
        faculty_id: str, prefetched_slots: list | None = None
    ) -> list[dict[str, Any]]:
        """
        Internal helper to fetch unique cohorts (Year + Section + Subject).
        Optimized to avoid N+1 queries.
        """
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def _get_student_rosters(
        cohorts: list[dict[str, Any]],
    ) -> dict[str, list[dict[str, Any]]]:
        """
        Fetch students enrolled in each cohort (section + subject combination).
        Returns a dict keyed by "{section_id}_{subject_id}" mapping to list of students.
        """
        raise NotImplementedError("PostgreSQL migration pending")
