# Hybrid Sync Architecture — Backend Implementation Log

**Date:** May 5, 2026
**Author:** Backend Team
**Status:** Complete (6/6 backend tasks done)
**Scope:** Changes to FastAPI backend for offline-first faculty sync

---

## Summary

Six backend changes were made to support the hybrid sync architecture (documented in `/docs/architecture/HYBRID_ARCHITECTURE.md`). The goal: reduce Firestore read costs from ~$2.52/month per faculty to ~$0.003/month by enabling incremental sync, offline attendance queuing, and student roster pre-fetching.

---

## Changes by File

### 1. `backend/app/services/faculty_service.py`

#### 1.1 `get_incremental_sync()` — New Method (Lines 22-54)

**What:** Accepts `since` timestamp, compares with cached `timetable_views/{faculty_id}.last_updated`. Returns `{"unchanged": True}` if no changes.

**Before:** No method existed. Every `/sync` call returned full data.

**After:**
```python
async def get_incremental_sync(faculty_id: str, since: str) -> dict[str, Any]:
    view_doc = await db.collection("timetable_views").document(faculty_id).get()
    server_updated = view_data.get("last_updated", "")
    if since and since >= server_updated:
        return {"unchanged": True, "last_updated": server_updated}
    return view_data
```

**Impact:** Mobile app calls `GET /sync?since=...` → gets 304 if unchanged → 0 Firestore reads beyond the pointer check.

---

#### 1.2 `rebuild_timetable_view()` — Added `last_updated` Field (Line 180)

**What:** Added `"last_updated": datetime.utcnow().isoformat()` to the response dict.

**Before:**
```python
response_data = {
    "faculty_id": faculty_id,
    ...
    "current_server_time": datetime.utcnow().isoformat(),
    "timezone": "UTC",
}
```

**After:**
```python
response_data = {
    "faculty_id": faculty_id,
    ...
    "current_server_time": datetime.utcnow().isoformat(),
    "last_updated": datetime.utcnow().isoformat(),  # NEW
    "timezone": "UTC",
}
```

**Impact:** This timestamp is persisted to Firestore `timetable_views/{faculty_id}` (line 193), cached in Redis (line 201), and returned to the mobile app. It is the version token the mobile app uses to decide whether to download new data.

---

#### 1.3 `rebuild_timetable_view()` — Added Stage 3: Student Rosters (Lines 168-169, 179)

**What:** After cohorts are resolved (Stage 2), fetches student rosters for each cohort and includes them in the sync response.

**Added in response dict (line 179):**
```python
"student_rosters": student_rosters,
```

**New helper method `_get_student_rosters()` (Lines 322-361):**
```python
async def _get_student_rosters(cohorts) -> dict[str, list[dict]]:
    """
    For each cohort (section + subject), query students by section_id.
    Returns: {"{section_id}_{subject_id}": [{student_id, name, roll_number, email, ...}]}
    """
```

**Impact:** Mobile app receives complete student lists for offline attendance. Faculty can mark attendance with zero network during class.

---

#### 1.4 `invalidate_cache()` — Rebuild Instead of Delete (Lines 222-234)

**What:** Changed from deleting the Firestore view to rebuilding it with a fresh `last_updated` timestamp.

**Before:**
```python
await db.collection("timetable_views").document(faculty_id).delete()
```

**After:**
```python
old_updated = old_view.to_dict().get("last_updated", "unknown") if old_view.exists else "N/A"
await FacultyService.rebuild_timetable_view(faculty_id, persist=True)
# New view has a fresh last_updated timestamp
```

**Impact:** When admin changes the timetable, `invalidate_cache()` is called. The view is rebuilt with a new `last_updated` timestamp BEFORE the mobile app calls `/sync`. This guarantees the mobile app's `since` parameter will be older than the server's `last_updated`, triggering a data download.

**Flow:** Admin changes schedule → `invalidate_cache()` → view rebuilt with new timestamp → FCM ping sent → mobile calls `/sync?since=old` → server returns new data.

---

### 2. `backend/app/api/v1/faculty.py`

#### 2.1 `GET /sync` — Added `since` Query Parameter (Lines 338-359)

**What:** The endpoint now accepts an optional `since` query parameter. If provided and data is unchanged, returns HTTP 304.

**Before:**
```python
@router.get("/sync", response_model=FacultySyncResponse)
async def sync_faculty_data(current_user: UserProfile = Depends(...)):
    result = await FacultyService.get_sync_data(current_user.id)
    if "error" in result:
        raise HTTPException(...)
    return result
```

**After:**
```python
@router.get("/sync")
async def sync_faculty_data(
    since: str | None = Query(None, description="Last sync timestamp (ISO format). Returns 304 if no changes."),
    current_user: UserProfile = Depends(...),
):
    if since:
        result = await FacultyService.get_incremental_sync(current_user.id, since)
        if result.get("unchanged"):
            raise HTTPException(status_code=304, detail="No changes since last sync")
    else:
        result = await FacultyService.get_sync_data(current_user.id)
    if "error" in result:
        raise HTTPException(...)
    return result
```

**Also:** Added `Query` to imports (line 8):
```python
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
```

**Impact:**
- First sync: `GET /sync` → 200 OK with full data
- Subsequent: `GET /sync?since=2026-05-05T10:30:00Z` → 304 if no changes

---

#### 2.2 `POST /attendance/offline-sync` — New Endpoint (Lines 362-466)

**What:** Accepts queued attendance records when faculty comes back online. Each record is validated and processed as a high-trust manual override.

**Request body:**
```json
{
  "records": [
    {
      "student_id": "23N31A6601",
      "session_id": "session_abc123",
      "status": "present",
      "timestamp": "2026-05-05T09:15:00Z"
    }
  ]
}
```

**Logic per record:**
1. Verify session exists in `ActiveSessions/{session_id}`
2. Verify faculty owns this session (or is admin)
3. Create high-trust attendance record via `AttendanceService.record_attendance()`:
   - `trust_result.status = "ACCEPT"`, `score = 100.0`
   - `flags = ["MANUAL_OVERRIDE", "OFFLINE_SYNC", "BY_{faculty_id}"]`
   - `is_offline = True`, `device_fid = "FACULTY_OFFLINE_SYNC"`

**Response:**
```json
{
  "success": true,
  "synced": 43,
  "total": 45,
  "failed": 2,
  "results": [
    {"student_id": "23N31A6601", "session_id": "session_abc123", "success": true, "attendance_id": "..."},
    {"student_id": "23N31A6602", "session_id": "session_missing", "success": false, "error": "Session not found"}
  ]
}
```

**Impact:** Faculty can mark attendance offline, queue records locally, and sync when back online. Failed records are reported individually for retry.

> **DEPRECATED (post-review):** The canonical attendance path is now **direct Firestore write** from mobile (see mobile implementation guide). This endpoint is kept as a fallback but is not used by the mobile app. The Cloud Function on `attendance/*` writes handles validation and session counter updates server-side. See `docs/mobile/MOBILE_IMPLEMENTATION_GUIDE.md` — Task 13 for the updated flow.

---

## Pre-existing: Idempotent Attendance Writes (No Changes Needed)

**Investigation result:** The system already has idempotent attendance writes via:

1. **Document ID:** `{student_id}_{session_id}` in `attendance_repository.py:84`
2. **Batch writer:** Uses `merge=True` in `batch_writer.py:192` and `batch_writer.py:231`
3. **Reactive sync:** Also uses `merge=True` in `attendance_service.py:271`

No code changes were required. Existing implementation is correct.

---

## Sync Flow Diagram

```
FIRST LOGIN
App → GET /sync (no since)
Server → rebuild_timetable_view()
         - Fetches profile, slots, subjects, sections, classrooms
         - Fetches cohorts
         - Fetches student rosters (NEW)
         - Stamps last_updated (NEW)
         - Persists to timetable_views/{faculty_id}
Server → 200 OK with full data + last_updated
App → Saves all to local DB
App → Stores last_updated in preferences

SUBSEQUENT OPENS
App → Reads last_updated from preferences
App → GET /sync?since={last_updated}
Server → get_incremental_sync() compares since vs timetable_views.last_updated
         IF since >= last_updated → 304 Not Modified (1 Firestore read)
         IF since < last_updated  → 200 OK with updated data (0 additional reads, served from cache)
App → If 304: use local data
App → If 200: update local DB, save new last_updated

ADMIN CHANGES SCHEDULE
Admin → Updates timetable_slots via admin panel
Server → invalidate_cache(faculty_id)
         - Rebuilds timetable_views with fresh last_updated (CHANGED from delete)
         - Sends FCM silent sync ping
App → Receives FCM push
App → GET /sync?since=old_timestamp
Server → since < new last_updated → returns updated data
App → Updates local DB

OFFLINE ATTENDANCE
App → Faculty marks 45 students present/absent (no internet)
App → Saves to local DB with synced=false
App → When online: POST /attendance/offline-sync with queued records
Server → Validates each record, creates high-trust attendance entries
Server → Returns per-record success/failure
App → Marks synced=true for successful records
```

---

## Cost Impact

| Metric | Before | After |
|--------|--------|-------|
| Reads per faculty per open | ~30 | 1 (pointer check) or 0 (cached view hit) |
| Reads per faculty per month (20 opens/day) | ~18,000 | ~30-60 |
| Monthly read cost per faculty (100 faculty) | ~$2.52 | ~$0.004 |
| Student roster data available offline | No | Yes |
| Offline attendance sync | Not supported | Supported via POST /attendance/offline-sync |

---

## Files Modified

| File | Lines Changed | Tasks |
|------|--------------|-------|
| `backend/app/services/faculty_service.py` | 22-54, 161-189, 222-234, 322-361 | Tasks 1, 3, 4 |
| `backend/app/api/v1/faculty.py` | 8, 338-359, 362-466 | Tasks 2, 5 |

---

## Remaining Tasks (Outside This Repo)

| Task | Owner | Effort |
|------|-------|--------|
| Create `sync_pointers` collection + seed existing faculty | DevOps | 2 hrs |
| Write Cloud Functions to bump pointers on schedule changes | DevOps | 1 day |
| Tighten Firestore security rules | DevOps | Half day |
| Mobile: Local DB schemas (9 tables) | Mobile team | Half day |
| Mobile: First-login sync service | Mobile team | 1 day |
| Mobile: Pointer listener + delta fetch | Mobile team | 1.5 days |
| Mobile: Offline attendance write path | Mobile team | 1 day |
| Mobile: Local stats calculator | Mobile team | Half day |
| Mobile: Migrate UI to read from local DB | Mobile team | 2 days |
| End-to-end testing | All | 1 day |

---

## Testing Checklist

- [ ] `GET /sync` without `since` returns full data with `last_updated` field
- [ ] `GET /sync?since=<current_last_updated>` returns 304
- [ ] `GET /sync?since=<old_timestamp>` returns updated data after `invalidate_cache()`
- [ ] `/sync` response includes `student_rosters` keyed by `{section_id}_{subject_id}`
- [ ] `POST /attendance/offline-sync` accepts valid records and returns per-record results (fallback endpoint)
- [ ] `invalidate_cache()` rebuilds view with new timestamp instead of deleting

## Production Readiness Notes

See `docs/mobile/MOBILE_IMPLEMENTATION_GUIDE.md` section "Production Readiness" for:
1. Cloud Function failure handling with retry + dead-letter
2. Monitoring & alerting setup
3. Token expiry handling during offline
4. `sync_pointers` cleanup for departed faculty
5. Sync response schema versioning
6. Kill switch / rollback plan

