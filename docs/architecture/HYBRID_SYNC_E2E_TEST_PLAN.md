# Hybrid Sync Architecture — End-to-End Test Plan

---

## Test 1: First Login Full Sync

### Setup
- Fresh app install (wipe local DB)
- Faculty account exists in Firestore
- No `sync_pointers` doc yet (or one exists)

### Steps
1. Faculty logs in with valid credentials
2. App calls `GET /api/v1/faculty/sync` (no `since` param)

### Expected Results
| Check | Expected |
|-------|----------|
| HTTP status | 200 OK |
| Response contains `faculty_id` | Yes |
| Response contains `name` | Yes |
| Response contains `weekly_schedule` | Non-empty array |
| Response contains `student_rosters` | Non-empty dict |
| Response contains `last_updated` | ISO timestamp string |
| Local DB: `faculty_profile` | 1 row inserted |
| Local DB: `timetable_slots` | Rows inserted (one per class) |
| Local DB: `student_rosters` | Rows inserted |
| Local DB: `sync_metadata.isFirstSyncComplete` | `true` |
| UI shows schedule | Yes, from local DB |

### Verification Commands
```bash
# Check Firestore view was created
firebase firestore --project intelliattend-a2564 \
  documents get timetable_views/{faculty_id}

# Verify response structure
curl -H "Authorization: Bearer $JWT" \
  https://api.intelliattend.com/api/v1/faculty/sync | jq 'keys'
```

---

## Test 2: Subsequent Open — No Changes (304)

### Setup
- Faculty already completed first sync
- `sync_metadata.lastUpdated` = `"2026-05-05T10:30:00Z"`
- No admin changes made since

### Steps
1. Kill and reopen app
2. App calls `GET /api/v1/faculty/sync?since=2026-05-05T10:30:00Z`

### Expected Results
| Check | Expected |
|-------|----------|
| HTTP status | **304 Not Modified** |
| Response body | `{"detail": "No changes since last sync"}` |
| Local DB unchanged | Yes — same row counts |
| UI loads from local | Instant, no loading spinner |
| Firestore reads consumed | 0 (served from cached view) |

---

## Test 3: Admin Changes Schedule → Cloud Function → Mobile Updates

### Setup
- Faculty logged in, app in foreground
- Firestore listener attached to `sync_pointers/{facultyId}`
- Admin has access to timetable management

### Steps
1. Admin updates a timetable slot via admin panel or API:
   ```bash
   curl -X PATCH \
     https://api.intelliattend.com/api/v1/admin/timetable/slot_123 \
     -d '{"start_time": "10:00", "end_time": "11:00"}'
   ```
2. Observe Cloud Functions logs
3. Observe mobile app behavior

### Expected Results — Cloud Function Side
| Check | Expected |
|-------|----------|
| `onTimetableSlotChange` triggered | Yes |
| Log shows faculty IDs resolved | `Bumping sync_pointers for N faculty` |
| `sync_pointers/{facultyId}` updated | `last_updated` = new timestamp |
| `changed_fields` contains `["timetable_slots"]` | Yes |

### Expected Results — Mobile Side
| Check | Expected |
|-------|----------|
| Firestore listener fires | Within 1-2 seconds of admin change |
| `since` comparison detects newer server version | `server_updated > local_updated` |
| Delta fetch returns updated data | 200 OK with new schedule |
| Local DB updated | Slot times changed for slot_123 |
| UI reflects new time | Yes, Compose auto-refreshes |
| `sync_metadata.lastUpdated` updated | New timestamp saved |

### Verification Commands
```bash
# Check Cloud Function logs
firebase functions:log --project intelliattend-a2564 \
  --only onTimetableSlotChange

# Check sync_pointer was bumped
firebase firestore --project intelliattend-a2564 \
  documents get sync_pointers/{faculty_id}

# Check timetable_views was rebuilt
firebase firestore --project intelliattend-a2564 \
  documents get timetable_views/{faculty_id}
```

---

## Test 4: Offline Attendance → Sync When Online

### Setup
- Faculty has completed first sync
- Active session exists in `ActiveSessions`
- Put device in airplane mode

### Steps
1. Disable network (airplane mode)
2. Faculty opens session, marks 45 students present/absent
3. Re-enable network
4. Wait 5 seconds

### Expected Results — Offline
| Check | Expected |
|-------|----------|
| Attendance saves to local DB | `synced=false` for all 45 records |
| Stats computed locally | Percentage shows correctly |
| No network errors | App works normally |
| Local DB: `attendance_records` | 45 rows, all `synced=false` |

### Expected Results — When Online
| Check | Expected |
|-------|----------|
| Auto-sync triggers | Within 5 seconds of reconnect |
| Direct Firestore write to `attendance/{sessionId}_{studentId}` | All 45 docs created (idempotent) |
| Local DB: `synced` column | All `true` (or failed ones marked) |
| Cloud Function `onAttendanceWrite` fires | Validates and updates session counters |
| `ActiveSessions/{id}/attendees` | Updated via Cloud Function or direct write |

### Verification Commands
```bash
# Check local DB (via adb)
adb shell "run-as com.intelliattend.faculty \
  cat databases/intelliattend_faculty.db | \
  sqlite3 'SELECT COUNT(*) FROM attendance_records WHERE synced=0'"

# Check backend endpoint
curl -X POST \
  -H "Authorization: Bearer $JWT" \
  -H "Content-Type: application/json" \
  -d '{"records":[{"student_id":"23N31A6601","session_id":"sess123","status":"present"}]}' \
  https://api.intelliattend.com/api/v1/faculty/attendance/offline-sync | jq
```

---

## Test 5: Conflict Resolution — Server Wins for Schedule

### Setup
- Faculty has local schedule data
- Admin changes a slot time to a different value

### Steps
1. Admin changes slot_456 from "09:00-10:00" to "11:00-12:00"
2. Faculty app receives update via listener
3. Check local DB after merge

### Expected Results
| Check | Expected |
|-------|----------|
| Local slot_456 start_time | "11:00" (server value) |
| Local slot_456 end_time | "12:00" (server value) |
| Faculty's local changes (if any) | Overwritten by server |

---

## Test 6: Idempotency — Double Attendance Submission

### Setup
- Active session exists
- Student already marked present

### Steps
1. Faculty marks student "23N31A6601" as present
2. Faculty marks same student again (duplicate)
3. Check database

### Expected Results
| Check | Expected |
|-------|----------|
| `student_attendance` collection | 1 doc for `23N31A6601_sess123` |
| Document overwritten, not duplicated | Yes — doc ID is idempotent key |
| `ActiveSessions/{id}/attendees/{studentId}` | 1 doc, status = "PRESENT" |
| Backend `present_count` | Not double-counted |

---

## Test 7: Foreground Refresh (Listener Backup)

### Setup
- App was backgrounded for 30+ minutes
- Admin made schedule changes during that time

### Steps
1. Admin changes schedule while app is backgrounded
2. Bring app to foreground
3. ForegroundSyncWorker runs (or manual refresh)

### Expected Results
| Check | Expected |
|-------|----------|
| Worker detects stale data | `lastUpdated` is older than server |
| Delta fetch returns changes | 200 OK with updated schedule |
| Local DB updated | New slot times applied |
| UI refreshes | Yes |

---

## Test 8: Security Rules Enforcement

### Setup
- Faculty logged in with valid JWT
- Attempt to write to restricted collections

### Steps
```bash
# Try to write to timetable_slots as faculty
firebase firestore --project intelliattend-a2564 \
  set timetable_slots/test_slot '{"day":"Monday"}' \
  --token="$FACULTY_TOKEN"

# Try to write to sync_pointers as faculty
firebase firestore --project intelliattend-a2564 \
  set sync_pointers/fac001 '{"last_updated":"2026-01-01"}' \
  --token="$FACULTY_TOKEN"
```

### Expected Results
| Collection | Write Attempt | Result |
|-----------|--------------|--------|
| `timetable_slots` | Faculty token | **DENIED** |
| `sync_pointers` | Faculty token | **DENIED** |
| `timetable_views` | Faculty token | **DENIED** |
| `faculty` | Faculty token | **DENIED** |
| `sync_pointers` (read) | Faculty token | **ALLOWED** |
| `timetable_slots` (read) | Faculty token | **ALLOWED** |

---

## Test 9: Migration Script — Seed Sync Pointers

### Setup
- Existing faculty in `faculty` collection
- No `sync_pointers` documents exist

### Steps
```bash
cd backend
python -m scripts.seed_sync_pointers
```

### Expected Results
| Check | Expected |
|-------|----------|
| Script reports faculty count | Matches actual faculty count |
| `sync_pointers` docs created | One per faculty |
| Each doc has `last_updated` | Server timestamp |
| Each doc has `changed_fields` | `["initial_seed"]` |
| Each doc has `seeded_at` | Server timestamp |
| Re-run skips existing | No duplicate writes |

---

## Test 10: End-to-End Flow (Complete Scenario)

### Scenario
1. **Faculty A** logs in for first time → full sync → sees schedule for Mon-Fri
2. **Admin** adds an ad-hoc class for Faculty A on Wednesday at 2 PM
3. Faculty A's phone receives push → updates local DB → shows new Wednesday class
4. Faculty A goes offline (airplane mode)
5. Faculty A starts the Wednesday class session
6. Faculty A marks 30 students present, 5 absent (all offline)
7. Faculty A turns network back on
8. Attendance syncs to server → 35 records created
9. Faculty A checks stats → "92% attendance today" (computed locally)
10. **Faculty B** (teaching same section) gets notified of schedule change too

### Verification
| Step | What to Check |
|------|--------------|
| 1 | Local DB has all tables populated, `isFirstSyncComplete=true` |
| 2 | Cloud Function log shows pointer bumped for Faculty A |
| 3 | Faculty A's app shows new Wednesday class without manual refresh |
| 4-6 | Attendance records saved locally with `synced=false` |
| 7-8 | 35 records written directly to Firestore `attendance/` collection, all `synced=true` |
| 9 | Stats show correct percentage (30/35 = 85.7% or as computed) |
| 10 | Faculty B's `sync_pointers` also bumped (shared section) |

---

## Test 11: First Sync Interrupted Mid-Write (Transaction Rollback)

### Setup
- Fresh app install
- Faculty logs in, sync starts
- Kill the app or lose network during the atomic Room transaction

### Steps
1. Faculty logs in
2. App calls `GET /sync` — receives data
3. During `db.runInTransaction { ... }`, force-kill the app
4. Reopen app

### Expected Results
| Check | Expected |
|-------|----------|
| `sync_metadata.isFirstSyncComplete` | `false` (transaction rolled back) |
| Local DB tables | Either ALL populated or ALL empty (no partial state) |
| App behavior | Shows retry screen, not dashboard |
| Retry succeeds | Yes — full sync restarts from scratch |

---

## Test 12: Offline Attendance for 24+ Hours, Then Reconnect

### Setup
- Faculty completed first sync
- JWT expires after 1 hour
- Put device in airplane mode for 24 hours

### Steps
1. Disable network (airplane mode)
2. Over 24 hours, faculty marks attendance in multiple sessions (e.g., 100 students across 3 classes)
3. Re-enable network
4. JWT has expired

### Expected Results
| Check | Expected |
|-------|----------|
| During offline | All records saved locally with `synced=false` |
| On reconnect | `authManager.hasValidToken()` returns `false` |
| Silent token refresh | Attempted — succeeds if user is still logged in server-side |
| If refresh succeeds | All 100 records sync, `synced=true` |
| If refresh fails | Records stay `synced=false`, user sees notification: "Please log in to upload X pending records" |
| After re-login | `syncAllPending()` called automatically, all records sync |
| No duplicate records | Firestore doc ID `{sessionId}_{studentId}` prevents duplicates |

---

## Test 13: Two Devices, Same Faculty Account

### Setup
- Faculty logs into Device A (phone) and Device B (tablet) simultaneously
- Both devices complete first sync

### Steps
1. Admin changes a schedule slot
2. Observe both devices

### Expected Results
| Check | Expected |
|-------|----------|
| Cloud Function bumps `sync_pointers/{facultyId}` | Once (both devices listen to same pointer) |
| Device A receives update | Yes, via Firestore listener |
| Device B receives update | Yes, via Firestore listener |
| Both devices show same schedule | Yes, both merged same server data |
| Device A marks attendance | Direct Firestore write, idempotent |
| Device B sees attendance | Yes, via Firestore real-time update on `attendance/` |
| No conflicts | Same pointer, both server-wins, no bidirectional sync |

---

## Test 14: Token Expires While Offline (Re-login, Attendance Preserves)

### Setup
- Faculty is offline
- Marks 20 students present
- JWT expires during offline period

### Steps
1. Go offline
2. Mark 20 students present
3. Wait for JWT to expire (or manually invalidate token server-side)
4. Turn network on
5. Observe behavior

### Expected Results
| Check | Expected |
|-------|----------|
| Sync attempt | `authManager.hasValidToken()` returns `false` |
| Attendance records | Stay in Room with `synced=false`, `syncError="AUTH_EXPIRED"` |
| User sees | Non-blocking notification: "Session expired. Log in to upload 20 records." |
| User logs in again | Token refreshed |
| After re-login | `syncAllPending()` called, all 20 records sync |
| No data loss | Attendance records preserved throughout logout → re-login cycle |
| Local DB not wiped | Only auth tokens are cleared on logout; Room data persists |

---

## Test 15: Cloud Function Failure → Foreground Refresh Recovery

### Setup
- Admin changes schedule
- Cloud Function fails to bump pointer (simulate by disabling function or causing error)

### Steps
1. Admin changes a slot time
2. Cloud Function fails (check logs for error)
3. Wait for WorkManager foreground sync (15 min on Android)

### Expected Results
| Check | Expected |
|-------|----------|
| Pointer NOT bumped | `sync_pointers/{facultyId}.last_updated` is old |
| Mobile listener does NOT fire | Pointer hasn't changed |
| WorkManager runs after 15 min | `ForegroundSyncWorker` calls `GET /sync?since=...` |
| Server detects stale view | `since < timetable_views.last_updated` |
| Server returns updated data | 200 OK with new schedule |
| Mobile updates local DB | Slot time changed |
| UI refreshes | Yes |
| Dead-letter entry created | `sync_pointer_failures` collection has the failed entry (if CF logged it) |
