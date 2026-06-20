# SmartBoard ↔ Server Integration Contract v3

**Authors**: Server Team  
**Date**: 2026-06-11  
**Status**: Final  
**Supersedes**: v2 (`SMARTBOARD_INTEGRATION_CONTRACT_v2.md`)

---

## Table of Contents

1. [Terminology](#1-terminology)
2. [Architecture Overview](#2-architecture-overview)
3. [Roster Loading](#3-roster-loading)
4. [WebSocket Protocol](#4-websocket-protocol)
5. [The Grey → Green Transition](#5-the-grey--green-transition)
6. [Attendance Sources (All Trigger the Same Broadcast)](#6-attendance-sources-all-trigger-the-same-broadcast)
7. [Offline Sync Path](#7-offline-sync-path)
8. [Manual Faculty Marking (NEW)](#8-manual-faculty-marking-new)
9. [Corrections to v2 Document](#9-corrections-to-v2-document)
10. [Contract Summary](#10-contract-summary)

---

## 1. Terminology

| Term | Definition |
|---|---|
| `student_id` | The **server-internal identifier** for a student. In production this is the student's **email address** (lowercased, trimmed). The servers stores Firestore documents keyed by email. |
| `student_email` | The resolved email address of a student. This is what the board **MUST** use as its seat-map key. |
| `student_name` | Display name of the student (snake_case). |
| `marked_by` | Origination method: `"qr_scan"` (default), `"manual_faculty"` (faculty tap-to-mark), `"smartboard_rfid"`, etc. |
| Seat index | Integer grid position (0, 1, 2, …) mapped from `student_email`. |

---

## 2. Architecture Overview

There are exactly **three** paths that produce an `ATTENDANCE_MARKED` event. They all converge on the same WebSocket broadcast:

```
┌────────────────────────────────────────────────────────────┐
│                    PRODUCERS                              │
│                                                            │
│  ┌──────────────────┐  ┌──────────────┐  ┌──────────────┐ │
│  │ QR Scan (phone)  │  │ Board RFID   │  │ Faculty Tap  │ │
│  │ POST /v2/attenda │  │ (SmartBoard  │  │ POST /v1/fac │ │
│  │ nce/scan         │  │  hardware)   │  │ ulty/attend  │ │
│  └────────┬─────────┘  └──────┬───────┘  │ ance/manual  │ │
│           │                   │          └──────┬───────┘ │
│           └───────────┬───────┘                 │         │
│                       │                         │         │
│                       ▼                         ▼         │
│              ┌──────────────────────┐                      │
│              │   AttendanceService  │                      │
│              │   .record_attendance │                      │
│              └──────────┬───────────┘                      │
│                         │                                  │
│                         ▼                                  │
│              ┌──────────────────────┐                      │
│              │  1. Write to        │                      │
│              │    student_attendance│                      │
│              │  2. Write audit     │                      │
│              │    (if manual)      │                      │
│              │  3. Broadcast WS    │                      │
│              └──────────────────────┘                      │
└────────────────────────────────────────────────────────────┘
                            │
                            ▼
              ┌──────────────────────┐
              │   WebSocket Room     │
              │   "session_{sid}"    │
              └──────────────────────┘
                     │         │
                     ▼         ▼
             ┌──────────┐ ┌──────────┐
             │SmartBoard│ │Faculty   │
             │seat:GRN │ │app:live  │
             └──────────┘ └──────────┘
```

### Key Principle

> **The SmartBoard is agnostic to how attendance was recorded.**  
> Every source (QR, RFID, faculty manual) emits the identical `ATTENDANCE_MARKED` WebSocket event. The board's only job is to receive the event, look up the `student_email` in its seat map, and paint that seat green.

---

## 3. Roster Loading

### 3.1 Endpoint

```
GET /api/v1/student/section/{sectionId}
Authorization: Bearer <board_jwt>
```

The board MUST use its own JWT (obtained at session initiation) for roster loading.

### 3.2 Response Format

```json
{
  "students": [
    {
      "roll_number": "2021CSB1101",
      "name": "John Doe",
      "email": "john.doe@university.edu",
      "section_id": "CS-A-2021"
    }
  ]
}
```

### 3.3 Seat Index Map Construction (Board Side)

```dart
final students = response['students'];
for (int i = 0; i < students.length; i++) {
  _emailToSeatIndex[students[i]['email'].trim().toLowerCase()] = i;
}
```

**CRITICAL**: The map key MUST be **email** (lowercased, trimmed). The server guarantees that every `ATTENDANCE_MARKED` event includes a `student_email` field that matches this key exactly. The board SHOULD use `student_email` from the event, NOT `student_id`.

### 3.4 Fallback Behavior

If the roster fetch fails, the board:
1. Shows placeholder seats with generated codes (01, 02, … 0A, 1A, …)
2. These placeholder seats have `email = ''` and CANNOT turn green
3. The board SHOULD retry the roster fetch every 10 seconds until it succeeds

---

## 4. WebSocket Protocol

### 4.1 Connection (Ticket-based auth)

**Step 1** — Exchange JWT for a single-use ticket (avoids JWT leakage in URLs/logs):

```
POST /api/v1/websocket/ticket
Authorization: Bearer <jwt>
→ {"ticket": "tkt_8f92a...", "expires_in": 10}
```

**Step 2** — Connect with the ticket:

```
ws://<host>/api/v1/websocket/session/{sessionId}?ticket=tkt_8f92a...
```

The server consumes the ticket (deleted on first use), authenticates, and subscribes the board to room `session_{sessionId}`. The ticket is valid for 10 seconds.

> **Note**: The legacy `/api/v1/ws/board?session_id=...&token=...` endpoint (`board_websocket.py`) is deprecated and will be removed. Use the ticket-based endpoint above.

### 4.2 Message: `full_state_sync` (on connect)

Sent to the board immediately after WebSocket connect. Includes the complete current state:

```json
{
  "type": "full_state_sync",
  "session_id": "abc123",
  "total_present": 5,
  "total_students": 60,
  "present_students": [
    {
      "student_id": "john.doe@university.edu",
      "student_email": "john.doe@university.edu",
      "student_name": "John Doe",
      "status": "PRESENT",
      "recorded_at": "2026-06-11T10:30:00Z"
    }
  ]
}
```

**Board handler** (`attendance_screen.dart:124`):

```dart
for (final student in message['present_students']) {
  final email = (student['student_email'] ?? student['student_id']).toString().trim().toLowerCase();
  final index = _emailToSeatIndex[email];
  if (index != null) _presentSeatIndices.add(index);
}
```

The board MUST check `student_email` first, then fall back to `student_id` for backward compatibility.

### 4.3 Message: `ATTENDANCE_MARKED` (real-time)

```json
{
  "type": "ATTENDANCE_MARKED",
  "student_id": "john.doe@university.edu",
  "student_email": "john.doe@university.edu",
  "student_name": "John Doe",
  "status": "PRESENT",
  "trust_score": 100,
  "marked_by": "qr_scan",
  "recorded_at": "2026-06-11T10:30:00Z"
}
```

| Field | Type | Always Present | Description |
|---|---|---|---|
| `type` | string | ✓ | Always `"ATTENDANCE_MARKED"` |
| `student_id` | string | ✓ | Server-internal identifier (email or roll number). **DEPRECATED** for seat lookup. |
| `student_email` | string | ✓ | **Resolved email.** Use this for seat-map lookup. |
| `student_name` | string | ✓ | Display name. |
| `status` | string | ✓ | `"PRESENT"`, `"PENDING_AUDIT"`, or `"SUSPICIOUS"` |
| `trust_score` | int | ✓ | 0–100 |
| `marked_by` | string | ✓ | `"qr_scan"`, `"manual_faculty"`, or `"smartboard_rfid"` |
| `recorded_at` | string | ✓ | ISO 8601 UTC |

**Board handler**:

```dart
_wsAttendanceSubscription = _wsService.onAttendanceMarked.listen((event) {
  final email = (event.studentEmail ?? event.studentId).toString().trim().toLowerCase();
  final index = _emailToSeatIndex[email];
  if (index != null) {
    _presentSeatIndices.add(index);
    _presentCount++;
  } else {
    // Log the miss so we can diagnose mismatches
    Logger.warn('Seat not found for email=$email');
  }
});
```

### 4.4 Message: `session_ended`

```json
{
  "type": "session_ended",
  "session_id": "abc123",
  "status": "ended",
  "timestamp": "2026-06-11T11:30:00Z"
}
```

---

## 5. The Grey → Green Transition

### 5.1 Seat State Machine

```
         ┌─────────────────────────────────────┐
         │                                     │
         ▼                                     │
   ┌──────────┐   ATTENDANCE_MARKED    ┌────────────┐
   │  GREY    │ ──────────────────────► │  GREEN     │
   │ #F1F5F9  │                        │ #F1F9E6    │
   │ (Absent) │                        │ (Present)  │
   └──────────┘                        └────────────┘
                                              │
                                    session_ended
                                              │
                                              ▼
                                         ┌────────┐
                                         │ ENDED  │
                                         └────────┘
```

### 5.2 Styles (Unchanged from v2)

| State | Background | Border | Label Color |
|---|---|---|---|
| Grey | `#F1F5F9` | `#E2E8F0` 1.5px | `#94A3B8` |
| Green | `#F1F9E6` | `#7AC94A` 2px | `#1A2E05` |

---

## 6. Attendance Sources (All Trigger the Same Broadcast)

### 6.1 QR Scan (Phone)

```
POST /api/v2/attendance/scan
{
  "student_id": "john.doe@university.edu",     ← MUST be email
  "session_id": "abc123",
  "qr_payload": "IATT:...",
  "gps_latitude": 17.3850,
  "gps_longitude": 78.4867,
  "device_fingerprint": "sha256$abc...",
  ...
}
```

**Server broadcasts**: `ATTENDANCE_MARKED` with `marked_by: "qr_scan"`

### 6.2 SmartBoard RFID / NFC

```
POST /api/v1/board/live-scan
{
  "student_id": "john.doe@university.edu",     ← MUST be email
  "session_id": "abc123",
  "room_id": "room_101",
  "entry_type": "RFID",
  "board_id": "sb_001"
}
```

**Server broadcasts**: `ATTENDANCE_MARKED` with `marked_by: "smartboard_rfid"`

### 6.3 Faculty Manual Tap-to-Mark (NEW)

```
POST /api/v1/faculty/attendance/manual
{
  "session_id": "abc123",
  "student_id": "john.doe@university.edu",     ← MUST be email
  "notes": "Student was present but phone battery died"
}
Authorization: Bearer <faculty_jwt>
```

**Server broadcasts**: `ATTENDANCE_MARKED` with `marked_by: "manual_faculty"`

The SmartBoard sees the **exact same** `ATTENDANCE_MARKED` event. The seat turns green identically to a QR scan.

---

## 7. Offline Sync Path

### 7.1 Endpoint

```
POST /api/v1/session/sync/vault
{
  "queued_scans": [
    {
      "student_id": "john.doe@university.edu",
      "session_id": "abc123",
      "qr_token": "1718000000000|a1b2c3d4...",
      "timestamp": "2026-06-11T10:30:00Z"
    }
  ]
}
```

The field is `queued_scans` (matches the board's existing `sync_manager.dart` implementation).

### 7.2 Behavior

When the board comes back online and flushes its vault:

1. Server calls `AttendanceService.mark_attendance()` for each queued record
2. This invokes the full validation path (TOTP check, trust engine)
3. If valid, `record_attendance()` writes to `student_attendance` and **broadcasts WebSocket**
4. The board (now reconnected) receives `ATTENDANCE_MARKED` and turns seats green

**Correction to v2**: Offline sync **DOES** broadcast WebSocket and **DOES** turn seats green. If the board team observed otherwise, it was likely due to:
- Expired QR tokens failing validation (the 1-hour offline window)
- API contract mismatch (`queued_scans` vs `records`)

---

## 8. Manual Faculty Marking (NEW)

### 8.1 Motivation

When a student's phone battery dies or their QR scan fails, the faculty can tap the student's name on their phone to mark them present manually.

### 8.2 Endpoint

```
POST /api/v1/faculty/attendance/manual
Content-Type: application/json
Authorization: Bearer <faculty_jwt>

{
  "session_id": "abc123",
  "student_id": "john.doe@university.edu",
  "notes": "Phone battery died — student was physically present"
}
```

### 8.3 Server Behavior

1. Verifies session ownership (faculty can only mark for their own sessions)
2. Checks for duplicates (409 if already marked)
3. Writes attendance record with `marked_by: "manual_faculty"` and `trust_flags: ["MANUAL_FACULTY"]`
4. Writes permanent audit record to `manual_faculty_audit` collection
5. **Broadcasts `ATTENDANCE_MARKED` via WebSocket** — seat turns GREEN

### 8.4 Audit Trail

```
Firestore collection: manual_faculty_audit/{manual_{student_id}_{session_id}}
{
  "audit_id": "manual_john.doe@university.edu_abc123",
  "student_id": "john.doe@university.edu",
  "session_id": "abc123",
  "faculty_id": "faculty@university.edu",
  "faculty_email": "faculty@university.edu",
  "marked_at": SERVER_TIMESTAMP,
  "marked_at_iso": "2026-06-11T10:30:00Z",
  "notes": "Phone battery died",
  "method": "manual_faculty"
}
```

Read via:

```
GET /api/v1/faculty/attendance/manual/{session_id}/log
```

### 8.5 Seat Transition

The board does nothing special. It receives the same `ATTENDANCE_MARKED` payload and turns the seat green. The `marked_by` field is informational only — the board should NOT use it to change behavior.

```
QR Scan:     marked_by: "qr_scan"         → seat turns GREEN
Board RFID:  marked_by: "smartboard_rfid" → seat turns GREEN  
Faculty Tap: marked_by: "manual_faculty"  → seat turns GREEN
```

**All three paths are identical from the board's perspective.**

---

## 9. Corrections to v2 Document

### 9.1 WebSocket Room Name Mismatch (BUG FIXED)

| What v2 said | What was happening | Fix |
|---|---|---|
| Board connects to `session_id` | Board joined room `session_id` (bare) | **Fixed**: Board now joins room `session_{session_id}` |
| Broadcasts go to `session_{session_id}` | All broadcasters use `session_{session_id}` | Already correct |
| **Result** | Board never received any events because it was in the wrong room | **CRITICAL BUG — NOW FIXED** |

### 9.2 Endpoint Names

| v2 Reference | Actual Server Endpoint |
|---|---|
| ~~`POST /session/attendance/record-live`~~ | ~~`POST /api/v2/attendance/scan`~~ |
| `GET /students?section_id=...` | `GET /api/v1/student/section/{sectionId}` |
| `POST /sync/vault` | `POST /api/v1/session/sync/vault` |

### 9.3 Offline Sync Field Name

| v2 Says | Actual |
|---|---|
| `records` | `queued_scans` |

### 9.4 `full_state_sync` Missing `present_students` (FIXED)

v2's `full_state_sync` only sent `total_present`. The board couldn't reconstruct which seats were green on reconnect. **Fixed**: now includes `present_students` array.

### 9.5 `student_id` Normalization (NEW)

The server now ensures every `ATTENDANCE_MARKED` and `full_state_sync` event includes `student_email` — the resolved email address used as the board's seat-map key. This eliminates the "seat stays grey forever" bug regardless of what the phone sends.

### 9.6 CamelCase Consistency

| Message Type | Field | Standard |
|---|---|---|
| `full_state_sync` | `student_name` | snake_case |
| `full_state_sync` | `student_email` | snake_case |
| `ATTENDANCE_MARKED` | `student_name` | snake_case |
| `ATTENDANCE_MARKED` | `student_email` | snake_case |
| `ATTENDANCE_MARKED` | `marked_by` | snake_case |

The board should read `student_email` and `student_name` (snake_case). For backward compatibility, the board MAY also check for camelCase variants.

---

## 10. Contract Summary

### 10.1 The Server Guarantees

1. **Every `ATTENDANCE_MARKED` includes `student_email`** — the exact value the board's seat map is keyed by. Never null.
2. **`full_state_sync` on connect includes the full `present_students` array** — the board can reconstruct its full green state on reconnect.
3. **All three attendance sources (QR, RFID, faculty manual) produce the identical `ATTENDANCE_MARKED` event** — the board treats them all the same.
4. **WebSocket broadcasts go to room `session_{session_id}`** — the board MUST connect to this room.
5. **Offline vault sync broadcasts WebSocket events** — seats turn green after the vault flush.

### 10.2 The Board Must Guarantee

1. **Connect to room `session_{session_id}`** via `/api/v1/ws/board`.
2. **Key the seat map by `email`** (lowercased, trimmed).
3. **Read `student_email` from `ATTENDANCE_MARKED` events** for seat lookup.
4. **Apply `full_state_sync` on connect** — iterate `present_students` and mark each seat.
5. **Log seat-lookup misses** — if `student_email` from an event doesn't match any seat, log it for debugging.
6. **Send `student_id` as email** in all scan/submit requests to the server.
