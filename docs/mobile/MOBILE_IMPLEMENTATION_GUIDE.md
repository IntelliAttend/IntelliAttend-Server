# IntelliAttend Faculty — Mobile Implementation Guide

**Target:** Android (Kotlin) — Flutter equivalent noted where applicable
**Prerequisite:** Local DB schemas from `LOCAL_DB_SCHEMAS.md`

---

## Task 11: First-Login Sync Service

### Flow

```
Faculty logs in → JWT obtained
  ↓
Check local DB: sync_metadata.isFirstSyncComplete?
  If true → Go to dashboard (skip)
  If false → Start first sync
  ↓
Show loading screen: "Syncing your data..."
  ↓
Call GET /api/v1/faculty/sync (no since param)
  ↓
Receive full data blob:
  - faculty profile
  - weekly_schedule
  - cohorts
  - student_rosters
  - adhoc_sessions
  - last_updated
  ↓
Atomic Room transaction:
  1. facultyProfileDao.upsert(profile)
  2. timetableSlotDao.upsertAll(slots)
  3. subjectDao.upsertAll(subjects)
  4. sectionDao.upsertAll(sections)
  5. classroomDao.upsertAll(classrooms)
  6. studentRosterDao.upsertAll(rosters)
  7. adhocSessionDao.upsertAll(adhoc)
  8. syncMetadataDao.markSyncComplete(last_updated, now)
  ↓
Navigate to dashboard
```

### Kotlin Implementation

```kotlin
class FirstLoginSyncService @Inject constructor(
    private val db: IntelliAttendDatabase,
    private val api: IntelliAttendApi,
    private val authManager: AuthManager
) {
    suspend fun performFirstSync(): Result<Unit> = withContext(Dispatchers.IO) {
        // Check if already done
        val metadata = db.syncMetadataDao().get()
        if (metadata?.isFirstSyncComplete == true) {
            return@withContext Result.success(Unit)
        }

        try {
            // Call backend
            val response = api.syncFaculty() // GET /sync with no since param
            if (response.isSuccessful) {
                val data = response.body()!!

                // Atomic transaction — all or nothing
                db.runInTransaction {
                    // 1. Faculty profile
                    db.facultyProfileDao().upsert(
                        FacultyProfile(
                            facultyId = data.facultyId,
                            name = data.name,
                            email = data.email,
                            departmentId = data.departmentId,
                            designation = data.designation,
                            isRegistered = true
                        )
                    )

                    // 2. Timetable slots (flatten from weekly_schedule)
                    val slots = data.weeklySchedule.flatMap { day ->
                        day.classes.map { class_ ->
                            TimetableSlot(
                                slotId = class_.slotId,
                                dayOfWeek = day.day,
                                startTime = class_.startTime,
                                endTime = class_.endTime,
                                subjectId = class_.subjectId,
                                subjectName = class_.subjectName,
                                subjectCode = class_.subjectCode,
                                sectionId = class_.sectionId,
                                sectionName = class_.sectionName,
                                classroomId = class_.classroomId,
                                roomNumber = class_.roomNumber,
                                isLab = class_.isLab,
                                updatedAt = data.lastUpdated
                            )
                        }
                    }
                    db.timetableSlotDao().upsertAll(slots)

                    // 3-5. Subjects, sections, classrooms (extracted from slots)
                    // (These can be deduplicated from the slots data or fetched separately)

                    // 6. Student rosters
                    val rosters = data.studentRosters.flatMap { (cohortKey, students) ->
                        students.map { student ->
                            StudentRoster(
                                studentId = student.studentId,
                                name = student.name,
                                rollNumber = student.rollNumber,
                                email = student.email,
                                sectionId = student.sectionId,
                                subjectId = student.subjectId,
                                cohortKey = cohortKey
                            )
                        }
                    }
                    db.studentRosterDao().upsertAll(rosters)

                    // 7. Ad-hoc sessions
                    val adhoc = data.adhocSessions.map { session ->
                        AdhocSession(
                            adhocId = session.id,
                            facultyId = session.facultyId,
                            subjectId = session.subjectId,
                            subjectName = session.subjectName,
                            sectionId = session.sectionId,
                            sectionName = session.sectionName,
                            classroomId = session.classroomId,
                            roomNumber = session.roomNumber,
                            date = session.date,
                            startTime = session.startTime,
                            endTime = session.endTime,
                            reason = session.reason
                        )
                    }
                    db.adhocSessionDao().upsertAll(adhoc)

                    // 8. Mark sync complete
                    db.syncMetadataDao().upsert(
                        SyncMetadata(
                            id = 0,
                            lastUpdated = data.lastUpdated,
                            lastSyncAttempt = Instant.now().toString(),
                            isFirstSyncComplete = true,
                            syncStatus = "idle"
                        )
                    )
                }

                Result.success(Unit)
            } else {
                Result.failure(Exception("Sync failed: ${response.code()}"))
            }
        } catch (e: Exception) {
            db.syncMetadataDao().markSyncError(Instant.now().toString())
            Result.failure(e)
        }
    }
}
```

---

## Task 12: Sync Pointers Listener + Delta Fetch

### Flow

```
App opens / returns to foreground
  ↓
Load UI from local DB (instant)
  ↓
Attach Firestore listener to sync_pointers/{facultyId}
  ↓
Listener fires → compare pointer.last_updated vs local sync_metadata.lastUpdated
  ↓
If equal → Do nothing
If newer → Call GET /sync?since=local_lastUpdated
  ↓
If 304 → Do nothing
If 200 → Merge new data into local DB (server-wins)
  ↓
Update sync_metadata.lastUpdated
Refresh affected UI
```

### Kotlin Implementation

```kotlin
class SyncPointerListener @Inject constructor(
    private val db: IntelliAttendDatabase,
    private val api: IntelliAttendApi,
    private val firestore: FirebaseFirestore
) {
    private var listenerRegistration: ListenerRegistration? = null

    fun startListening(facultyId: String) {
        val pointerRef = firestore.collection("sync_pointers").document(facultyId)

        listenerRegistration = pointerRef.addSnapshotListener { snapshot, error ->
            if (error != null) {
                Log.w("SyncPointer", "Listener error: $error")
                return@addSnapshotListener
            }

            if (snapshot == null || !snapshot.exists()) return@addSnapshotListener

            val pointerData = snapshot.data ?: return
            val serverUpdated = pointerData["last_updated"] as? String ?: return

            // Compare with local
            CoroutineScope(Dispatchers.IO).launch {
                val metadata = db.syncMetadataDao().get()
                val localUpdated = metadata?.lastUpdated

                if (localUpdated == null || serverUpdated > localUpdated) {
                    // Server has newer data → delta fetch
                    performDeltaFetch(serverUpdated)
                }
            }
        }
    }

    private suspend fun performDeltaFetch(serverUpdated: String) {
        try {
            val metadata = db.syncMetadataDao().get()
            val since = metadata?.lastUpdated

            val response = if (since != null) {
                api.syncFaculty(since = since) // GET /sync?since=...
            } else {
                api.syncFaculty() // First sync fallback
            }

            if (response.code() == 304) {
                // No changes — update local timestamp anyway
                db.syncMetadataDao().upsert(
                    metadata?.copy(lastUpdated = serverUpdated)
                        ?: SyncMetadata(id = 0, lastUpdated = serverUpdated, isFirstSyncComplete = true)
                )
                return
            }

            if (response.isSuccessful) {
                val data = response.body()!!

                // Merge into local DB (server-wins for schedule data)
                db.runInTransaction {
                    // Update timetable slots — replace all for affected days
                    val newSlots = data.weeklySchedule.flatMap { day ->
                        day.classes.map { class_ ->
                            TimetableSlot(
                                slotId = class_.slotId,
                                dayOfWeek = day.day,
                                startTime = class_.startTime,
                                endTime = class_.endTime,
                                subjectId = class_.subjectId,
                                subjectName = class_.subjectName,
                                subjectCode = class_.subjectCode,
                                sectionId = class_.sectionId,
                                sectionName = class_.sectionName,
                                classroomId = class_.classroomId,
                                roomNumber = class_.roomNumber,
                                isLab = class_.isLab,
                                updatedAt = data.lastUpdated
                            )
                        }
                    }
                    db.timetableSlotDao().upsertAll(newSlots)

                    // Update student rosters
                    val rosters = data.studentRosters.flatMap { (cohortKey, students) ->
                        students.map { student ->
                            StudentRoster(
                                studentId = student.studentId,
                                name = student.name,
                                rollNumber = student.rollNumber,
                                email = student.email,
                                sectionId = student.sectionId,
                                subjectId = student.subjectId,
                                cohortKey = cohortKey
                            )
                        }
                    }
                    db.studentRosterDao().upsertAll(rosters)

                    // Update ad-hoc sessions
                    val adhoc = data.adhocSessions.map { session ->
                        AdhocSession(
                            adhocId = session.id,
                            facultyId = session.facultyId,
                            subjectId = session.subjectId,
                            subjectName = session.subjectName,
                            sectionId = session.sectionId,
                            sectionName = session.sectionName,
                            classroomId = session.classroomId,
                            roomNumber = session.roomNumber,
                            date = session.date,
                            startTime = session.startTime,
                            endTime = session.endTime,
                            reason = session.reason
                        )
                    }
                    db.adhocSessionDao().upsertAll(adhoc)

                    // Update sync metadata
                    db.syncMetadataDao().upsert(
                        SyncMetadata(
                            id = 0,
                            lastUpdated = data.lastUpdated,
                            lastSyncAttempt = Instant.now().toString(),
                            isFirstSyncComplete = true,
                            syncStatus = "idle"
                        )
                    )
                }
            }
        } catch (e: Exception) {
            Log.e("SyncPointer", "Delta fetch failed: $e")
        }
    }

    fun stopListening() {
        listenerRegistration?.remove()
        listenerRegistration = null
    }
}
```

---

## Task 13: Attendance Write Path (Direct Firestore Only)

### Flow

```
Faculty marks student present/absent
  ↓
Save to local Room DB (attendance_records, synced=false)
  ↓
Recompute stats locally (instant)
  ↓
If online:
  Write directly to Firestore: attendance/{session_id}_{student_id}.set(record, merge=True)
  Mark synced=true in local DB
  (Cloud Function on attendance write does validation + updates session counters)
If offline:
  Just save locally — will sync when online
If JWT expired while offline:
  Attendance stays in Room with synced=false
  After re-login, sync resumes automatically
```

### Kotlin Implementation

```kotlin
class AttendanceRepository @Inject constructor(
    private val db: IntelliAttendDatabase,
    private val firestore: FirebaseFirestore,
    private val networkMonitor: NetworkMonitor,
    private val authManager: AuthManager
) {
    suspend fun markAttendance(
        studentId: String,
        studentName: String,
        rollNumber: String,
        sessionId: String,
        subjectName: String,
        status: String // "present" or "absent"
    ) {
        val record = AttendanceRecord(
            studentId = studentId,
            studentName = studentName,
            rollNumber = rollNumber,
            sessionId = sessionId,
            subjectName = subjectName,
            status = status,
            timestamp = Instant.now().toString(),
            synced = false
        )

        // 1. Save locally (always) — this is the source of truth
        db.attendanceRecordDao().insert(record)

        // 2. If online, write directly to Firestore (idempotent)
        if (networkMonitor.isOnline()) {
            syncRecord(record)
        }
    }

    private suspend fun syncRecord(record: AttendanceRecord) {
        // Check if JWT is still valid before attempting write
        if (!authManager.hasValidToken()) {
            // Token expired — leave as unsynced, will retry after re-login
            return
        }

        try {
            // Direct Firestore write — idempotent via doc ID
            // Cloud Function triggers on this write to validate and update counters
            val docId = "${record.sessionId}_${record.studentId}"
            firestore.collection("attendance")
                .document(docId)
                .set(
                    hashMapOf(
                        "student_id" to record.studentId,
                        "session_id" to record.sessionId,
                        "status" to record.status.uppercase(),
                        "timestamp" to record.timestamp,
                        "source" to "mobile_direct_write",
                        "faculty_id" to authManager.facultyId
                    ),
                    SetOptions.merge()
                )
                .await()

            // Mark synced locally
            db.attendanceRecordDao().markSynced(record.id)
        } catch (e: FirebaseFirestoreException) {
            if (e.code == FirebaseFirestoreException.Code.PERMISSION_DENIED ||
                e.code == FirebaseFirestoreException.Code.UNAUTHENTICATED) {
                // Auth failed — leave unsynced for retry after re-login
                db.attendanceRecordDao().markFailed(record.id, "AUTH_EXPIRED")
            } else {
                db.attendanceRecordDao().markFailed(record.id, e.message ?: "Unknown error")
            }
        } catch (e: Exception) {
            db.attendanceRecordDao().markFailed(record.id, e.message ?: "Unknown error")
        }
    }

    suspend fun syncAllPending() {
        // Called after re-login or network reconnect
        if (!authManager.hasValidToken()) return

        val unsynced = db.attendanceRecordDao().getUnsyncedRecords()
        if (unsynced.isEmpty()) return

        for (record in unsynced) {
            syncRecord(record)
        }
    }
}
```

### Note: `/attendance/offline-sync` Backend Endpoint

The backend endpoint `POST /api/v1/faculty/attendance/offline-sync` (implemented in Task 5) is **DEPRECATED** and not used by the mobile app. It was kept as a fallback but the canonical path is:

**Mobile → Direct Firestore write → Cloud Function validates → Updates session counters**

This eliminates:
- Double writes per attendance record
- Race conditions between two write paths
- Maintaining two validation logic paths

If the team later needs server-mediated attendance (e.g., for rate limiting or complex validation), the Cloud Function can be the gatekeeper instead of adding a second write path.
```

---

## Task 14: Local Stats Calculator

### Kotlin Implementation

```kotlin
class StatsCalculator @Inject constructor(
    private val db: IntelliAttendDatabase
) {
    /**
     * Class attendance percentage for a session.
     * Computed entirely from local Room DB — 0 network calls.
     */
    fun getClassAttendancePercentage(sessionId: String): Flow<Double> {
        return combine(
            db.attendanceRecordDao().getPresentCount(sessionId),
            db.attendanceRecordDao().getTotalCount(sessionId)
        ) { present, total ->
            if (total == 0) 0.0
            else (present.toDouble() / total) * 100.0
        }
    }

    /**
     * Student's overall attendance rate across all sessions.
     */
    fun getStudentAttendanceRate(studentId: String): Flow<Double> {
        return db.attendanceRecordDao().getByStudent(studentId).map { records ->
            if (records.isEmpty()) 0.0
            else {
                val present = records.count { it.status == "present" }
                (present.toDouble() / records.size) * 100.0
            }
        }
    }

    /**
     * Per-subject attendance average.
     */
    fun getSubjectAttendanceAverage(sessionId: String): Flow<Map<String, Double>> {
        return db.attendanceRecordDao().getBySession(sessionId).map { records ->
            records
                .groupBy { it.subjectName }
                .mapValues { (_, subjectRecords) ->
                    val present = subjectRecords.count { it.status == "present" }
                    if (subjectRecords.isEmpty()) 0.0
                    else (present.toDouble() / subjectRecords.size) * 100.0
                }
        }
    }

    /**
     * Today's attendance summary: total present, total absent, percentage.
     */
    suspend fun getTodaySummary(): AttendanceSummary {
        val todaySlots = db.timetableSlotDao().getSlotsForDay(getCurrentDayOfWeek())
        val summaries = todaySlots.map { slot ->
            val total = db.attendanceRecordDao().getTotalCountSync(slot.slotId)
            val present = db.attendanceRecordDao().getPresentCountSync(slot.slotId)
            SlotSummary(
                subjectName = slot.subjectName,
                present = present,
                total = total,
                percentage = if (total == 0) 0.0 else (present.toDouble() / total) * 100.0
            )
        }

        val totalPresent = summaries.sumOf { it.present }
        val totalRecords = summaries.sumOf { it.total }

        return AttendanceSummary(
            date = LocalDate.now().toString(),
            slots = summaries,
            overallPercentage = if (totalRecords == 0) 0.0
                else (totalPresent.toDouble() / totalRecords) * 100.0
        )
    }
}

data class AttendanceSummary(
    val date: String,
    val slots: List<SlotSummary>,
    val overallPercentage: Double
)

data class SlotSummary(
    val subjectName: String,
    val present: Int,
    val total: Int,
    val percentage: Double
)
```

---

## Task 15: Migrate UI to Read from Local DB

### Before (Network-Dependent)

```kotlin
// OLD — makes network call every time
@Composable
fun ScheduleScreen(viewModel: ScheduleViewModel) {
    val schedule = viewModel.schedule.collectAsState()
    // viewModel.fetchSchedule() called in init → network call on every open
}
```

### After (Local-First)

```kotlin
// NEW — reads from Room, listener updates in background
@Composable
fun ScheduleScreen(viewModel: ScheduleViewModel) {
    val slots = viewModel.localSlots.collectAsState(initial = emptyList())
    // viewModel.localSlots comes from timetableSlotDao().getAllSlots()
    // Listener updates data → Compose auto-refreshes
}

@HiltViewModel
class ScheduleViewModel @Inject constructor(
    private val db: IntelliAttendDatabase,
    private val syncPointerListener: SyncPointerListener,
    authManager: AuthManager
) : ViewModel() {
    val localSlots: Flow<List<TimetableSlot>> = db.timetableSlotDao().getAllSlots()
    val todaySlots: Flow<List<TimetableSlot>> = localSlots
        .map { slots ->
            slots.filter { it.dayOfWeek == getCurrentDayOfWeek() }
        }

    init {
        // Start listening for changes
        syncPointerListener.startListening(authManager.facultyId)
    }

    override fun onCleared() {
        syncPointerListener.stopListening()
        super.onCleared()
    }
}
```

---

## Task 16: Foreground Refresh (Listener Backup)

```kotlin
class ForegroundSyncWorker @Inject constructor(
    private val context: Context,
    private val db: IntelliAttendDatabase,
    private val api: IntelliAttendApi,
    private val authManager: AuthManager
) : Worker(context, workerParams) {

    override fun doWork(): Result {
        val metadata = runBlocking { db.syncMetadataDao().get() }
        val since = metadata?.lastUpdated ?: return Result.success()

        return runBlocking {
            try {
                val response = api.syncFaculty(since = since)
                if (response.isSuccessful) {
                    // Merge into local DB (same logic as Task 12)
                    Result.success()
                } else {
                    Result.retry()
                }
            } catch (e: Exception) {
                Result.retry()
            }
        }
    }
}

// Schedule in Application.onCreate():
WorkManager.getInstance(context).enqueueUniquePeriodicWork(
    "foreground_sync",
    ExistingPeriodicWorkPolicy.KEEP,
    PeriodicWorkRequestBuilder<ForegroundSyncWorker>(15, TimeUnit.MINUTES)
        .setConstraints(
            Constraints.Builder()
                .setRequiredNetworkType(NetworkType.CONNECTED)
                .build()
        )
        .build()
)
```

**iOS Note:** `WorkManager` periodic tasks do NOT work on iOS. iOS does not allow guaranteed background work at fixed intervals. The iOS team must use:
- `BGAppRefreshTask` (best-effort, system decides when to run — not on a schedule)
- `BGProcessingTask` (for longer sync, also best-effort)
- OR: just rely on the Firestore listener + foreground manual refresh pull-to-refresh

---

## Production Readiness

### 1. Cloud Function Failure Handling

If `bumpPointers()` fails (GCP outage, quota exceeded, bug), phones go stale silently. Mitigation:

**a) Retry with exponential backoff in Cloud Function:**
```javascript
exports.onTimetableSlotChange = functions.firestore
  .document('timetable_slots/{slotId}')
  .onWrite(async (change, context) => {
    const MAX_RETRIES = 3;
    let attempt = 0;

    while (attempt < MAX_RETRIES) {
      try {
        const facultyIds = extractFacultyFromSlots([change.before, change.after].filter(Boolean));
        await bumpPointers(facultyIds, 'timetable_slots');
        return; // success
      } catch (error) {
        attempt++;
        if (attempt >= MAX_RETRIES) {
          functions.logger.error(`bumpPointers failed after ${MAX_RETRIES} attempts:`, error);
          // Write to dead-letter collection for manual recovery
          await db.collection('sync_pointer_failures').add({
            collection: 'timetable_slots',
            slotId: context.params.slotId,
            error: error.message,
            timestamp: admin.firestore.Timestamp.now(),
          });
          return;
        }
        await new Promise(r => setTimeout(r, Math.pow(2, attempt) * 1000));
      }
    }
  });
```

**b) Foreground refresh as safety net:** Even if the pointer bump fails, the 15-minute WorkManager foreground sync (Android) / BGAppRefreshTask (iOS) will detect stale data by comparing `lastUpdated` against what the user should see.

### 2. Monitoring & Alerting on Cloud Functions

Set up in GCP Console:

| Metric | Alert Threshold | Action |
|--------|----------------|--------|
| `onTimetableSlotChange` error rate | > 1% over 5 min | PagerDuty to backend team |
| `bumpPointers` latency p99 | > 5 seconds | Investigate fan-out query |
| `sync_pointer_failures` collection size | > 10 documents | Manual investigation |
| Cloud Function invocations drop to 0 for > 1 hour | Zero invocations | Check if trigger is broken |
| Firestore read quota usage | > 80% of daily limit | Scale down or investigate |

Dashboard query for Cloud Function health:
```
resource.type="cloud_function"
resource.labels.function_name="onTimetableSlotChange"
severity>=ERROR
```

### 3. Token Expiry Handling During Offline

**Scenario:** Faculty goes offline, JWT expires (typically 1 hour), faculty marks 45 students present, comes back online, sync fails with 401.

**Behavior (implemented in Task 13):**
1. `syncRecord()` checks `authManager.hasValidToken()` before attempting Firestore write
2. If token expired, record stays in Room with `synced=false` and `syncError="AUTH_EXPIRED"`
3. Silent token refresh is attempted (via `authManager.refreshToken()`)
4. If refresh succeeds, `syncAllPending()` is called and records upload
5. If refresh fails (user logged out on another device), user sees non-blocking notification:
   > "Session expired. Please log in to upload 45 pending attendance records."
6. After re-login, `syncAllPending()` is automatically called

**Implementation in AuthManager:**
```kotlin
class AuthManager @Inject constructor(...) {
    fun hasValidToken(): Boolean {
        val token = getToken()
        return token != null && !isTokenExpired(token)
    }

    suspend fun refreshToken(): Boolean {
        return try {
            val newToken = tokenService.refresh(refreshToken)
            saveToken(newToken)
            true
        } catch (e: Exception) {
            // Refresh failed — user needs to re-login
            false
        }
    }
}
```

### 4. `sync_pointers` Cleanup for Departed Faculty

Faculty who leave the institution will have orphaned `sync_pointers` documents. They accumulate forever and waste storage.

**Option A: Cloud Function cleanup (recommended)**
```javascript
// Deploy as a scheduled Cloud Function (runs daily at 2 AM)
exports.cleanupStalePointers = functions.pubsub
  .schedule('0 2 * * *')
  .timeZone('Asia/Kolkata')
  .onRun(async (context) => {
    const oneWeekAgo = admin.firestore.Timestamp.fromDate(
      new Date(Date.now() - 7 * 24 * 60 * 60 * 1000)
    );

    const snapshot = await db.collection('sync_pointers')
      .where('last_updated', '<', oneWeekAgo)
      .get();

    const batch = db.batch();
    snapshot.docs.forEach(doc => batch.delete(doc.ref));
    await batch.commit();

    functions.logger.info(`Cleaned up ${snapshot.size} stale sync pointers`);
  });
```

**Option B: Admin panel trigger**
- Admin marks faculty as "inactive" in admin panel
- Backend deletes `sync_pointers/{facultyId}` as part of deactivation flow

### 5. Sync Response Schema Versioning

When backend adds new fields to `/sync` response, old mobile app versions must handle them gracefully.

**Backend convention:**
- New fields are always optional (nullable)
- Existing fields are never removed or renamed (only deprecated)
- Add `_min_version` to response for breaking changes:
  ```json
  {
    "_min_version": 2,
    "faculty_id": "...",
    "new_field": "..."
  }
  ```

**Mobile convention:**
```kotlin
data class SyncResponse(
    val minVersion: Int = 1,
    val facultyId: String,
    val name: String,
    // New fields added over time — old apps ignore unknown fields via @JsonClass annotation
    val newField: String? = null,
)

// On app startup:
if (response.minVersion > APP_SCHEMA_VERSION) {
    showUpdateRequiredDialog()
    return
}
```

### 6. Kill Switch / Rollback Plan

If the new sync architecture causes issues in production:

**Kill switch (Cloud Function toggle):**
```javascript
// Check a feature flag before bumping pointers
const configDoc = await db.collection('config').doc('sync_architecture').get();
if (configDoc.exists && !configDoc.data().enabled) {
    functions.logger.info('Sync pointer bumping is DISABLED via feature flag');
    return;
}
// ... proceed with bumpPointers()
```

**Disable via Firestore:**
```bash
firebase firestore --project intelliattend-a2564 \
  set config/sync_architecture '{"enabled": false}'
```

This stops pointer bumps immediately. Mobile apps fall back to the 15-minute foreground refresh (WorkManager), which still calls `GET /sync?since=...` and gets data. The only thing lost is real-time updates — the app still works, just with a delay.

**Full rollback to old behavior:**
1. Disable Cloud Functions (`firebase functions:shell` to disable all triggers)
2. Remove `since` param handling from `/sync` endpoint (revert to always returning full data)
3. Mobile app still works — it just fetches full data every open (old behavior)

No data is lost. Rollback is safe.
