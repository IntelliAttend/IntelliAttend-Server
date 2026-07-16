# SmartBoard Attendance Flow — Integration Questionnaire

**Author:** Server Team  
**Date:** 2026-07-02  
**Status:** Awaiting SmartBoard team input  
**Priority:** P0 — must resolve before school pilot

---

## 1. Purpose

This document maps every attendance-related flow between the SmartBoard Flutter app and the server (FastAPI), and asks detailed questions where we found mismatches or gaps. Your answers will determine whether we fix the server, the SmartBoard client, or both.

---

## 2. Current Architecture (What We Found)

### 2.1 Server-Side Endpoints

| Endpoint | Method | Purpose | Payload In |
|----------|--------|---------|------------|
| `POST /api/v1/board/session/attendance/submit` | REST | Batch attendance submit (tap-to-mark) | `{ session_id, present_emails: [], absent_emails: [] }` |
| `WS /api/v1/ws` event `attendance_submit` | WS | Same as above, over WebSocket | Same payload via WS message |
| `POST /api/v1/board/sync/vault` | REST | Offline QR scan vault drain | `{ session_id, queued_scans: [{ student_id, qr_payload, timestamp }] }` |
| `POST /api/v1/board/session/terminate` | REST | End session | `{ session_id }` |
| `GET /api/v1/board/session/{id}/present-students` | REST | Reconciliation | Path param `session_id` |

### 2.2 SmartBoard Client-Side Code

| Component | Action |
|-----------|--------|
| `websocket_service.dart` | Connects to `/ws/session/{id}?token=...`, **only listens** (never sends) |
| `attendance_screen.dart` | Shows QR code + seating grid, **only "End Session" button** exists |
| `sync_manager.dart` | Drains Isar offline vault → `POST /api/v1/board/sync/vault` every 30s + on connectivity change |
| `api_service.dart` | REST client for `syncVault`, `terminateSession`, `getWebSocketTicket`, heartbeat, etc. |

---

## 3. Flow-by-Flow Analysis & Questions

### Flow A: Student scans QR on SmartBoard → Attendance recorded

**What we believe happens:**
1. SmartBoard screen shows rotating QR (TOTP-based)
2. Student scans QR with their phone
3. Student phone submits scan to server via `POST /api/v2/attendance/scan` (student app)
4. Server broadcasts `ATTENDANCE_MARKED` via WS
5. SmartBoard WS receives `ATTENDANCE_MARKED` → seat turns green
6. If offline, student phone saves locally, SmartBoard stores in Isar vault
7. SyncManager drains Isar vault → `POST /api/v1/board/sync/vault`

**Questions:**

**Q1:** When a student scans the QR code shown on the SmartBoard, does the STUDENT'S phone submit the attendance (via `POST /api/v2/attendance/scan`), or does the SMARTBOARD submit it?

**Q2:** If the student phone submits, what does the SmartBoard's QR code contain? Is it a session-level TOTP hash that the student app sends to the server? Or does the QR encode a direct URL?

**Q3:** If the SmartBoard itself records scans (e.g., the student taps a seat on the board), how does the board know which scanned the QR? Is there a "tap seat → scan QR with phone camera" flow, or "select student name → mark as present" flow?

**Q4:** The `sync/vault` endpoint (`board.py:688-740`) processes queued scans via `AttendanceService.mark_attendance()` — does this path record to `AttendanceRecord` (PostgreSQL) or to a different table? **We need to verify this handles deduplication correctly.** On your side, what fields does each queued scan record contain?

---

### Flow B: Teacher taps student on SmartBoard touch screen → Mark present

**Assumption:** This is the "tap-to-mark" flow — the teacher touches a student seat on the board's seating grid to mark them present.

**What the server has ready:**

- **WS path:** Send `attendance_submit` event over WebSocket → server processes via `BoardMarkService.mark_students()` → broadcasts `student_verified` + `attendance_updated` + `ATTENDANCE_MARKED` to room
- **REST path:** `POST /api/v1/board/session/attendance/submit` → same `BoardMarkService.mark_students()` → returns `{ status, present, absent }`

**What the SmartBoard currently does:**
- The SmartBoard `websocket_service.dart` NEITHER sends `attendance_submit` NOR calls the REST endpoint
- The `attendance_screen.dart` has NO "Submit" button — only "End Session"
- The ONLY attendance data path from the board is the offline vault sync (Flow A)

**Questions:**

**Q5:** Does the SmartBoard UI have a "tap seat to mark present" feature? If yes, how does it currently send that data to the server? If not, do you plan to add it?

**Q6:** The `AttendanceSubmitRequest` schema expects `present_emails: string[]` and `absent_emails: string[]`. On the board side, when a teacher taps a student, do you have:
  - The student's email? Or only a student ID / roll number?
  - A way to differentiate "present" tap from "absent" tap?

**Q7:** When the teacher taps multiple students (e.g., marks 5 students present in quick succession), should the board:
   - (a) Send ONE request per student (immediate individual)?
   - (b) Accumulate and send them in a BATCH when teacher clicks "Submit"?
   - (c) Both — send immediately per-tap, and also allow a batch "Submit" for absent students?

**Q8:** If option (b): Is there a "Submit" button on the SmartBoard UI that triggers the batch send? We searched the codebase and did NOT find one. Can you point us to where it is, or confirm it doesn't exist yet?

---

### Flow C: "Save Locally" — Offline attendance storage

**Assumptions:** When the SmartBoard cannot reach the server, attendance marks are stored locally in an Isar database and sync later.

**What we found:**
- Isar DB with `QueuedScan` schema (in `models/isar_schemas.dart`)
- `SyncManager` flushes queued scans via `POST /api/v1/board/sync/vault`
- No UI button labeled "Save Locally" found — this appears to be automatic on network failure

**Questions:**

**Q9:** What triggers the "Save Locally" behavior? Is it:
   - (a) Automatic — when a network call fails, the data is automatically queued?
   - (b) Manual — a button the teacher presses to save offline?
   - (c) Both — automatic fallback with a manual override button?

**Q10:** The `QueuedScan` Isar schema — what fields does it store? We found it has `studentId`, `scannedTotpHash`, `scanTimestamp`, `sessionId`. Are there any other fields?

**Q11:** When the vault is synced (`POST /api/v1/board/sync/vault`), the server processes each scan via `AttendanceService.mark_attendance()` with `is_offline=true`. Do you expect:
   - Each student to be marked individually via this path?
   - Or would you prefer the vault to use the batch `POST /session/attendance/submit` endpoint instead?

**Q12:** What is the expected deduplication behavior? If a student's attendance is already recorded on the server (from the student's phone scan or faculty manual mark), should the vault sync:
   - (a) Silently skip duplicates?
   - (b) Return an error for duplicates?
   - (c) Overwrite with new data?

---

### Flow D: "End Session" → What gets submitted?

**What we found:**
- "End Session" button exists in `attendance_screen.dart:691-709`
- Calls `ApiService.terminateSession(sessionId)` → `POST /api/v1/board/session/terminate`
- On failure, enqueues via `HeartbeatService.enqueuePendingTermination()`

**Questions:**

**Q13:** When the teacher clicks "End Session", should ALL locally marked students be submitted to the server BEFORE the session ends? Or does the teacher expect to end the session first, and then sync the vault?

**Q14:** Does the "End Session" flow:
   - (a) First flush all pending local marks → then terminate?
   - (b) Only terminate (rely on SyncManager to flush later)?
   - (c) Something else?

**Q15:** After the session ends, is the teacher shown a summary screen with present/absent counts? We saw a `SummaryScreen` import — does it compare local counts with server counts?

---

### Flow E: WebSocket Connection URL

**Critical finding:** The SmartBoard connects to `/ws/session/{id}?token=...` (`websocket_service.dart:169`) but the server does NOT have this route.

**Server's WS routes:**
| Route | Purpose |
|-------|---------|
| `/api/v1/ws` | Unified WS endpoint (all roles, uses `session_id` query param) |
| `/api/v1/websocket/board/{board_id}` | Legacy board-specific endpoint |
| `/api/v1/websocket/session/{session_id}` | Session-specific endpoint |

**Questions:**

**Q16:** Does the WS connection actually work in production? Is there a reverse proxy / load balancer that translates `/ws/session/{id}` to one of the server's actual routes?

**Q17:** If (when) we fix the URL, which route should the SmartBoard use?
   - (a) `/api/v1/ws?session_id={id}&token={token}` — unified handler (supports board + faculty roles)
   - (b) `/api/v1/websocket/board/{board_id}` — legacy board endpoint
   - (c) `/api/v1/websocket/session/{session_id}` — session-specific

**Q18:** The SmartBoard WS only receives events. Do you plan to add sending (e.g., `attendance_submit` event)? If yes, which route would need bi-directional support?

---

### Flow F: Heartbeat & Session Lifecycle

**What we found:**
- `POST /api/v1/board/heartbeat` sends every 5 min (`HeartbeatService`)
- `POST /api/v1/board/session/initiate` called on OTP entry
- `GET /api/v1/board/preflight` called before session starts

**Questions:**

**Q19:** When the heartbeat response indicates the session has been terminated server-side (e.g., faculty ended from their app), what should the SmartBoard do?
   - (a) Show a "Session Ended" dialog and return to home screen
   - (b) Allow the teacher to continue marking and submit as batch
   - (c) Show a warning but keep the session active locally

**Q20:** Does the SmartBoard ever check `GET /api/v1/board/session/{id}/present-students` (the reconciliation endpoint) to self-correct its local state after WS reconnect?

---

### Flow G: "attendance_submitted" / "attendance_submit" Event Type

**What we found:**
- The server handles `attendance_submit` WS event from roles `board`, `smartboard`, `faculty`
- The SmartBoard never sends this event
- The faculty app never sends `attendance_submit` either (they send `mark_attendance` instead)

**Questions:**

**Q21:** Do you have any plans to use the `attendance_submit` WebSocket event? Or should we deprecate the WS path and only keep the REST endpoint?

**Q22:** Which event type does the SmartBoard expect to receive when attendance is marked from another source (faculty app, student app)? We currently broadcast:
   - `student_verified` (per-student event with name, id, status, source)
   - `ATTENDANCE_MARKED` (backward-compat summary event with counts)
   
   Does the SmartBoard's `onAttendanceMarked` stream handler (`_handleMessage` → `ATTENDANCE_MARKED` case) work correctly with these payloads?

**Q23:** The `PresentStudent.fromJson()` expects `student_email`, `student_name`, `trust_score`. But our `student_verified` broadcast uses `email`/`name` (not `student_email`/`student_name`). Is this mismatch handled on your side?

---

### Flow H: Faculty App ↔ SmartBoard Coexistence

**Questions:**

**Q24:** When the faculty marks attendance from their phone while the SmartBoard is active, should the SmartBoard UI:
   - (a) Immediately show the seat turning green (via WS broadcast)?
   - (b) Only update when the teacher manually refreshes?
   - (c) Show a notification/animation?

**Q25:** Currently, the server broadcasts THREE events to `attendance:{session_id}` when faculty marks:
   1. `student_verified` (per-student) 
   2. `attendance_updated` (counter summary)
   3. `attendance_success` (to user room)
   
   The SmartBoard currently only handles `ATTENDANCE_MARKED` and `full_state_sync`. It does NOT handle `student_verified`. Is this intentional, or should we add `student_verified` handling on the board side?

---

## 4. Payload Contract Reference (For Your Reference)

### Server sends to WebSocket room `attendance:{session_id}`

**`student_verified`** (from faculty manual mark OR board tap-to-mark):
```json
{
  "type": "student_verified",
  "event": "student_verified",
  "student_id": "STU001",
  "roll": "STU001",
  "student_name": "John Doe",
  "name": "John Doe",
  "status": "PRESENT",
  "marked_by": "manual_faculty",
  "source": "manual_faculty",
  "recorded_at": "2026-07-02T10:30:00Z"
}
```

**`ATTENDANCE_MARKED`** (backward compat — from board tap-to-mark):
```json
{
  "type": "ATTENDANCE_MARKED",
  "session_id": "session_test_123",
  "present_count": 5,
  "absent_count": 2,
  "timestamp": "2026-07-02T10:30:00Z"
}
```

**`attendance_updated`** (counter summary — from any source):
```json
{
  "type": "attendance_updated",
  "event": "attendance_updated",
  "present": 18,
  "absent": 5,
  "pending": 0
}
```

**`full_state_sync`** (on initial WS connect):
```json
{
  "type": "full_state_sync",
  "session_id": "session_test_123",
  "total_present": 18,
  "total_students": 35,
  "present_students": [{ "student_id": "STU001", "student_name": "John Doe", "status": "PRESENT", ... }],
  "roster": [...]
}
```

### Server expects from SmartBoard

**`POST /api/v1/board/session/attendance/submit`** (REST):
```json
{
  "session_id": "session_test_123",
  "present_emails": ["stu_001@school.edu", "stu_002@school.edu"],
  "absent_emails": ["stu_003@school.edu"]
}
```

**`attendance_submit`** (WS event — alternative to REST):
```json
{
  "type": "attendance_submit",
  "session_id": "session_test_123",
  "present_emails": ["stu_001@school.edu"],
  "absent_emails": ["stu_003@school.edu"]
}
```

---

## 5. Summary of Known Mismatches (Must Fix)

| # | Issue | Severity | Server Fix? | Board Fix? |
|---|-------|----------|-------------|------------|
| 1 | WS URL `/ws/session/{id}` does not match any server route | HIGH | Add route? | Fix URL? |
| 2 | SmartBoard never sends `attendance_submit` or calls REST submit | HIGH | — | Add submission logic |
| 3 | No "Submit" button exists in SmartBoard UI for tap-to-mark batch | HIGH | — | Add UI + flow |
| 4 | SyncManager vault sends QR-hash data, not present/absent lists | MEDIUM | Already works | Verify expected |
| 5 | SmartBoard doesn't handle `student_verified` WS event | MEDIUM | — | Add handler (optional) |
| 6 | `present_emails` expects emails but board may only have student IDs | MEDIUM | Accept both emails & IDs | Accept emails from board? |

---

## 6. Next Steps

Please answer the questions above (even a short answer per question helps). Based on your responses, we will:

1. **If you need tap-to-mark → fix SmartBoard** to call `POST /api/v1/board/session/attendance/submit` (or send `attendance_submit` over WS)
2. **If you use vault sync → verify server** processes `sync/vault` correctly into `AttendanceRecord`
3. **If WS doesn't connect → fix URL** on either side
4. **Fill any contract gaps** in event payloads

**Please respond with:**
- Answers to Q1–Q25 (inline or bullet points)
- Screen recording or screenshots of the SmartBoard attendance screen (especially any Save/Submit buttons)
- Screenshot of the Isar `QueuedScan` schema if different from what we found
- Confirmation of the exact WS URL that works in production

---

*This document replaces all previous SMARTBOARD_WEBSOCKET_INTEGRATION.md drafts. Once we have your answers, we will produce a single authoritative integration contract.*
