# SmartBoard Integration Contract v2.0 — Real-Time Operations

**For:** SmartBoard App Team (Flutter/Embedded)  
**Prerequisite:** Read v1.1 (`SMARTBOARD_INTEGRATION_CONTRACT.md`) — covers registration and provisioning.  
**Purpose:** This document defines the **real-time session lifecycle** — what happens after the board is registered and sitting on the idle screen.

---

## Table of Contents

1. [Board Lifecycle State Machine](#1-board-lifecycle-state-machine)
2. [Session Heartbeat (v2)](#2-session-heartbeat-v2)
3. [WebSocket Connection — Ticket Auth](#3-websocket-connection--ticket-auth)
4. [WebSocket Message Contracts](#4-websocket-message-contracts)
5. [QR Code Generation](#5-qr-code-generation)
6. [Session Lifecycle Events](#6-session-lifecycle-events)
7. [Reconnection Strategy](#7-reconnection-strategy)
8. [Error Handling](#8-error-handling)
9. [Full Sequence Diagram](#9-full-sequence-diagram)
10. [Checklist: SmartBoard Implementation](#10-checklist-smartboard-implementation)

---

## 1. Board Lifecycle State Machine

```
       ┌──────────┐
       │  IDLE    │ ◄──── Registration complete — no active session
       └────┬─────┘
            │ Faculty starts class
            ▼
       ┌──────────┐
       │ PRE-FLIGHT│ ◄── Session created, but QR not yet displayed
       └────┬─────┘
            │ Board receives half1 → derives full secret → shows QR
            ▼
       ┌──────────────┐
       │  ATTENDANCE  │ ◄── QR code displayed, students scanning
       └──────┬───────┘
              │ Teacher ends session │ auto-complete (100%)
              ▼
       ┌──────────┐
       │ SUMMARY  │ ◄── Show attendance count, then return to IDLE
       └────┬─────┘
            │ 30 seconds
            ▼
       ┌──────────┐
       │  IDLE    │
       └──────────┘
```

**State transitions are driven by server messages** (WebSocket + heartbeat), not local timers. The board never guesses the session state.

---

## 2. Session Heartbeat (v2)

> **Updated from v1.1:** The heartbeat now returns the **authoritative session context** from the server. This is the board's safety net — if WebSocket disconnects, the heartbeat tells you exactly what session is active.

### Endpoint

| | |
|---|---|
| **Method** | `POST` |
| **URL** | `/api/v1/board/heartbeat` |
| **Auth** | Firebase ID Token (`Authorization: Bearer <token>`) |
| **Interval** | Every 5 minutes (300 seconds) |

### Request

```json
{
  "boardId": "IASB-4208",
  "screenState": "idle",
  "uptimeSeconds": 3600,
  "appVersion": "2.1.0",
  "timestamp": "2026-05-22T10:00:00Z"
}
```

`screenState` must be one of: `"idle"`, `"pre_flight"`, `"attendance"`, `"summary"`.

### Response

```json
{
  "status": "ok",
  "server_time": "2026-05-22T10:15:30.123Z",
  "session": {
    "session_id": "sess_CS101_20260522",
    "status": "active"
  }
}
```

### Response Interpretation

| `session` | Meaning | Board Action |
|---|---|---|
| `{"session_id": "sess_...", "status": "active"}` | An active session exists for this board | If in IDLE → fetch half1 via OTP flow, enter PRE-FLIGHT |
| `{"session_id": "sess_...", "status": "completed"}` | Session just ended | If in ATTENDANCE → show SUMMARY for 30s → return IDLE |
| `null` | No active session | If in ATTENDANCE → session was force-ended server-side → return IDLE |

**Critical rule:** The heartbeat is the **source of truth** for session state. If heartbeat says `session: null` but your local state says `ATTENDANCE`, the server has ended the session. Trust the server, not local state.

---

## 3. WebSocket Connection — Ticket Auth

All real-time events (student scans, session end) arrive via WebSocket. You must **never** put a JWT in the WebSocket URL — Cloud Run logs capture URLs in plain text.

### Step 1: Obtain a Ticket (REST call, JWT in header)

```
POST /api/v1/websocket/ticket
Authorization: Bearer <Firebase ID Token>
```

**Response (200):**
```json
{
  "ticket": "tkt_a7b3c9f1e2d4...",
  "expires_in": 10
}
```

### Step 2: Open WebSocket with Ticket

```
wss://<host>/api/v1/websocket/session/{session_id}?ticket=tkt_a7b3c9f1e2d4...
```

**Security properties:**
- Ticket is **single-use** — consumed atomically via Redis `GETDEL`
- Ticket **expires in 10 seconds** — accounts for slow 3G but self-destructs if intercepted
- JWT never touches a URL — Cloud Run logs show only an expired opaque hex string

### Step 3: On Disconnect, Repeat

WebSockets drop. It's physics. When it happens:
1. Obtain a **new** ticket via `POST /api/v1/websocket/ticket`
2. Open a **new** WebSocket with the fresh ticket

Do **not** reuse tickets — they're consumed on first use.

---

## 4. WebSocket Message Contracts

### 4.1 `full_state_sync` — Sent on Every Connection

Sent automatically when the WebSocket opens. This is the **reconnection safety net**.

```json
{
  "type": "full_state_sync",
  "session_id": "sess_CS101_20260522",
  "total_present": 23,
  "present_students": [
    {
      "student_id": "stu_001",
      "student_name": "Alice",
      "status": "PRESENT",
      "recorded_at": "2026-05-22T10:15:30.123Z"
    },
    {
      "student_id": "stu_005",
      "student_name": "Bob",
      "status": "PRESENT",
      "recorded_at": "2026-05-22T10:15:31.456Z"
    }
  ],
  "message": "Connected and state synchronized"
}
```

**Board action:** Repaint ALL student rows to match this list. Any student in `present_students` gets a green background. Any student not in the list gets default (white/gray). This is **eventual consistency** — you don't need to track individual events, just apply the full state on every connect.

### 4.2 `ATTENDANCE_MARKED` — Sent on Every Scan

```json
{
  "type": "ATTENDANCE_MARKED",
  "student_id": "stu_042",
  "studentName": "Rahul K",
  "status": "PRESENT",
  "trust_score": 92,
  "recorded_at": "2026-05-22T10:15:30.123Z"
}
```

**Board action:** Find the row for `student_id` and turn it green. Optionally show a brief animation (checkmark, pulse). The `studentName` and `recorded_at` fields can be shown in a toast or recent-activity panel.

### 4.3 `session_ended` — Sent When Teacher Ends Session

```json
{
  "type": "session_ended",
  "session_id": "sess_CS101_20260522",
  "status": "completed",
  "timestamp": "2026-05-22T11:30:00Z"
}
```

`status` can be: `"completed"` (100% attendance auto-end), `"ended"` (teacher initiated), `"expired"` (time-based sweep).

**Board action:** Stop QR code display immediately. Show SUMMARY screen with attendance count. After 30 seconds, return to IDLE.

---

## 5. QR Code Generation

The board generates QR codes **locally** — the server never sends full QR tokens over the wire. This is the split-knowledge security model.

### Derivation

You receive `session_secret_half1` from the server during OTP verification. You know your own `hardware_id`. Derive the full secret:

```dart
// Dart — SmartBoard QR Code Generation
import 'dart:convert';
import 'dart:math';
import 'package:crypto/crypto.dart';

String deriveFullSecret(String half1, String hardwareId) {
  // half2 = HMAC-SHA256(hardwareId, half1).hex()[:16]
  final hmacSha256 = Hmac(sha256, utf8.encode(hardwareId));
  final half2 = hmSha256.convert(utf8.encode(half1)).toString().substring(0, 16);
  return half1 + half2;
}

String generateQrToken(String fullSecret) {
  // Token: "unix_timestamp|HMAC-SHA256(fullSecret, timestamp)"
  final timestamp = (DateTime.now().millisecondsSinceEpoch / 1000).floor().toString();
  final key = utf8.encode(fullSecret);
  final message = utf8.encode(timestamp);
  final sig = Hmac(sha256, key).convert(message).toString();
  return '$timestamp|$sig';
}
```

### Rotation

Generate a new QR token **every 5 seconds**. The server accepts tokens up to 15 seconds old. This means:
- At any moment, ~3 tokens are valid (current, 5s ago, 10s ago)
- A token older than 15s is rejected with `QR_EXPIRED`

```dart
// Timer.periodic(Duration(seconds: 5), () {
//   final token = generateQrToken(fullSecret);
//   qrController.data = token;
//   qrController.repaint();
// });
```

### QR Content

Encode the token as a **plain text string** in the QR code. No JSON wrapper, no special prefix. The student phone reads the QR code and sends the raw string to the server.

---

## 6. Session Lifecycle Events

### Session About to Start (PRE-FLIGHT)

The user taps "Start Class" on the faculty app. The board learns about it in two ways:

1. **OTP appears on screen:** The faculty app shows a 6-digit OTP. The faculty types it on the SmartBoard's physical keyboard (or enters it in the faculty app, which auto-sends it to the board — TBD by product).

2. **Board submits OTP:** `POST /api/v1/board/verify-otp`

**Request:**
```json
{
  "board_id": "IASB-4208",
  "otp": "483921"
}
```

**Response (200):**
```json
{
  "status": "success",
  "data": {
    "session_id": "sess_CS101_20260522",
    "session_secret_half1": "a1b2c3d4e5f6...",
    "server_timestamp_ms": 1716372000000,
    "course_name": "Data Structures",
    "faculty_name": "Dr. Bose",
    "roster_count": 60,
    "context_ids": {
      "faculty_id": "fac_dr_bose",
      "subject_id": "sub_CS101",
      "section_id": "sec_CSE_A",
      "classroom_id": "room_201"
    }
  }
}
```

**Board action:**
1. Store `session_id` and `session_secret_half1`
2. Connect WebSocket: get ticket → open `wss://.../session/{session_id}?ticket=...`
3. Receive `full_state_sync` (0 present — nobody scanned yet)
4. Derive full secret → start generating QR codes
5. Display QR code on screen
6. Transition to ATTENDANCE state

### Students Scanning (ATTENDANCE)

QR code is displayed. For each student scan:
- WebSocket delivers `ATTENDANCE_MARKED` → turn that row green
- No polling, no Firestore reads, no heartbeat dependency

### Session Ending

Teacher taps "End Session" on the faculty app. Two things happen:

1. **WebSocket** delivers `session_ended` → immediate reaction
2. **Next heartbeat** returns `session: null` → confirms the end

**Board action:**
1. Stop QR code display immediately
2. Transition to SUMMARY screen
3. Show attendance count (from the last `full_state_sync` / accumulated events)
4. After 30 seconds → return to IDLE

---

## 7. Reconnection Strategy

WebSockets drop. Wi-Fi blips. Containers restart. The board must recover gracefully.

### On Disconnect

```dart
// 1. Wait 1 second
await Future.delayed(Duration(seconds: 1));

// 2. Get new ticket
final response = await http.post(
  Uri.parse('$host/api/v1/websocket/ticket'),
  headers: {'Authorization': 'Bearer $firebaseIdToken'},
);
final ticket = response.body['ticket'];

// 3. Open new WebSocket
final ws = await WebSocket.connect(
  '$host/api/v1/websocket/session/$sessionId?ticket=$ticket',
);

// 4. Server sends full_state_sync — repaint everything
//    No need to replay missed events — the full state is the truth
```

### Exponential Backoff

| Attempt | Delay Before Reconnect |
|---|---|
| 1st | 1 second |
| 2nd | 2 seconds |
| 3rd | 4 seconds |
| 4th | 8 seconds |
| 5th+ | 15 seconds (cap) |

### Key Principle

**Never replay events. Never maintain a local event log.** The `full_state_sync` contains the complete truth. Just repaint.

---

## 8. Error Handling

### WebSocket Close Codes

| Code | Meaning | Board Action |
|---|---|---|
| 1008 | Invalid/expired ticket | Get new ticket → reconnect |
| 1008 | Unauthorized role | Check board's Firebase Auth session |
| 1000 | Normal close | Session ended — return to IDLE |

### HTTP Errors (Ticket Endpoint)

| Status | Meaning | Board Action |
|---|---|---|
| 401 | Firebase ID Token expired | Re-authenticate with Firebase Auth → get new ID token → retry |
| 401 | Invalid token | Board not registered → return to registration |

### Heartbeat Errors

| Response | Meaning | Board Action |
|---|---|---|
| `session: null` | No active session | Return to IDLE immediately |
| Heartbeat fails (network) | Transient | Retry with exponential backoff, keep current state |

---

## 9. Full Sequence Diagram

```
SmartBoard                          Server                         Students
    │                                 │                              │
    │  POST /board/heartbeat          │                              │
    │────────────────────────────────►│                              │
    │  {session: {id, status}}        │                              │
    │◄────────────────────────────────│                              │
    │                                 │                              │
    │  [IDLE — waiting for class]     │                              │
    │                                 │                              │
    │  POST /board/verify-otp         │                              │
    │  {otp: 483921}                  │                              │
    │────────────────────────────────►│                              │
    │  {session_secret_half1, ...}    │                              │
    │◄────────────────────────────────│                              │
    │                                 │                              │
    │  POST /websocket/ticket         │                              │
    │  Authorization: Bearer <JWT>    │                              │
    │────────────────────────────────►│                              │
    │  {ticket: "tkt_...", 10s}       │                              │
    │◄────────────────────────────────│                              │
    │                                 │                              │
    │  WS /session/{id}?ticket=tkt_.  │                              │
    │══════════════════════════════►  │                              │
    │  full_state_sync (0 present)    │                              │
    │◄══════════════════════════════  │                              │
    │                                 │                              │
    │  [ATTENDANCE — QR displayed]    │                              │
    │                                 │                              │
    │                                 │  Student scans QR ──────────►│
    │                                 │◄─────────────────────────────│
    │                                 │  process_scan()              │
    │                                 │  L1 cache absorbs herd       │
    │                                 │                              │
    │  ATTENDANCE_MARKED (stu_042) ◄══════════════════════════════   │
    │  [Row turns green]             │                              │
    │                                 │                              │
    │  ... 58 more scans ...          │                              │
    │                                 │                              │
    │  POST /board/heartbeat          │                              │
    │  {session: {id, active}}        │                              │
    │◄────────────────────────────────│                              │
    │                                 │                              │
    │  session_ended ◄════════════════│  Teacher ends session        │
    │  [SUMMARY screen for 30s]       │                              │
    │                                 │                              │
    │  POST /board/heartbeat          │                              │
    │  {session: null}                │                              │
    │◄────────────────────────────────│                              │
    │                                 │                              │
    │  [IDLE — ready for next class]  │                              │
```

---

## 10. Checklist: SmartBoard Implementation

### Registration (v1.1)
- [ ] Provisioning via admin CLI (server team handles)
- [ ] OTP entry screen
- [ ] Hardware spec collection (brand, model, serials, OS, etc.)
- [ ] Registration complete → `signInWithCustomToken()` → enter IDLE

### Heartbeat (v2.0)
- [ ] Send heartbeat every 5 minutes
- [ ] Parse `session` field from response
- [ ] Transition state based on `session` value
- [ ] On `session: null` → return to IDLE

### WebSocket
- [ ] Ticket acquisition: `POST /api/v1/websocket/ticket` with Firebase ID Token
- [ ] WebSocket open: `wss://.../session/{session_id}?ticket=...`
- [ ] Handle `full_state_sync` → repaint all student rows
- [ ] Handle `ATTENDANCE_MARKED` → turn student row green
- [ ] Handle `session_ended` → stop QR, show summary
- [ ] Reconnect on disconnect with exponential backoff
- [ ] Never put JWT in URL (always use ticket pattern)

### QR Code
- [ ] Derive full secret from `half1` + `hardware_id` using HMAC-SHA256
- [ ] Generate new QR token every 5 seconds
- [ ] QR content: plain text `"{timestamp}|{hmac}"`

### Session States
- [ ] IDLE: show clock/welcome screen, wait for OTP or heartbeat trigger
- [ ] PRE-FLIGHT: received half1, deriving secret, about to show QR
- [ ] ATTENDANCE: QR displayed, processing live WebSocket events
- [ ] SUMMARY: show attendance count, auto-return to IDLE after 30s

---

**Version:** 2.0  
**Date:** 2026-05-22  
**For:** SmartBoard App Team  
**Questions:** Reply to this document with `[SMARTBOARD_v2]` in subject line
