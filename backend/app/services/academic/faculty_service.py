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
from datetime import datetime, timezone
from typing import Any

from google.cloud import firestore
from google.cloud.firestore import FieldFilter

from app.core.config import settings
from app.core.firebase import db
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
        try:
            view_doc = (
                await db.collection(FacultyService.COLLECTION_VIEWS).document(faculty_id).get()
            )
            if not view_doc.exists:
                logger.info("No cached view for %s, triggering full rebuild", faculty_id)
                return await FacultyService.rebuild_timetable_view(faculty_id, persist=True)

            view_data = view_doc.to_dict()
            server_updated = view_data.get("last_updated", "")

            if since and since >= server_updated:
                logger.info(
                    "304 Not Modified: faculty %s since=%s >= server %s",
                    faculty_id, since, server_updated
                )
                return {"unchanged": True, "last_updated": server_updated}

            logger.info(
                "Delta fetch: faculty %s since=%s < server %s, returning updated data",
                faculty_id, since, server_updated
            )
            full = await FacultyService._assemble_full_view(faculty_id, view_data)
            return full
        except Exception as e:
            logger.error("Incremental sync error for %s: %s", faculty_id, e)
            return await FacultyService.rebuild_timetable_view(faculty_id, persist=True)

    @staticmethod
    async def get_sync_data(faculty_id: str) -> dict[str, Any]:
        """
        Fetches all data needed for faculty mobile app synchronization.

        Tier 1: Redis cache (ultra-fast < 10ms)
        Tier 2: Firestore meta doc + subcollections assembled in parallel (~200ms)
        Tier 3: Full rebuild on the fly (~1.1s)
        """
        import json

        from app.core.redis import redis_client

        cache_key = f"timetable:{faculty_id}"

        # 1. Tier 1: Redis Cache
        if redis_client:
            try:
                cached_data = await redis_client.get(cache_key)
                if cached_data:
                    logger.info("⚡ Tier 1 Hit: Returning timetable for %s from Redis", faculty_id)
                    data = json.loads(cached_data)
                    data["current_server_time"] = datetime.now(timezone.utc).isoformat()
                    return data
            except Exception as e:
                logger.error("Redis cache read error: %s", e)

        # 2. Tier 2: Meta doc + subcollections assembled in parallel
        try:
            meta_doc = (
                await db.collection(FacultyService.COLLECTION_VIEWS).document(faculty_id).get()
            )
            if meta_doc.exists:
                logger.info("🚀 Tier 2 Hit: Assembling view for %s from subcollections", faculty_id)
                meta_data = meta_doc.to_dict()
                full = await FacultyService._assemble_full_view(faculty_id, meta_data)

                # Re-hydrate Redis in background
                if redis_client:
                    asyncio.create_task(
                        redis_client.set(
                            cache_key,
                            json.dumps(full),
                            ex=settings.REDIS_CACHE_TTL_HOURS * 3600,
                        )
                    )
                return full
        except Exception as e:
            logger.error("Firestore subcollection assembly error: %s", e)

        # 3. Tier 3: Full rebuild
        logger.warning("⚠️ Tier 3 Fallback: Rebuilding view for %s on the fly", faculty_id)
        response_data = await FacultyService.rebuild_timetable_view(faculty_id, persist=True)
        return response_data

    @staticmethod
    async def _assemble_full_view(faculty_id: str, meta_data: dict) -> dict[str, Any]:
        """Assemble the full sync payload from meta doc + subcollections."""
        async def get_schedule():
            days = []
            sched_ref = db.collection(FacultyService.COLLECTION_VIEWS).document(faculty_id).collection("schedule")
            async for doc in sched_ref.stream():
                days.append(doc.to_dict())
            days.sort(key=lambda d: ["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"].index(d.get("day", "")) if d.get("day") in ["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"] else 99)
            return days

        async def get_rosters():
            rosters = {}
            rost_ref = db.collection(FacultyService.COLLECTION_VIEWS).document(faculty_id).collection("rosters")
            async for doc in rost_ref.stream():
                data = doc.to_dict()
                key = data.get("cohort_key") or doc.id
                rosters[key] = data.get("students", [])
            return rosters

        async def get_adhoc():
            sessions = []
            adhoc_ref = db.collection(FacultyService.COLLECTION_VIEWS).document(faculty_id).collection("adhoc")
            async for doc in adhoc_ref.stream():
                sessions.append(doc.to_dict())
            return sessions

        schedule_task = get_schedule()
        rosters_task = get_rosters()
        adhoc_task = get_adhoc()

        schedule, rosters, adhoc = await asyncio.gather(
            schedule_task, rosters_task, adhoc_task
        )

        return {
            "faculty_id": faculty_id,
            "name": meta_data.get("name", "Unknown"),
            "email": meta_data.get("email", ""),
            "department_id": meta_data.get("department_id", ""),
            "designation": meta_data.get("designation"),
            "cohorts": meta_data.get("cohorts", []),
            "student_rosters": rosters,
            "weekly_schedule": schedule,
            "adhoc_sessions": adhoc,
            "current_server_time": datetime.now(timezone.utc).isoformat(),
            "last_updated": meta_data.get("last_updated", ""),
            "timezone": "UTC",
        }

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

        from app.core.redis import redis_client
        from app.services.academic.timetable_assignment_service import TimetableAssignmentService

        # Stage 1: Broad Parallel Fetch — try new schema first
        try:
            new_assignments = await TimetableAssignmentService.get_all_by_faculty(faculty_id)
        except Exception:
            new_assignments = []

        tasks = {
            "profile": db.collection("faculties").document(faculty_id).get(),
            "adhoc_sessions": ScheduleService.get_adhoc_sessions(faculty_id),
        }

        if not new_assignments and settings.LEGACY_FALLBACK_ENABLED:
            tasks["slots"] = db.collection("timetable_slots").where(
                filter=FieldFilter("faculty_emails", "array_contains", faculty_id)
            ).get()

        results = await asyncio.gather(*tasks.values(), return_exceptions=True)
        mapped = dict(zip(tasks.keys(), results))

        if not new_assignments and settings.LEGACY_FALLBACK_ENABLED:
            for key in ["profile", "slots"]:
                if isinstance(mapped[key], Exception):
                    logger.error(f"Error fetching stage 1/{key} for {faculty_id}: {mapped[key]}")
                    return {"error": "FETCH_ERROR"}

        profile_doc = mapped["profile"]
        if not profile_doc.exists:
            return {"error": "FACULTY_NOT_FOUND"}

        faculty_data = profile_doc.to_dict()
        prefetched_slots = new_assignments if new_assignments else mapped.get("slots", [])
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

        cohorts = (
            mapped_enrich.get("cohorts", [])
            if not isinstance(mapped_enrich.get("cohorts"), Exception)
            else []
        )

        # Stage 3: Student Rosters (depends on cohorts from Stage 2)
        student_rosters = await FacultyService._get_student_rosters(cohorts)

        now_iso = datetime.now(timezone.utc).isoformat()

        # ── Meta doc: profile + cohorts + timestamps (small, ~5KB) ──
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
            view_ref = db.collection(FacultyService.COLLECTION_VIEWS).document(faculty_id)

            # Write meta doc
            await view_ref.set(meta_data)

            # Write schedule subcollection (one doc per day)
            sched_col = view_ref.collection("schedule")
            existing_sched = [d async for d in sched_col.list_documents()]
            batch_size = 400
            if existing_sched:
                for i in range(0, len(existing_sched), batch_size):
                    await asyncio.gather(*[d.delete() for d in existing_sched[i:i+batch_size]])
            for day_entry in weekly_schedule:
                day_key = day_entry.get("day", "").lower()
                if day_key:
                    await sched_col.document(day_key).set(day_entry)

            # Write roster subcollection (one doc per cohort)
            rost_col = view_ref.collection("rosters")
            existing_rost = [d async for d in rost_col.list_documents()]
            if existing_rost:
                for i in range(0, len(existing_rost), batch_size):
                    await asyncio.gather(*[d.delete() for d in existing_rost[i:i+batch_size]])
            for cohort_key, students in student_rosters.items():
                cohort_info = {}
                for c in cohorts:
                    ck = f"{c['section_id']}_{c['subject_id']}"
                    if ck == cohort_key:
                        cohort_info = c
                        break
                await rost_col.document(cohort_key).set({
                    "cohort_key": cohort_key,
                    "section_id": cohort_info.get("section_id", ""),
                    "subject_id": cohort_info.get("subject_id", ""),
                    "students": students,
                })

            # Write adhoc subcollection (one doc per session)
            adhoc_col = view_ref.collection("adhoc")
            existing_adhoc = [d async for d in adhoc_col.list_documents()]
            if existing_adhoc:
                for i in range(0, len(existing_adhoc), batch_size):
                    await asyncio.gather(*[d.delete() for d in existing_adhoc[i:i+batch_size]])
            for session in adhoc_sessions:
                session_id = session.get("slot_id") or session.get("id", str(hash(str(session))))
                await adhoc_col.document(session_id).set(session)

            logger.info(
                "📀 Subcollection View Persisted: Timetable for %s (meta + %d schedule + %d rosters + %d adhoc)",
                faculty_id, len(weekly_schedule), len(student_rosters), len(adhoc_sessions)
            )

            # Update Redis Cache (full payload for Tier 1)
            if redis_client:
                try:
                    await redis_client.set(
                        f"timetable:{faculty_id}",
                        json.dumps(full_payload),
                        ex=settings.REDIS_CACHE_TTL_HOURS * 3600,
                    )
                except Exception as e:
                    logger.error("Redis cache write during rebuild error: %s", e)

        return full_payload

    @staticmethod
    async def invalidate_cache(faculty_id: str):
        """
        Forcefully invalidate cache and rebuild both manifest (v5.0) and
        legacy view. This bumps faculty_manifests manifest_hash so mobile
        apps detect the change on their next sync check.
        """
        from app.core.redis import redis_client
        from app.services.notification_service import NotificationService

        cache_key = f"timetable:{faculty_id}"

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

        return {"success": True, "faculty_id": faculty_id, "action": "manifest_rebuilt_and_fcm_sent"}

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
            from app.services.academic.timetable_assignment_service import TimetableAssignmentService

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
                cohorts.append({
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
                })

            for section_id in unique_sections:
                students_query = db.collection("students").where(
                    filter=FieldFilter("section_id", "==", section_id)
                )
                student_docs = [doc async for doc in students_query.stream()]

                student_list = []
                for s_doc in student_docs:
                    s_data = s_doc.to_dict() or {}
                    student_list.append({
                        "student_id": s_doc.id,
                        "name": s_data.get("name", "Unknown"),
                        "roll_number": s_data.get("roll_number", ""),
                        "email": s_data.get("email", ""),
                        "attendance_percentage": s_data.get("attendance_percentage", 0.0),
                    })

                for cohort in cohorts:
                    if cohort["section_id"] == section_id:
                        rosters[cohort["cohort_key"]] = student_list

            faculty_doc = await db.collection("faculties").document(faculty_email).get()
            profile_meta = faculty_doc.to_dict() if faculty_doc.exists else {}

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
                    "rosters": {k: sorted(v, key=lambda s: s["student_id"]) for k, v in manifest_payload["rosters"].items()},
                },
                sort_keys=True,
                default=str,
                separators=(",", ":"),
            )
            generated_hash = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
            manifest_payload["manifest_hash"] = f"sha256:{generated_hash}"
            manifest_payload["manifest_version"] = 1
            manifest_payload["updated_at"] = firestore.SERVER_TIMESTAMP

            old_doc = await db.collection(FacultyService.COLLECTION_MANIFESTS).document(faculty_email).get()
            if old_doc.exists:
                old_data = old_doc.to_dict()
                manifest_payload["manifest_version"] = (old_data.get("manifest_version") or 0) + 1
                old_hash = old_data.get("manifest_hash")
                if old_hash == manifest_payload["manifest_hash"]:
                    logger.info("⏭️ Manifest unchanged for %s (hash identical)", faculty_email)
                    return manifest_payload

            await db.collection(FacultyService.COLLECTION_MANIFESTS).document(faculty_email).set(manifest_payload)

            logger.info(
                "✅ Manifest rebuilt for %s: %d cohorts, %d unique sections, %d total students, hash=%s",
                faculty_email,
                len(cohorts),
                len(unique_sections),
                sum(len(v) for v in rosters.values()),
                manifest_payload["manifest_hash"][:16],
            )

            if redis_client:
                redis_key = f"manifest:{faculty_email}"
                try:
                    cache_data = {
                        "manifest_hash": manifest_payload["manifest_hash"],
                        "manifest_version": manifest_payload["manifest_version"],
                        "updated_at": datetime.now(timezone.utc).isoformat(),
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
        legacy_ref = db.collection(FacultyService.COLLECTION_VIEWS).document(faculty_email)

        sched_docs = [d async for d in legacy_ref.collection("schedule").list_documents()]
        for doc in sched_docs:
            await doc.delete()

        rost_docs = [d async for d in legacy_ref.collection("rosters").list_documents()]
        for doc in rost_docs:
            await doc.delete()

        adhoc_docs = [d async for d in legacy_ref.collection("adhoc").list_documents()]
        for doc in adhoc_docs:
            await doc.delete()

        await legacy_ref.delete()

        logger.info("🧹 Legacy subcollections cleaned for %s under timetable_views", faculty_email)

    @staticmethod
    async def _get_faculty_cohorts(
        faculty_id: str, prefetched_slots: list = None
    ) -> list[dict[str, Any]]:
        """
        Internal helper to fetch unique cohorts (Year + Section + Subject).
        Optimized to avoid N+1 queries.
        """
        if prefetched_slots is None:
            from app.core.config import settings
            if not settings.LEGACY_FALLBACK_ENABLED:
                return []
            slots_query = db.collection("timetable_slots").where(
                filter=FieldFilter("faculty_emails", "array_contains", faculty_id)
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

        # Phase 2: Batch fetch related data via cache
        from app.core.doc_cache import get_cached_doc

        subjects_task = [get_cached_doc("subjects", sid) for sid in subject_ids]
        sections_task = [get_cached_doc("sections", sid) for sid in section_ids]

        all_lookups = await asyncio.gather(*subjects_task, *sections_task)
        lookup_map = {}
        for sub_id, doc in zip(list(subject_ids) + list(section_ids), all_lookups):
            if doc is not None:
                lookup_map[sub_id] = doc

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

    @staticmethod
    async def _get_student_rosters(cohorts: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        """
        Fetch students enrolled in each cohort (section + subject combination).
        Returns a dict keyed by "{section_id}_{subject_id}" mapping to list of students.
        """
        if not cohorts:
            return {}

        rosters: dict[str, list[dict[str, Any]]] = {}
        unique_section_ids = list({c["section_id"] for c in cohorts})

        # Batch fetch: one query per unique section_id instead of per cohort (P0)
        section_students: dict[str, list[dict[str, Any]]] = {}
        for section_id in unique_section_ids:
            students_query = db.collection("students").where(
                filter=FieldFilter("section_id", "==", section_id)
            )
            students_stream = students_query.stream()
            section_students[section_id] = [doc async for doc in students_stream]

        for cohort in cohorts:
            cohort_key = f"{cohort['section_id']}_{cohort['subject_id']}"
            section_id = cohort["section_id"]

            students = []
            for doc in section_students.get(section_id, []):
                student = doc.to_dict()
                students.append({
                    "student_id": doc.id,
                    "name": student.get("name", "Unknown"),
                    "roll_number": student.get("roll_number", ""),
                    "email": student.get("email", ""),
                    "section_id": section_id,
                    "subject_id": cohort["subject_id"],
                })

            rosters[cohort_key] = students

        logger.info(
            "Student rosters fetched: %d cohorts, %d total students",
            len(rosters),
            sum(len(s) for s in rosters.values())
        )
        return rosters
