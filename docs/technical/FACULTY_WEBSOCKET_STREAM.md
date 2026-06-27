# Faculty WebSocket Stream — Real-Time Attendance Control

**Audience**: Faculty Mobile App Team (Flutter / React Native)  
**Author**: Server Team  
**Date**: 2026-06-12  
**Status**: Ready for implementation (v4.0)

---

## Table of Contents

1. [Overview](#1-overview)
2. [Architecture](#2-architecture)
3. [Obtaining the WebSocket Token](#3-obtaining-the-websocket-token)
4. [Connection Flow](#4-connection-flow)
5. [Authentication](#5-authentication)
6. [Initial State Sync (faculty_sync)](#6-initial-state-sync-faculty_sync)
7. [Marking Attendance via WebSocket](#7-marking-attendance-via-websocket)
8. [Real-Time Broadcasts Received](#8-real-time-broadcasts-received)
9. [Error Handling & Disconnection](#9-error-handling--disconnection)
10. [Implementation Files](#10-implementation-files)
11. [Design Rationale](#11-design-rationale)

---

## 1. Overview

The Faculty phone connects to the same WebSocket room as the SmartBoard. Unlike the board (read-only), the faculty has **read-write** access: they can tap a student's name on their phone and mark them present in real time.

This enables three key scenarios:

| Scenario | How it works |
|----------|-------------|
| **Live roster view** | Faculty sees all students with real-time present/absent status, updated as QR scans come in |
| **Manual marking** | Faculty taps a student → WS message → server processes → broadcast → board updates instantly |
| **Board connection notification** | Faculty sees "SmartBoard Connected ✓" when the board joins the room |

### Separation from HTTP marking

The existing `POST /api/v1/faculty/attendance/manual` (HTTP) endpoint still exists and still works. The WebSocket marking path is **additive** — faculty can use either method:

| Method | Latency | Reliability | Use case |
|--------|---------|-------------|----------|
| **WS message** | ~50ms | Depends on WS connection | Live tapping during class |
| **HTTP POST** | ~200ms | Full HTTP reliability | When WS is disconnected or for offline queue |

Both methods use the same underlying `FacultyManualAttendanceService.mark_manual()` service and both broadcast the same `ATTENDANCE_MARKED` payload.

---

## 2. Architecture

```
                          ┌──────────────────────┐
                          │    Redis Pub/Sub      │
                          │  ws:room:session_{id} │
                          └──────────┬───────────┘
                                     │
                          ┌──────────┴───────────┐
                          │  ConnectionManager    │
                          │  (per-instance room)  │
                          └──────────┬───────────┘
                                     │
                    ┌────────────────┼────────────────┐
                    │                │                 │
             ┌──────┴──────┐  ┌──────┴──────┐  ┌──────┴──────┐
             │  SmartBoard  │  │   Faculty   │  │   Faculty   │
             │  (read-only) │  │   (WS mark) │  │  (HTTP mark)│
             └─────────────┘  └─────────────┘  └─────────────┘
                                               │
                                         broadcasts to room
```

Key architectural points:

- **One room, two roles**: Both board and faculty join `session_{session_id}`. The server differentiates them by the JWT `role` claim.
- **Redis backplane**: `ConnectionManager.broadcast_to_room()` publishes to Redis channel `ws:room:session_{id}`. All Cloud Run instances receive and forward to local connections. This solves the "WebSocket Island" problem.
- **Same broadcast, all clients**: Whether attendance comes from QR scan, faculty HTTP, or faculty WS — the same `ATTENDANCE_MARKED` event reaches every connection in the room.

---

## 3. Obtaining the WebSocket Token

### 3.1 Token generation at session start

When the faculty calls `POST /faculty/start_session`, the server now returns a `ws_token` alongside the OTP:

```json
POST /api/v1/faculty/start_session
Authorization: Bearer <faculty_login_jwt>
Content-Type: application/json

{ "slot_id": "mon_10am_aiml_a" }

→ Response:
{
  "otp": "483920",
  "expires_at": "2026-06-12T10:05:00Z",
  "current_time": "2026-06-12T10:00:00Z",
  "seconds_remaining": 300,
  "session_id": "a1b2c3",
  "ws_token": "eyJhbGciOiJIUzI1NiIs..."   // ← NEW
}
```

### 3.2 Token payload

```python
ws_token = create_access_token(
    data={
        "sub": current_user.id,          # Faculty ID
        "email": current_user.email,      # For audit trail
        "role": "faculty",                # Role identifies capabilities
        "session_id": result["session_id"],  # Bound to session
        "type": "faculty_ws_access",
    },
    expires_delta=timedelta(hours=4),
)
```

| Claim | Value | Purpose |
|-------|-------|---------|
| `sub` | Faculty ID | Identifies the faculty member for audit trails |
| `email` | Faculty email | Required by `FacultyManualAttendanceService.mark_manual()` |
| `role` | `"faculty"` | Server grants write permissions (mark_attendance) |
| `session_id` | Session ID | Must match URL path param `/ws/session/{session_id}` |
| `exp` | 4 hours from now | Token lives as long as the session |

### 3.3 Token re-use

The same `ws_token` can be used for the entire session. The faculty app should:
1. Store the `ws_token` from `start_session` response
2. Use it to connect (and reconnect) to the WebSocket
3. Re-obtain a token only if the session is restarted

---

## 4. Connection Flow

```
Faculty App                         Server (ws://host/ws/session/{session_id})
   │                                                                          │
   │  1. Connect with ?token=<ws_token>                                       │
   │═════════════════════════════════════════════════════════════════════════>│
   │                                                                          │
   │                             2. Decode JWT, validate:                     │
   │                                - session_id matches path param           │
   │                                - role == "faculty"                       │
   │                                - sub (faculty_id) present                │
   │                                - token not expired                       │
   │                                - signature valid                         │
   │                                                                          │
   │                             3. Accept WebSocket                          │
   │                             4. manager.connect(ws, "session_{id}")       │
   │                             5. Query AttendanceRepository:               │
   │                                get_session_attendance_list(session_id)   │
   │                             6. Resolve total_students from Redis HSET    │
   │                                session:{id}.expected_count               │
   │                                                                          │
   │  7. faculty_sync                                                         │
   │<══════════════════════════════════════════════════════════════════════════│
   │  {                                                                       │
   │    "type": "faculty_sync",                                               │
   │    "session_id": "a1b2c3",                                               │
   │    "total_present": 5,                                                   │
   │    "total_students": 60,                                                 │
   │    "present_students": [                                                 │
   │      {"student_id":"...","student_email":"...",                          │
   │       "student_name":"...","trust_score":100,"marked_by":"qr_scan"}      │
   │    ]                                                                     │
   │  }                                                                       │
   │                                                                          │
   │  8. Faculty populates live roster:                                       │
   │     - 60 enrolled                                                        │
   │     - 5 present (green indicator)                                        │
   │     - 55 absent (grey indicator)                                         │
```

### Implementation (`session_websocket.py`):

```python
@router.websocket("/ws/session/{session_id}")
async def session_websocket(websocket: WebSocket, session_id: str):
    token = websocket.query_params.get("token")

    if not token or not session_id:
        await websocket.accept()
        await websocket.close(code=1008)
        return

    try:
        payload = decode_token(token)
        role = payload.get("role")

        if role == "faculty":
            token_session_id = payload.get("session_id")
            faculty_id = payload.get("sub")
            if token_session_id != session_id or not faculty_id:
                await websocket.accept()
                await websocket.close(code=1008, reason="Token mismatch")
                return
        # ... (smartboard role handled separately)
    except Exception as e:
        await websocket.accept()
        await websocket.close(code=1008, reason=f"Auth failed: {str(e)}")
        return

    await websocket.accept()
    await manager.connect(websocket, f"session_{session_id}")
```

---

## 5. Authentication

### 5.1 JWT validation rules

| Check | Condition | Failure action |
|-------|-----------|---------------|
| Token present | `token` query param present | Close 1008 |
| JWT signature | `decode_token()` succeeds | Close 1008 |
| `role` | Must be `"faculty"` | Close 1008 |
| `sub` | Must be a non-empty faculty ID | Close 1008 |
| `session_id` | Must match URL path param | Close 1008 |

### 5.2 Token lifespan

The `ws_token` expires after 4 hours (configurable via `settings.BOARD_TOKEN_EXPIRY_HOURS`). If the token expires during a session, the server disconnects the WebSocket. The faculty app should:

1. Detect disconnection (WebSocket onClose event)
2. Check if the session is still active
3. If active: request a new token via `POST /faculty/session/refresh` or similar
4. Reconnect with the fresh token

---

## 6. Initial State Sync (faculty_sync)

### 6.1 Payload

On successful connection, the server sends a `faculty_sync` message with the current attendance snapshot:

```json
{
  "type": "faculty_sync",
  "session_id": "a1b2c3",
  "total_present": 5,
  "total_students": 60,
  "present_students": [
    {
      "student_id": "john.doe@university.edu",
      "student_email": "john.doe@university.edu",
      "student_name": "John Doe",
      "trust_score": 100,
      "marked_by": "qr_scan"
    }
  ]
}
```

### 6.2 Faculty app should NOT re-fetch the roster

The `faculty_sync` only includes students who are **already present**. It does **not** include absent students. Rationale:

- The faculty app already has the full roster from its earlier `/faculty/sync` endpoint (which returns schedule + cohorts + sections).
- Sending all 60 absent students would add latency and bandwidth for no benefit.
- The faculty app merges the present_students list into its locally-cached roster to determine which students are present vs. absent.

### 6.3 Merging strategy (faculty app)

```dart
// Pseudocode for faculty app
List<Student> allStudents = cachedRoster;  // from /faculty/sync
List<PresentStudent> presentStudents = facultySync.present_students;
Set<String> presentIds = presentStudents.map((s) => s.student_id).toSet();

for (var student in allStudents) {
  student.status = presentIds.contains(student.id) ? 'present' : 'absent';
  student.markedBy = presentStudents.firstWhere(
    (s) => s.student_id == student.id,
    orElse: () => null,
  )?.marked_by;
}
```

### 6.4 total_students resolution

Same as SmartBoard — reads from Redis session HSET `expected_count` field:

```python
total_students = 0
try:
    cached = await redis_client.hget(f"session:{session_id}", "expected_count")
    if cached:
        total_students = int(cached)
except Exception:
    pass
```

This is a ~1ms Redis read — zero database cost.

---

## 7. Marking Attendance via WebSocket

### 7.1 The `mark_attendance` message

Faculty sends:

```json
{
  "type": "mark_attendance",
  "student_id": "john.doe@university.edu"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `type` | string | Yes | Must be `"mark_attendance"` |
| `student_id` | string | Yes | Student identifier (email or UID) |

### 7.2 Server processing

The server processes the message through `FacultyManualAttendanceService.mark_manual()`:

```
Faculty WS                     Server                          PostgreSQL
   │                              │                               │
   │  {"type":"mark_attendance",   │                               │
   │   "student_id":"john..."}     │                               │
   │─────────────────────────────►│                               │
   │                              │  1. Extract faculty_id from   │
   │                              │     JWT sub claim             │
   │                              │  2. Extract faculty_email     │
   │                              │     from JWT email claim      │
   │                              │                               │
   │                              │  3. Verify session exists     │
   │                              │──────────────────────────────►│
   │                              │◄──────────────────────────────│
   │                              │                               │
   │                              │  4. Check for duplicates      │
   │                              │──────────────────────────────►│
   │                              │◄──────────────────────────────│
   │                              │                               │
   │                              │  5. Write attendance record   │
   │                              │     (marked_by="manual_faculty")│
   │                              │──────────────────────────────►│
   │                              │                               │
   │                              │  6. Write audit trail         │
   │                              │     to manual_faculty_audit/  │
   │                              │──────────────────────────────►│
   │                              │                               │
   │                              │  7. Broadcast ATTENDANCE_MARKED │
   │                              │     to room "session_{id}"    │
   │                              │──────┬────────────────────────│
   │                              │      │                        │
   │                              │      │                        │
   │  ack                         │      │                        │
   │◄─────────────────────────────│      │                        │
   │  {"type":"mark_attendance_ack",     │                        │
   │   "success":true,             │      │                        │
   │   "student_id":"john..."}     │      │                        │
   │                              │      │                        │
   │                              │      ▼                        │
   │                              │  SmartBoard receives          │
   │                              │  ATTENDANCE_MARKED            │
   │                              │  → seat turns green           │
```

### 7.3 Acknowledgment

The server always sends an acknowledgment:

**Success:**
```json
{
  "type": "mark_attendance_ack",
  "success": true,
  "student_id": "john.doe@university.edu",
  "data": {
    "id": "john.doe_sess123",
    "student_id": "john.doe@university.edu",
    "session_id": "a1b2c3",
    "status": "present",
    "marked_by": "manual_faculty"
  }
}
```

**Failure (e.g., duplicate):**
```json
{
  "type": "mark_attendance_ack",
  "success": false,
  "student_id": "john.doe@university.edu",
  "error": "Attendance already marked for this student in this session"
}
```

### 7.4 Error codes

| HTTP Status (in WS ack) | error_code | Meaning | App action |
|------------------------|------------|---------|------------|
| 404 | SESSION_NOT_FOUND | Session doesn't exist | Disconnect, go back to dashboard |
| 409 | DUPLICATE_ATTENDANCE | Student already present | Show "Already marked", update UI |
| 400 | MISSING_FIELDS | student_id not sent | Verify payload shape |
| 403 | (from service) | Session not owned by this faculty | Re-auth needed |

### 7.5 Code path

```python
# session_websocket.py — faculty mark_attendance handler

elif role == "faculty" and msg_type == "mark_attendance":
    student_id = message.get("student_id")
    if not student_id:
        await websocket.send_json({
            "type": "error",
            "error_code": "MISSING_STUDENT_ID",
            "message": "student_id is required",
        })
        continue

    try:
        service = FacultyManualAttendanceService()
        faculty_email = payload.get("email", faculty_id)
        result = await service.mark_manual(
            session_id=session_id,
            student_id=student_id,
            faculty_id=faculty_id,
            faculty_email=faculty_email,
        )
        await websocket.send_json({
            "type": "mark_attendance_ack",
            "success": True,
            "student_id": student_id,
            "data": result,
        })
    except Exception as e:
        logger.warning("Faculty mark failed for %s/%s: %s", session_id, student_id, e)
        await websocket.send_json({
            "type": "mark_attendance_ack",
            "success": False,
            "student_id": student_id,
            "error": str(e),
        })
```

---

## 8. Real-Time Broadcasts Received

The faculty phone receives all the same broadcasts as the SmartBoard. These keep the faculty UI in sync without polling.

### 8.1 ATTENDANCE_MARKED (from others)

When a student scans a QR code, the faculty phone receives the same broadcast:

```json
{
  "type": "ATTENDANCE_MARKED",
  "student_id": "john.doe@university.edu",
  "student_email": "john.doe@university.edu",
  "student_name": "John Doe",
  "status": "PRESENT",
  "trust_score": 100,
  "marked_by": "qr_scan",
  "recorded_at": "2026-06-12T10:30:00.123Z"
}
```

**Faculty app behavior:**
1. Find student in local roster by `student_email`
2. Update status indicator to green
3. Increment present count
4. Show subtle toast/notification: "John Doe marked present (QR)"

> **Note**: When the faculty themselves marks a student via WS, they receive `mark_attendance_ack` immediately. They also receive the `ATTENDANCE_MARKED` broadcast (echo). The app should deduplicate: if the ack was already processed, ignore the echo broadcast.

### 8.2 board_connected

Sent when the SmartBoard joins the room:

```json
{
  "type": "board_connected",
  "session_id": "a1b2c3",
  "timestamp": "2026-06-12T10:02:00.123Z"
}
```

**Faculty app behavior:**
- Show persistent banner: "SmartBoard Connected ✓"
- Enable QR monitoring status indicator
- This confirms the OTP was entered correctly and the session is live

### 8.3 session_activated

Sent when OTP verification completes (Phase 2):

```json
{
  "type": "session_activated",
  "session_id": "a1b2c3",
  "status": "active",
  "timestamp": "2026-06-12T10:02:00.123Z"
}
```

**Faculty app behavior:**
- Transition UI from "Waiting for Board..." to "Live Session" mode
- Enable manual marking UI

### 8.4 otp_failed

Sent when someone enters the wrong OTP:

```json
{
  "type": "otp_failed",
  "session_id": "a1b2c3",
  "attempt_count": 2,
  "retries_remaining": 3,
  "max_attempts": 5,
  "timestamp": "2026-06-12T10:02:30.123Z"
}
```

**Faculty app behavior:**
- Show warning: "Incorrect OTP entered on board (attempt 2/5)"
- Action: Tell the student to re-enter the OTP carefully

### 8.5 heartbeat

Server-side keep-alive (every 30s):

```json
{
  "type": "heartbeat",
  "ts": "2026-06-12T10:30:30.000Z"
}
```

Faculty app does not need to respond to heartbeats.

### 8.6 Duplicate detection

Since the faculty marks via WS (gets a direct ack) AND also receives the broadcast echo, implement deduplication:

```dart
// Deduplication strategy
Set<String> processedIds = {};

void onWsMessage(message) {
  if (message.type == 'mark_attendance_ack' && message.success) {
    processedIds.add(message.student_id);
    updateRoster(message.student_id, 'present');
  }

  if (message.type == 'ATTENDANCE_MARKED') {
    if (processedIds.contains(message.student_id)) {
      processedIds.remove(message.student_id);
      return;  // Skip echo — already processed via ack
    }
    updateRoster(message.student_id, 'present');
  }
}
```

---

## 9. Error Handling & Disconnection

### 9.1 Reconnection strategy

The faculty phone should implement WebSocket reconnection with exponential backoff:

```
Disconnect detected
  → Wait 1s → reconnect
  → Fail → Wait 2s → reconnect
  → Fail → Wait 4s → reconnect
  → Fail → Wait 8s → reconnect
  → Max cap at 30s intervals
```

### 9.2 Token expiry

If the server closes with "Auth failed: Token expired":

1. Check if session is still active
2. If active: obtain fresh `ws_token` from server
3. If inactive: return to session selection screen

### 9.3 Fallback to HTTP marking

If the WebSocket is disconnected and reconnection is in progress, faculty can still mark attendance via the HTTP endpoint:

```
POST /api/v1/faculty/attendance/manual
Authorization: Bearer <faculty_login_jwt>
{
  "session_id": "a1b2c3",
  "student_id": "john.doe@university.edu"
}
```

This endpoint broadcasts to the room, so when the WebSocket reconnects, the faculty app receives the full_state_sync with up-to-date data.

### 9.4 Server-side disconnect codes

| Reason | Cause | App action |
|--------|-------|------------|
| `Missing session_id or token` | Invalid URL | Check WS URL construction |
| `Token mismatch` | Bad JWT claims | Re-obtain ws_token |
| `Auth failed: ...` | Expired/invalid JWT | Re-obtain ws_token |
| `Invalid role` | JWT missing "faculty" role | Check start_session response |

---

## 10. Implementation Files

### New files:

| File | Purpose |
|------|---------|
| `app/api/v1/session_websocket.py` | **Unified WebSocket endpoint** — handles both SmartBoard and Faculty. Single event loop with role-based dispatch. |
| `docs/technical/FACULTY_WEBSOCKET_STREAM.md` | This document |

### Modified files:

| File | Change |
|------|--------|
| `app/schemas/faculty_schema.py:65` | Added `ws_token: str | None = None` to `OTPResponse` |
| `app/api/v1/faculty.py:285-303` | Start session now generates `ws_token` (JWT with `sub`, `email`, `role: "faculty"`, `session_id`) and returns it in response |
| `app/api/v1/board_websocket.py` | Removed Factor 2 (half-secret). Fixed `total_students`. Transitioned to legacy endpoint. |
| `app/services/auth/ignition_service.py:552` | Changed board `websocket_url` to point to `/ws/session/{session_id}` |
| `backend/main.py:248-249` | Registered `session_websocket.router` |

### Key code paths:

```python
# Faculty WS token generation
faculty.py:285-303 (create_access_token with role="faculty")

# Faculty connect → faculty_sync
session_websocket.py:126-139 (role == "faculty" initial sync)

# Faculty mark_attendance handler
session_websocket.py:148-181 (WS message → FacultyManualAttendanceService)

# Faculty event loop
session_websocket.py:140-183 (receive loop, handles ping + mark_attendance)

# JWT validation for faculty
session_websocket.py:44-53 (session_id match, sub presence)
```

---

## 11. Design Rationale

### 11.1 Why WS for marking instead of HTTP-only?

| Factor | WS | HTTP |
|--------|----|------|
| Latency | ~50ms (no HTTP overhead) | ~200ms (request/response cycle) |
| Real-time | Faculty sees board update instantly | Faculty needs separate WS for same speed |
| Simplicity | Single channel for reads + writes | Two channels (HTTP for writes, WS for reads) |

The faculty is **already connected** to the WS for real-time roster updates. Using the same connection for marking eliminates the need for a separate HTTP call, reduces latency, and ensures the faculty sees their own marking reflected on the board in the same frame as everyone else.

### 11.2 Why keep HTTP manual-mark endpoint?

The HTTP endpoint (`POST /faculty/manual-mark`) serves as the **reliable fallback**:
- Works even when WS is disconnected
- Full HTTP error semantics (retry, idempotency)
- Used by the offline sync queue (`/faculty/attendance/offline-sync`)
- Pre-existing clients continue to work unchanged

### 11.3 Why only present students in initial sync?

The initial `faculty_sync` sends only `present_students` (not the full roster). Rationale:

- The faculty app already has the roster from the `/faculty/sync` endpoint (called at app start or when entering the session screen).
- Sending all absent students would be wasteful — the app already knows they're absent unless told otherwise.
- The present_students list is typically small at session start (0-5 students), growing to maybe 50-60 at peak. Sending only the delta keeps the initial sync fast.

### 11.4 Why unified endpoint?

Both SmartBoard and Faculty join the same room (`session_{session_id}`). A single endpoint with role-based dispatch:

- Eliminates code duplication (both need JWT validation, room joining, etc.)
- Ensures both clients see exactly the same broadcasts
- Makes the architecture transparent: one room, two participant types
- Simplifies maintenance — changes to the broadcast system affect one file

---

## Appendix A: Message Catalog

### Faculty → Server:

| Type | Payload | Frequency | Description |
|------|---------|-----------|-------------|
| `ping` | `{}` | Optional | Keep-alive probe, server responds with `pong` |
| `mark_attendance` | `{"student_id":"..."}` | On faculty tap | Mark a student present |

### Server → Faculty:

| Type | Payload | Trigger | Description |
|------|---------|---------|-------------|
| `faculty_sync` | `{total_present, total_students, present_students}` | On connect | Initial state |
| `ATTENDANCE_MARKED` | `{student_id, student_email, status, ...}` | Any attendance source | Real-time seat update |
| `board_connected` | `{session_id, timestamp}` | Board joins room | SmartBoard is live |
| `session_activated` | `{session_id, status}` | OTP verified | Session went active |
| `otp_failed` | `{session_id, attempt_count, ...}` | Wrong OTP entered | Board typing error |
| `mark_attendance_ack` | `{success, student_id, data/error}` | Faculty sends mark | Acknowledgment |
| `heartbeat` | `{ts}` | Every 30s | Connection health |
| `pong` | `{}` | Faculty sends ping | Ping response |

---

## Appendix B: Full Sequence Diagram

```
Faculty App              start_session          Server                 SmartBoard
    │                         │                    │                       │
    │  POST /start_session    │                    │                       │
    │  {slot_id}              │                    │                       │
    │────────────────────────►│                    │                       │
    │                         │  IgnitionService   │                       │
    │                         │  .request_ignition │                       │
    │                         │────────────────────│                       │
    │  {otp, session_id,      │                    │                       │
    │   ws_token, expires_at}  │                    │                       │
    │◄────────────────────────│                    │                       │
    │                         │                    │                       │
    │  WS Connect             │                    │                       │
    │  /ws/session/{id}?      │                    │                       │
    │  token=ws_token          │                    │                       │
    │─────────────────────────────────────────────►│                       │
    │                         │                    │  JWT decode           │
    │                         │                    │  sub=faculty_id       │
    │                         │                    │  role="faculty"       │
    │                         │                    │  session_id match     │
    │  faculty_sync           │                    │                       │
    │◄─────────────────────────────────────────────│                       │
    │                         │                    │                       │
    │  (faculty sees          │                    │                       │
    │   roster, 0 present)    │                    │                       │
    │                         │                    │                       │
    │  ── Board later ──      │                    │                       │
    │                         │                    │                       │
    │  board_connected        │                    │                       │
    │◄─────────────────────────────────────────────│  (board WS joined)    │
    │                         │                    │                       │
    │  (faculty sees banner:  │                    │                       │
    │   "SmartBoard Ready ✓") │                    │                       │
    │                         │                    │                       │
    │  ── Faculty taps ──     │                    │                       │
    │                         │                    │                       │
    │  mark_attendance        │                    │                       │
    │  {student_id: "j.doe"}  │                    │                       │
    │─────────────────────────────────────────────►│                       │
    │                         │                    │  process via          │
    │                         │                    │  FacultyManualService │
    │  ack + broadcast        │                    │                       │
    │◄─────────────────────────────────────────────│                       │
    │                         │                    │──────────────────────►│
    │  ATTENDANCE_MARKED      │                    │  Board seat → green   │
    │◄─────────────────────────────────────────────│                       │
    │                         │                    │                       │
    │  ── Student QR ──       │                    │                       │
    │                         │                    │                       │
    │  ATTENDANCE_MARKED      │                    │                       │
    │◄─────────────────────────────────────────────│  (from scan service)  │
    │                         │                    │                       │
    │  (faculty sees live     │                    │  Board seat → green   │
    │   count go up)          │                    │                       │
```
