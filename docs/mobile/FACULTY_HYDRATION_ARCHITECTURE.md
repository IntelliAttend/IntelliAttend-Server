# Faculty Device Hydration — Direct Firestore Sync Architecture

## Problem

When a faculty device registers fresh (local memory empty), it must:
1. Fetch its timetable schedule directly from Firestore
2. Fetch student rosters for **only its own classes**
3. Store everything in local Room DB
4. Stay in sync via real-time Firestore listeners

Faculty A must **never** see Class B's students — enforced at the Firestore security rule level, not the UI.

---

## 1. The Pre-Computed Collection (Server Background Work)

The server (as a background process) pre-builds a **per-faculty view** in Firestore so the mobile app never needs to query cross-collection joins:

```
Firestore Collections (server writes, mobile reads)
═══════════════════════════════════════════════════

timetable_views / {faculty_email}            ← PER-FACULTY SUBTREE
  ├── (meta document)
  │     faculty_id, name, email, department_id,
  │     cohorts: [{section_id, subject_id, subject_name, ...}],
  │     last_updated: "2026-06-12T10:30:00Z"
  │
  ├── schedule / {day}                       ← Per-day timetable
  │     day: "Monday",
  │     classes: [{slot_id, subject_name, section_name,
  │                room_number, start_time, end_time, ...}]
  │
  ├── rosters / {cohort_key}                 ← Student list per cohort
  │     cohort_key: "CSE-AIML-A_2025_ML101",
  │     section_id: "CSE-AIML-A_2025",
  │     subject_id: "ML101",
  │     students: [
  │       { student_id, name, roll_number, email,
  │         attendance_percentage, section_id }
  │     ]
  │
  └── adhoc / {id}                           ← Ad-hoc session assignments
```

**No API calls from phone.** The server pre-computes this — the phone just attaches Firestore listeners and gets the data directly.

---

## 2. Security Rules — Scoping Per Faculty

```javascript
match /timetable_views/{facultyEmail}/{document=**} {
  allow read: if request.auth != null
               && request.auth.token.email == facultyEmail;
  allow write: if false;
}
```

**How it works:**
- Faculty A logs in → Firebase Auth JWT contains `email: "a@mrcet.ac.in"`
- Phone attaches listener to `timetable_views/a@mrcet.ac.in/**` → rule matches ✅
- Phone tries `timetable_views/b@mrcet.ac.in/**` → `"a@..." != "b@"` → **DENIED** ❌

The faculty phone literally **cannot** access any other faculty's subtree at the database level.

---

## 3. Device Hydration Flow (Three Phases)

### Phase 1: Fresh Registration (Local Empty)

```
Device registers → local Room DB is empty
  │
  ├── Check sync_metadata table
  │     → isFirstSyncComplete = false (or table doesn't exist)
  │
  ├── Attach onSnapshot listener to:
  │     timetable_views/{my_email}              ← meta doc
  │     timetable_views/{my_email}/schedule     ← all day docs
  │     timetable_views/{my_email}/rosters      ← all cohort rosters
  │     timetable_views/{my_email}/adhoc        ← adhoc sessions
  │
  ├── onSnapshot fires immediately with current data
  │     (Firestore sends the full document snapshot)
  │
  ├── Atomic Room transaction:
  │     ├── faculty_profile  (from meta doc)
  │     ├── timetable_slots  (from schedule subcollection)
  │     ├── student_rosters  (from rosters subcollection)
  │     ├── adhoc_sessions   (from adhoc subcollection)
  │     └── sync_metadata.lastUpdated = meta.last_updated
  │
  └── Navigate to dashboard
```

### Phase 2: Subsequent Opens (Instant Local + Background Listener)

```
App opens / comes to foreground
  │
  ├── Load UI from local Room DB (instant, 0 network)
  │     → timetable_slots table  → show schedule
  │     → student_rosters table  → show rosters
  │
  ├── Re-attach onSnapshot listeners on:
  │     timetable_views/{my_email}              ← meta doc
  │     timetable_views/{my_email}/rosters      ← student rosters
  │     timetable_views/{my_email}/schedule     ← schedule
  │     sync_pointers/{my_email}                ← change signal
  │
  ├── Listener fires → compare meta.last_updated vs local
  │     If equal         → no-op (already fresh)
  │     If server newer  → delta arrived via snapshot → merge into Room
  │
  └── UI auto-refreshes via Room Flows/observables
```

### Phase 3: Real-Time Update Propagation

When admin changes timetable (adds a class, reassigns section, adds student):

```
Admin change → triggers server → FacultyService.rebuild_timetable_view()
  │
  ├── Updates timetable_views/{faculty}/schedule/monday
  ├── Updates timetable_views/{faculty}/rosters/CSE-A_ML101
  ├── Bumps meta.last_updated
  │
  ▼
Firestore SDK fires onSnapshot on faculty phone:
  ├── schedule/monday document changed → merge new slots → UI updates
  ├── rosters/CSE-A_ML101 document changed → merge new students → UI updates
  └── meta.last_updated changes → compare with local → verify consistency
```

---

## 4. What the Mobile Team Must Implement

### 4a. Room Database (Local Cache)

From `LOCAL_DB_SCHEMAS.md`:

| Table | Populated by Listener on |
|-------|--------------------------|
| `faculty_profile` | `timetable_views/{email}` meta doc |
| `timetable_slots` | `timetable_views/{email}/schedule/*` |
| `student_rosters` | `timetable_views/{email}/rosters/*` |
| `adhoc_sessions` | `timetable_views/{email}/adhoc/*` |
| `attendance_records` | Local writes (faculty marking) |
| `sync_metadata` | Computed from meta.last_updated |

### 4b. Firestore Listeners (Direct, No API)

```kotlin
class FacultyFirestoreSync @Inject constructor(
    private val firestore: FirebaseFirestore,
    private val db: IntelliAttendDatabase
) {
    private var metaSub: ListenerRegistration? = null
    private var scheduleSub: ListenerRegistration? = null
    private var rostersSub: ListenerRegistration? = null

    fun startListening(facultyEmail: String) {
        val viewsRef = firestore.collection("timetable_views").document(facultyEmail)

        // Meta doc — detect last_updated changes
        metaSub = viewsRef.addSnapshotListener { snapshot, _ ->
            if (snapshot?.exists() == true) {
                val data = snapshot.data!!
                val lastUpdated = data["last_updated"] as? String
                // Compare with local, merge if newer
                handleMetaUpdate(data)
            }
        }

        // Schedule subcollection — all day docs
        scheduleSub = viewsRef.collection("schedule")
            .addSnapshotListener { snapshot, _ ->
                snapshot?.docChanges?.forEach { change ->
                    if (change.type == DocumentChange.Type.ADDED ||
                        change.type == DocumentChange.Type.MODIFIED) {
                        val dayData = change.document.data
                        mergeSchedule(dayData)
                    }
                }
            }

        // Rosters subcollection — all cohort student lists
        rostersSub = viewsRef.collection("rosters")
            .addSnapshotListener { snapshot, _ ->
                snapshot?.docChanges?.forEach { change ->
                    if (change.type == DocumentChange.Type.ADDED ||
                        change.type == DocumentChange.Type.MODIFIED) {
                        val rosterData = change.document.data
                        mergeRoster(rosterData)
                    }
                }
            }
    }

    private fun mergeRoster(rosterData: Map<String, Any>) {
        val cohortKey = rosterData["cohort_key"] as? String ?: return
        val sectionId = rosterData["section_id"] as? String ?: return
        val subjectId = rosterData["subject_id"] as? String ?: return
        val students = rosterData["students"] as? List<Map<String, Any>> ?: return

        val rosterEntities = students.map { s ->
            StudentRoster(
                studentId = s["student_id"] as? String ?: "",
                name = s["name"] as? String ?: "",
                rollNumber = s["roll_number"] as? String ?: "",
                email = s["email"] as? String ?: "",
                attendancePercentage = (s["attendance_percentage"] as? Number)?.toDouble() ?: 0.0,
                sectionId = sectionId,
                subjectId = subjectId,
                cohortKey = cohortKey
            )
        }

        CoroutineScope(Dispatchers.IO).launch {
            db.studentRosterDao().deleteByCohort(cohortKey)
            db.studentRosterDao().upsertAll(rosterEntities)
        }
    }

    fun stopListening() {
        metaSub?.remove()
        scheduleSub?.remove()
        rostersSub?.remove()
    }
}
```

### 4c. StudentRoster Entity Must Include attendance_percentage

```kotlin
@Entity(
    tableName = "student_rosters",
    primaryKeys = ["studentId", "sectionId", "subjectId"]
)
data class StudentRoster(
    val studentId: String,
    val name: String,
    val rollNumber: String,
    val email: String,
    val attendancePercentage: Double = 0.0,   // ← ADD THIS
    val sectionId: String,
    val subjectId: String,
    val cohortKey: String
)
```

### 4d. Queries to Expose to UI

```kotlin
// Faculty's schedule for a given day
timetableSlotDao.getSlotsForDay("Monday")

// Student list for a specific class (e.g., "CSE-AIML-A_2025" + "ML101")
studentRosterDao.getStudentsByCohort("CSE-AIML-A_2025_ML101")

// Roster filtered by section (all students in a division)
studentRosterDao.getStudentsBySection("CSE-AIML-A_2025")

// Attendance stats for a session (computed locally)
attendanceRecordDao.getPresentCount(sessionId)
attendanceRecordDao.getTotalCount(sessionId)
```

---

## 5. Prerequisite: Backend Fixes (Server Team)

Before the mobile team can rely on these listeners, the server team must deploy:

### 5a. Include attendance_percentage in roster data

`backend/app/services/academic/faculty_service.py` — `_get_student_rosters()`:

```python
students.append({
    "student_id": doc.id,
    "name": student.get("name", "Unknown"),
    "roll_number": student.get("roll_number", ""),
    "email": student.get("email", ""),
    "attendance_percentage": student.get("attendance_percentage", 0.0),  # ADD
    "section_id": section_id,
    "subject_id": cohort["subject_id"],
})
```

### 5b. Fix FacultySyncResponse Pydantic schema

`backend/app/schemas/faculty_schema.py` — `FacultySyncResponse` is missing `student_rosters` and `last_updated`.

### 5c. Deploy tightened Firestore security rules

Current rule in `backend/firestore.rules` allows any authenticated user to read everything (`allow read, write: if request.auth != null`). Must be tightened to faculty-scoped rules (see Section 2).

---

## 6. Summary

```
┌──────────────────────────────────────────────────────────────────┐
│                      Firebase Firestore                          │
│                                                                  │
│  timetable_views / {faculty_email}   ← Pre-built by server       │
│  ├── meta     { last_updated, cohorts }                          │
│  ├── schedule ── onSnapshot → faculty timetable                  │
│  ├── rosters  ── onSnapshot → student list (scoped per faculty)  │
│  └── adhoc    ── onSnapshot → ad-hoc classes                     │
│                                                                  │
│  Security: request.auth.token.email == facultyEmail               │
│  Faculty A can ONLY see timetable_views/A@...                    │
└──────────────────────────────────────────────────┬───────────────┘
                                                   │
                    Direct Firestore onSnapshot    │
                    (NO HTTP API calls)            │
                                                   ▼
┌──────────────────────────────────────────────────────────────────┐
│                    Faculty Android Phone                         │
│                                                                  │
│  ┌──────────────────────────────────────────────────────────────┐│
│  │                 Room Database (Local)                        ││
│  │  ┌────────────┐  ┌──────────────────────────────────┐       ││
│  │  │sync_meta   │  │ student_rosters                  │       ││
│  │  │lastUpdated │  │ Alice | CSE-A | ML101 | 85%     │       ││
│  │  └────────────┘  │ Bob   | CSE-A | ML101 | 72%     │       ││
│  │  ┌────────────┐  └──────────────────────────────────┘       ││
│  │  │timetable   │  ┌──────────────────────────────────┐       ││
│  │  │slots       │  │ attendance_records               │       ││
│  │  │Mon 09 ML   │  │ Alice | session_123 | present   │       ││
│  │  │Tue 10 DS   │  │ Bob   | session_123 | absent    │       ││
│  │  └────────────┘  └──────────────────────────────────┘       ││
│  └──────────────────────────────────────────────────────────────┘│
│                           ▲                                      │
│         UI observes Room Flows (Compose collectAsState)          │
└──────────────────────────────────────────────────────────────────┘
```
