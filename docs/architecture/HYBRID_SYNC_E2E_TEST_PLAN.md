# Hybrid Sync Architecture — End-to-End Test Plan

**Domain under test:** `https://intelliattend.balaseetharamanjaneyulu.com`  
**Alternative domain:** `https://api-dev.balaseetharamanjaneyulu.com` (development)

---

## Test 1: First Login Full Sync

### Setup
- Fresh app install (wipe local DB)
- Faculty account exists in Firestore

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
| UI shows schedule | Yes, from local DB |

### Verification Commands
```bash
# Verify API response
curl -H "Authorization: Bearer $JWT" \
  https://intelliattend.balaseetharamanjaneyulu.com/api/v1/faculty/sync | jq 'keys'
```

---

## Test 2: Subsequent Open — No Changes (304)

### Setup
- Faculty already completed first sync
- `last_updated` known from previous sync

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
| Firestore reads consumed | 0 (served from Redis or cached view) |

---

## Test 3: Admin Changes Schedule → Server Updates Faculty

### Setup
- Faculty logged in, app in foreground
- Faculty listens to `ActiveSessions` or uses delta sync

### Steps
1. Admin updates a timetable slot via admin panel or API:
   ```bash
   curl -X PATCH \
     https://intelliattend.balaseetharamanjaneyulu.com/api/v1/admin/timetable/slot_123 \
     -d '{"start_time": "10:00", "end_time": "11:00"}'
   ```

### Expected Results
| Check | Expected |
|-------|----------|
| Server writes updated view | `timetable_views/{faculty_id}` rebuilt |
| Next faculty sync returns updated data | 200 OK with new schedule |
| Local DB updated | Slot times changed for slot_123 |
| UI reflects new time | Yes |

---

## Test 4: Offline Attendance → Sync When Online

### Setup
- Faculty has completed first sync
- Active session exists in `ActiveSessions`
- Put device in airplane mode

### Steps
1. Disable network (airplane mode)
2. Faculty marks students present/absent
3. Re-enable network

### Expected Results — Offline
| Check | Expected |
|-------|----------|
| Attendance saves to local DB | `synced=false` for all records |
| No network errors | App works normally |

### Expected Results — When Online
| Check | Expected |
|-------|----------|
| Auto-sync triggers | Records submitted to `POST /api/v1/sync/submit` |
| Server returns 202 Accepted | With `Accept-Token` for polling |
| Records resolved by server | `ResolutionService` matches scans to sessions |
| Local DB: `synced` column | All `true` (or failed ones marked) |

### Verification Commands
```bash
# Check backend endpoint
curl -X POST \
  -H "Authorization: Bearer $JWT" \
  -H "Content-Type: application/json" \
  -d '{"records":[{"student_id":"23N31A6601","session_id":"sess123","status":"present"}]}' \
  https://intelliattend.balaseetharamanjaneyulu.com/api/v1/faculty/attendance/offline-sync | jq
```

---

## Test 5: Conflict Resolution — Server Wins for Schedule

### Setup
- Faculty has local schedule data
- Admin changes a slot time to a different value

### Steps
1. Admin changes slot_456 from "09:00-10:00" to "11:00-12:00"
2. Faculty app receives update via next sync
3. Check local DB after merge

### Expected Results
| Check | Expected |
|-------|----------|
| Local slot_456 start_time | "11:00" (server value) |
| Local slot_456 end_time | "12:00" (server value) |

---

## Test 6: Idempotency — Double Attendance Submission

### Setup
- Active session exists
- Student already marked present

### Steps
1. Faculty marks student as present
2. Faculty marks same student again (duplicate)

### Expected Results
| Check | Expected |
|-------|----------|
| `student_attendance` collection | 1 doc per student per session |
| Document ID is `{sessionId}_{studentId}` | Prevents duplicates |
| `ActiveSessions/{id}/attendees/{studentId}` | 1 doc, status = "PRESENT" |
| Backend `present_count` | Not double-counted |

---

## Test 7: Foreground Refresh

### Setup
- App was backgrounded for 30+ minutes
- Admin made schedule changes during that time

### Steps
1. Admin changes schedule while app is backgrounded
2. Bring app to foreground

### Expected Results
| Check | Expected |
|-------|----------|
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
```

### Expected Results
| Collection | Write Attempt | Result |
|-----------|--------------|--------|
| `timetable_slots` | Faculty token | **DENIED** |
| `timetable_views` | Faculty token | **DENIED** |
| `faculty` | Faculty token | **DENIED** |

---

## Test 9: Two Devices, Same Faculty Account

### Setup
- Faculty logs into Device A (phone) and Device B (tablet) simultaneously
- Both devices complete first sync

### Steps
1. Admin changes a schedule slot
2. Observe both devices

### Expected Results
| Check | Expected |
|-------|----------|
| Device A receives update | Yes, via next sync |
| Device B receives update | Yes, via next sync |
| Both devices show same schedule | Yes |
| No conflicts | Same data, server-wins pattern |

---

## Test 10: Token Expires While Offline (Re-login, Attendance Preserves)

### Setup
- Faculty is offline, marks students present
- JWT expires during offline period

### Steps
1. Go offline
2. Mark students present
3. Wait for JWT to expire
4. Turn network on

### Expected Results
| Check | Expected |
|-------|----------|
| Sync attempt | Auth fails — token expired |
| Attendance records | Stay in local DB with `synced=false` |
| After re-login | Records sync automatically |
| No data loss | Attendance records preserved through logout cycle |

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
| Local DB tables | Either ALL populated or ALL empty (no partial state) |
| App behavior | Shows retry screen, not dashboard |
| Retry succeeds | Yes — full sync restarts from scratch |
