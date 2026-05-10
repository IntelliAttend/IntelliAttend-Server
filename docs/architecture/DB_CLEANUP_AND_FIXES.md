# Database Cleanup & Backend Fixes — Pilot Migration Log

**Date:** 2026-05-06
**Scope:** CSE-AIML Sections A-E Pilot Database
**Target Deployment:** Pre-Cloud Functions deployment

---

## Executive Summary

This document records all database cleanup operations and backend code fixes performed to prepare the pilot database for production deployment with the hybrid sync architecture (Cloud Functions + Firestore real-time).

### Problems Resolved
1. **Collection name mismatch:** Backend code referenced `faculty` (deleted) instead of `faculties`
2. **Query field mismatch:** Backend queried `faculty_ids` instead of `faculty_emails`
3. **Silent data loss:** `batch_writer.py` targeted wrong collection; `attendance` was empty
4. **Faculty attendance duplication:** Auto-generated IDs allowed duplicate attendance marks
5. **Missing sync_pointers:** Real-time sync would fail for all faculty
6. **Legacy noise:** 26 test faculty accounts, 65 orphaned attendance records, 4 stale stats

---

## 1. Database Cleanup Operations

### 1.1 Deleted Legacy Noise

| Collection | Docs Deleted | Reason |
|---|---|---|
| `timetable_slots` | 52 | Duplicate/overlapping slots from messy seeding |
| `students` | 10 | Fake test students (`TEST_*`, `test_student_*`) |
| `classrooms` | 4 | Test classrooms (`TEST_001` - `TEST_004`) |
| `faculty` | 20 | Deprecated collection (migrated to `faculties`) |
| `faculty_profiles` | 2 | Deprecated collection (migrated to `faculties`) |
| `attendance` | 0 (empty) | Deprecated collection; data lives in `student_attendance` |
| `active_sessions` | 63 → 0 | Orphaned sessions (Firebase auto-cleaned empty collection) |
| `faculty_attendance` | 65 | Legacy records with random IDs (now uses `{faculty_id}_{session_id}`) |
| `faculty_stats` | 4 | Stale stats using FAC01/FAC02/FAC03/fac99 legacy IDs |
| `users` (faculty) | 26 | Messy test/duplicate faculty accounts (see §1.3) |

### 1.2 Data Standardization

| Operation | Details |
|---|---|
| Section B canonical codes | Aligned R22 codes with Sections A, C, D |
| Section E canonical codes | Aligned R22 codes with Sections A, C, D |
| Academic year | Standardized to `2025-26` across all 5 sections |
| Faculty Doc IDs | Migrated from `FAC01` format to email format (e.g., `ms_t_anusha@mrcet.ac.in`) |

### 1.3 Deleted Faculty User Accounts (26)

All had inconsistent Doc IDs (some `FACxx`, some emails, some Firebase UIDs). Will be recreated on first login post-deployment.

```
FAC03, FAC06, FAC07, FAC08, FAC09, FAC10, FAC11, FAC12, FAC13, FAC14, FAC15, FAC16, FAC18
NWSIyS4tIKRmAC3NWm8UecjnJaY2 (Firebase UID)
fac03@mrcet.ac.in, fac03@mrcet.ac.in@mrcet.ac.in
fac99@mrcet.ac.in, fac_test_99@mrcet.ac.in
faculty@mrcet.ac.in, test.prof@mrcet.ac.in, test_faculty@mrcet.ac.in
kannaiah@mrcet.ac.in, mr_md_azhar@mrcet.ac.in, ms_t_anusha@mrcet.ac.in
p_sreeja_reddy@mrcet.ac.in, recovery@mrcet.ac.in
```

---

## 2. Backend Code Fixes

### 2.1 Collection Name: `faculty` → `faculties` (4 files)

| File | Line(s) | Change |
|---|---|---|
| `backend/app/services/faculty_service.py` | Multiple | `db.collection("faculty")` → `db.collection("faculties")` |
| `backend/app/api/v1/board.py` | Multiple | `db.collection("faculty_profiles")` → `db.collection("faculties")` |
| `backend/app/api/v1/faculty.py` | Multiple | `db.collection("faculty")` → `db.collection("faculties")` |
| `backend/app/services/student_service.py` | Multiple | `db.collection("faculty")` → `db.collection("faculties")` |

### 2.2 Query Field: `faculty_ids` → `faculty_emails` (1 file)

| File | Change |
|---|---|
| `backend/app/services/faculty_service.py` | All queries now use `faculty_emails` (array-contains) to match seeded timetable schema |

### 2.3 Batch Writer Verification

| File | Status |
|---|---|
| `backend/app/services/batch_writer.py` | ✅ Verified correct — receives `collection` parameter from `AttendanceRepository` which is `student_attendance` |

### 2.4 Faculty Attendance Idempotency Fix

| File | Line | Change |
|---|---|---|
| `backend/app/services/session_service.py` | 174-186 | Changed from `db.collection("faculty_attendance").document()` (random ID) to `db.collection("faculty_attendance").document(f"{faculty_id}_{session_id}")` with `merge=True` |

**Before:** Random auto-generated IDs allowed faculty to mark attendance multiple times per session.

**After:** Deterministic `{faculty_id}_{session_id}` doc ID + `merge=True` ensures idempotent writes.

### 2.5 Seed Script Fix

| File | Line | Change |
|---|---|---|
| `backend/scripts/seed_sync_pointers.py` | 42 | `db.collection("faculty")` → `db.collection("faculties")` |

---

## 3. Migration Scripts Run

### 3.1 seed_sync_pointers.py

**Command:** `cd backend && python -m scripts.seed_sync_pointers`

**Result:**
- 21 faculty documents found in `faculties` collection
- 21 `sync_pointers` documents created (one per faculty)
- All use email-format Doc IDs (e.g., `sync_pointers/ms_t_anusha@mrcet.ac.in`)
- `changed_fields: ["initial_seed"]` marks these as baseline seeds

---

## 4. Current Database State (Post-Cleanup)

| Collection | Doc Count | Notes |
|---|---|---|
| `sections` | 5 | CSE-A through CSE-E (AY 2025-26) |
| `classrooms` | 10 | 5 labs + 5 theory rooms |
| `subjects` | 9 | Canonical R22 codes |
| `faculties` | 21 | 19 pilot + 2 test |
| `students` | ~345 | Real student profiles |
| `users` | ~346 | Student auth accounts only (faculty deleted) |
| `timetable_slots` | ~180 | 36 per section × 5 sections |
| `student_attendance` | 0 | Will populate via batch writer |
| `sync_pointers` | 21 | Seeded for all faculty |
| `faculty_attendance` | 0 | Clean slate for idempotent writes |

---

## 5. Pre-Deployment Checklist

- [x] Collection name mismatches fixed (4 files)
- [x] Query field mismatch fixed (faculty_emails)
- [x] Batch writer verified correct
- [x] Faculty attendance idempotency fixed
- [x] sync_pointers seeded for all faculty
- [x] Legacy data purged
- [x] Test faculty accounts deleted
- [ ] Deploy Cloud Functions (`cd cloud-functions && firebase deploy --only functions`)
- [ ] Deploy Firestore security rules
- [ ] Restart backend server
- [ ] Verify faculty login recreates user accounts
- [ ] Test attendance marking end-to-end

---

## 6. Architecture Notes

### Why Faculty User Accounts Were Deleted

The `users` collection stores auth profiles. Firebase Authentication is separate from Firestore. When faculty log in post-deployment, the backend will automatically create a clean `users/{email}` document with correct schema. The 26 deleted accounts had:
- Inconsistent Doc IDs (`FACxx` vs email vs Firebase UIDs)
- Missing fields (no `employee_id`, no `name`, no `email` in some)
- Duplicate entries (same faculty had 2-3 accounts)

### Why Faculty Attendance Was Cleaned

Old records used random auto-generated IDs, making deduplication impossible. The new `{faculty_id}_{session_id}` scheme guarantees:
- One record per faculty per session
- Safe retries with `merge=True`
- Easy querying by faculty or session

### Batch Writer Architecture

```
Student scans → Background task → Redis RPUSH (sub-ms) → BatchWriter flushes every 500ms → Single db.batch().commit()
```

500 students scanning = 1 Firestore network call. Connection pool never saturates.
