# SmartBoard WebSocket Stream — Real-Time Seat Grid

**Audience**: SmartBoard Application Team (React Native / Embedded)  
**Author**: Server Team  
**Date**: 2026-06-12  
**Status**: Ready for implementation (v4.0)

---

## Table of Contents

1. [Overview](#1-overview)
2. [Architecture](#2-architecture)
3. [Connection Flow](#3-connection-flow)
4. [Authentication](#4-authentication)
5. [Initial State Sync](#5-initial-state-sync)
6. [Real-Time Broadcasts](#6-real-time-broadcasts)
7. [Read-Only Protocol](#7-read-only-protocol)
8. [Error Handling & Disconnection](#8-error-handling--disconnection)
9. [Implementation Files](#9-implementation-files)
10. [Design Rationale](#10-design-rationale)

---

## 1. Overview

The SmartBoard connects to a WebSocket stream to receive real-time attendance updates, but the server state is authoritative. The board must first hydrate from `GET /api/v1/session/current-state` on boot, reconnect, or resume, then use the WebSocket as a fast update channel. The connection is **read-only** — the board never sends attendance data over the WebSocket. All attendance marking happens through HTTP (QR scans, NFC taps) or via the faculty phone's WebSocket messages; the board simply watches the room and updates its seat grid.

**Key design decisions:**

| Decision | Rationale |
|----------|-----------|
| **Single-factor JWT auth** | The board receives the `access_token` at OTP-verify time. The JWT is bound to `session_id` (`sub` claim), short-lived (4h), and the WS is read-only — no write surface to exploit. The previous two-factor scheme (half-secret verify) was an over-correction for a read-only channel. |
| **Unified room** | Both SmartBoard and Faculty join `session_{session_id}` room. Same broadcasts reach both. No need for separate rooms or bridging logic. |
| **JWT in URL param** | The token is passed as `?token=` query param. This is standard for WebSocket auth. The JWT is short-lived and tied to a specific session. |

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
             │  (read-only) │  │  (read-write)│  │  (HTTP mark)│
             └─────────────┘  └─────────────┘  └─────────────┘
```

The `ConnectionManager` (defined in `app/services/system/websocket_manager.py`) uses a Redis pub/sub backplane for cross-instance broadcast. When any Cloud Run instance publishes to `ws:room:session_{id}`, all instances with local connections in that room receive the message.

---

## 3. Connection Flow

```
SmartBoard                          Server (ws://host/ws/session/{session_id})
   │                                                                           │
   │  1. Connect with ?token=<jwt>                                             │
   │══════════════════════════════════════════════════════════════════════════>│
   │                                                                           │
   │                             2. Decode JWT, validate:                      │
   │                                - sub == session_id                        │
   │                                - role == "smartboard"                     │
   │                                - token not expired                        │
   │                                - signature valid                          │
   │                                                                           │
   │                             3. Accept WebSocket                           │
   │                             4. manager.connect(ws, "session_{session_id}")│
  │                             5. Hydrate current server state via          │
  │                                GET /api/v1/session/current-state         │
  │                             6. Query AttendanceRepository:                │
  │                                get_session_attendance_list(session_id)    │
  │                             7. Resolve total_students from Redis HSET     │
   │                                session:{session_id}.expected_count        │
   │                                                                           │
   │  7. full_state_sync                                                       │
   │<═══════════════════════════════════════════════════════════════════════════│
   │  {                                                                        │
   │    "type": "full_state_sync",                                             │
   │    "session_id": "a1b2c3",                                                │
   │    "total_present": 5,                                                    │
   │    "total_students": 60,                                                  │
   │    "present_students": [                                                  │
   │      {"student_id":"...","student_email":"...","student_name":"...",      │
   │       "trust_score":100,"marked_by":"qr_scan"}                            │
   │    ]                                                                      │
   │  }                                                                        │
   │                                                                           │
   │  8. Board populates seat grid:                                            │
   │     - 60 seats total                                                      │
   │     - 5 GREEN (already present)                                           │
   │     - 55 GREY (absent)                                                    │
```

### Implementation (`session_websocket.py`):

```python
@router.websocket("/ws/session/{session_id}")
async def session_websocket(websocket: WebSocket, session_id: str):
    token = websocket.query_params.get("token")

    # Validate presence
    if not token or not session_id:
        await websocket.accept()
        await websocket.close(code=1008)
        return

    # Decode JWT
    try:
        payload = decode_token(token)
        role = payload.get("role")

        if role == "smartboard":
            if payload.get("sub") != session_id:
                await websocket.accept()
                await websocket.close(code=1008, reason="Token mismatch")
                return
        # ... (faculty role handled separately)
    except Exception as e:
        await websocket.accept()
        await websocket.close(code=1008, reason=f"Auth failed: {str(e)}")
        return

    await websocket.accept()
    await manager.connect(websocket, f"session_{session_id}")
```

---

## 4. Authentication

### 4.1 JWT Token

The `access_token` is generated by `IgnitionService.activate_session()` at OTP-verify time:

```python
access_token = create_access_token(
    data={
        "sub": session_id,          # Bound to session
        "role": "smartboard",       # Identifies as board
        "room_id": classroom_id,    # Audit context
        "type": "smartboard_access",
    },
    expires_delta=timedelta(hours=BOARD_TOKEN_EXPIRY_HOURS),  # Default: 4h
)
```

The token is returned in the `/board/session/initiate` response:

```json
{
  "status": "success",
  "session_id": "a1b2c3",
  "session_secret_half1": "abc123...",       // For QR HMAC only
  "access_token": "eyJhbGciOiJIUzI1NiIs...",  // WebSocket auth
  "websocket_url": "ws://host/ws/session/a1b2c3?token=eyJhbGci...",
  "websocket_protocol": "v4.0"
}
```

### 4.2 Board obtains the token

The board calls `POST /board/session/initiate` with the OTP that the faculty typed in.

```json
POST /api/v1/board/session/initiate
X-Board-ID: board_abc123
Content-Type: application/json

{ "otp": "483920" }

→ Response:
{
  "status": "success",
  "session_id": "a1b2c3",
  "session_secret_half1": "...",   // For QR
  "access_token": "...",            // For WS
  "websocket_url": "ws://host/ws/session/a1b2c3?token=...",
  "course_name": "Machine Learning",
  "faculty_name": "Dr. Smith",
  "roster_count": 60,
  "context_ids": { "faculty_id": "...", "subject_id": "...", ... }
}
```

### 4.3 Token validation on WS connect

The server validates:

| Check | Condition | Failure action |
|-------|-----------|---------------|
| Token present | `token` query param not empty | Close 1008 |
| JWT signature | `decode_token()` succeeds | Close 1008 |
| `role` | Must be `"smartboard"` | Close 1008 |
| `sub` | Must equal `session_id` path param | Close 1008 |

---

## 5. Initial State Sync

### 5.1 What is `full_state_sync`?

After hydration and successful connection, the server sends a single `full_state_sync` message. This is the board's seat-grid seed data — it tells the seat grid which students are already present so the UI starts in the correct state. It does not replace the current-state API.

### 5.2 total_students resolution

`total_students` is critical — it determines the number of seats in the grid. Previously, this was **bugged** (set to `len(present_students)`, always showing 100% attendance).

The fix reads from Redis session HSET (fast path, zero Firestore reads):

```python
total_students = 0
try:
    from app.core.redis import redis_client
    if redis_client:
        cached = await redis_client.hget(f"session:{session_id}", "expected_count")
        if cached:
            total_students = int(cached)
except Exception:
    pass  # falls back to 0, board handles gracefully
```

The `expected_count` field is populated by `IgnitionService._hydrate_thundering_bird()` during session creation. It comes from the section's roster count.

If Redis is unavailable, `total_students` defaults to `0`. The SmartBoard should handle `total_students == 0` gracefully (e.g., show "Loading..." or a minimal grid).

### 5.3 Present students resolution

Present students are fetched from Firestore `student_attendance` collection, filtered to `status == "present"`. Each record includes `student_email` (resolved via `resolve_student_email()`) — this is the **primary key** the board uses for its seat map.

### 5.4 Payload shape

```json
{
  "type": "full_state_sync",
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

---

## 6. Real-Time Broadcasts

After hydration and the initial seed sync, the board receives broadcast messages. These are pushed by the server whenever an attendance event occurs from any source.

### 6.1 ATTENDANCE_MARKED

The primary broadcast — a student was marked present.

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

**SmartBoard seat grid behavior:**
1. Find the seat with `student_email == message.student_email`
2. If found: transition seat GREY → GREEN
3. If not found: log warning (student not in roster)
4. Update `total_present` counter

**Sources that produce ATTENDANCE_MARKED:**

| Source | File | marked_by |
|--------|------|-----------|
| Student QR scan | `student_scan_service.py:1034` | `"qr_scan"` |
| Faculty manual tap (HTTP) | `faculty_manual_service.py:112` | `"manual_faculty"` |
| Faculty manual tap (WS) | `session_websocket.py` (via `faculty_manual_service.py`) | `"manual_faculty"` |

### 6.2 board_connected

Broadcast when the SmartBoard connects to the WebSocket (consumed by faculty, ignored by board):

```json
{
  "type": "board_connected",
  "session_id": "a1b2c3",
  "timestamp": "2026-06-12T10:30:00.123Z"
}
```

### 6.3 session_activated

Broadcast when OTP is verified (Phase 2 complete):

```json
{
  "type": "session_activated",
  "session_id": "a1b2c3",
  "status": "active",
  "timestamp": "2026-06-12T10:30:00.123Z"
}
```

### 6.4 heartbeat

Periodic keep-alive (every 30s):

```json
{
  "type": "heartbeat",
  "ts": "2026-06-12T10:30:30.000Z"
}
```

The board does NOT need to respond to heartbeats. They are used server-side to detect ghost connections.

### 6.5 Board-side ping

The board sends `{"type": "ping"}` to keep the connection alive and receive `{"type": "pong"}`. This is optional — the server heartbeat is sufficient for most cases.

---

## 7. Read-Only Protocol

The SmartBoard **must not** send any attendance-related messages over the WebSocket. The endpoint enforces this: non-ping messages from a `smartboard` role client are silently ignored (logged at DEBUG level). If WebSocket delivery is delayed or lost, the board must recover from `GET /api/v1/session/current-state` and render the same server state.

**Messages the board may send:**

| Message Type | Direction | Purpose |
|-------------|-----------|---------|
| `{"type": "ping"}` | Board → Server | Keep-alive probe |
| `{"type": "pong"}` | (not needed) | Server sends pings in heartbeat |

**Messages the board will receive:**

| Message Type | Direction | Purpose |
|-------------|-----------|---------|
| `full_state_sync` | Server → Board | Initial seat grid state after hydration |
| `ATTENDANCE_MARKED` | Server → Board | Seat grey→green transition |
| `heartbeat` | Server → Board | Connection health check |
| `session_activated` | Server → Board | Session status change |
| `pong` | Server → Board | Ping response |

---

## 8. Error Handling & Disconnection

### 8.1 Connection failure

If the WebSocket connection fails (network blip, server restart), the board should:

1. **Exponential backoff reconnection**: 1s → 2s → 4s → 8s → max 30s
2. **Use the same `access_token`** — it's valid for 4 hours
3. **On reconnect**: call `GET /api/v1/session/current-state` first, then receive a fresh `full_state_sync` if the WebSocket is available

### 8.2 Server-side disconnect

The server may close the WebSocket with code `1008` and a reason:

| Reason | Cause | Board Action |
|--------|-------|-------------|
| `Missing session_id or token` | Invalid URL params | Re-check URL construction |
| `Token mismatch` | JWT `sub` ≠ session_id | Re-obtain token via OTP-verify |
| `Auth failed: ...` | JWT expired or invalid | Re-obtain token via OTP-verify |
| `Invalid role` | JWT role is not "smartboard" | Check JWT claims |

### 8.3 Dead connection detection

The server runs a 30-second heartbeat cycle. If the board's WebSocket is unreachable, the server removes it from the room. The board will discover this when its own ping times out or on the next send attempt.

---

## 9. Implementation Files

### New files:

| File | Purpose |
|------|---------|
| `app/api/v1/session_websocket.py` | **Unified WebSocket endpoint** — handles both SmartBoard and Faculty connections. Single router with role-based message routing. |
| `docs/technical/SMARTBOARD_WEBSOCKET_STREAM.md` | This document |

### Modified files:

| File | Change |
|------|--------|
| `app/api/v1/board_websocket.py` | Removed Factor 2 (half-secret verify). Fixed `total_students` to read from Redis HSET. Changed docstring to "legacy — prefer /ws/session/{session_id}". |
| `app/services/auth/ignition_service.py:552` | Changed `websocket_url` from `/ws/board?session_id={id}&token={jwt}` to `/ws/session/{session_id}?token={jwt}` |
| `backend/main.py:248-249` | Registered new `session_websocket.router` |

### Key code paths:

```python
# SmartBoard hydrate → connect → full_state_sync
session_websocket.py:103-125 (role == "smartboard" branch)

# SmartBoard event loop (read-only)
session_websocket.py:140-165 (receive loop, ignores non-ping)

# JWT validation
session_websocket.py:38-61 (role check, sub check)

# total_students resolution
session_websocket.py:108-116 (Redis hget "expected_count")

# Access token generation
ignition_service.py:543-552 (create_access_token with role="smartboard")
```

---

## 10. Design Rationale

### 10.1 Why single-factor auth?

The original design had two-factor auth:
1. JWT bearer token (URL param)
2. session_secret proof (first WS message)

This was removed because:
- The half-secret (`session_secret_half1`) is exclusively for QR HMAC generation — it has no business in the WebSocket channel.
- The JWT is already a strong credential: signed by the server, bound to `session_id`, short-lived.
- The WebSocket is read-only for the board — there's no attendance-marking surface to protect.
- The two-factor scheme was architecturally misplaced: it re-purposed a QR crypto secret for an unrelated auth domain.

### 10.2 Why the unified endpoint?

Board and Faculty both join the same room (`session_{session_id}`). Having a single WebSocket endpoint (`/ws/session/{session_id}`) with role-based dispatch:
- Eliminates duplicated connection logic
- Ensures both clients see exactly the same broadcasts
- Simplifies the router registration
- Makes the architecture obvious: one room, two types of participants

### 10.3 Why `total_students` from Redis HSET?

- Redis HSET reads are ~1ms — zero Firestore cost
- The `expected_count` field is populated at session creation time by `_hydrate_thundering_bird()`
- No additional API calls or database queries
- Falls back to `0` if Redis is unavailable (board handles gracefully)

---

## Appendix A: Full Sequence Diagram

```
SmartBoard              OTP-Verify              WebSocket               Redis              Firestore
    │                       │                       │                    │                   │
    │  POST /session/initiate                       │                    │                   │
    │  {otp: "483920"}       │                       │                    │                   │
    │──────────────────────►│                       │                    │                   │
    │                       │  IgnitionService      │                    │                   │
    │                       │  .activate_session()  │                    │                   │
    │                       │───────────────────────│───────────────────►│──────────────────►│
    │                       │                       │                    │                   │
    │  {                     │                       │                    │                   │
    │   access_token,        │                       │                    │                   │
    │   websocket_url,       │                       │                    │                   │
    │   session_secret_half1,│                       │                    │                   │
    │   ...                  │                       │                    │                   │
    │ }                      │                       │                    │                   │
    │◄──────────────────────│                       │                    │                   │
    │                       │                       │                    │                   │
    │  WS Connect           │                       │                    │                   │
    │  /ws/session/{id}?    │                       │                    │                   │
    │  token=access_token   │                       │                    │                   │
    │──────────────────────────────────────────────►│                    │                   │
    │                       │                       │  JWT decode        │                   │
    │                       │                       │  sub==session_id   │                   │
    │                       │                       │  role==smartboard  │                   │
    │                       │                       │                    │                   │
    │                       │                       │  manager.connect() │                   │
    │                       │                       │  session_{id} room │                   │
    │                       │                       │                    │                   │
    │                       │                       │  HSET expected_cnt │                   │
    │                       │                       │──────────────────►│                   │
    │                       │                       │◄───────────────────│                   │
    │                       │                       │                    │                   │
    │                       │                       │  query attendance  │                   │
    │                       │                       │───────────────────────────────────────►│
    │                       │                       │◄───────────────────────────────────────│
    │                       │                       │                    │                   │
    │  full_state_sync      │                       │                    │                   │
    │◄──────────────────────────────────────────────│                    │                   │
    │                       │                       │                    │                   │
    │  ┌─── seat grid ───┐  │                       │                    │                   │
    │  │ 60 seats         │  │                       │                    │                   │
    │  │ 5 green / 55 grey│  │                       │                    │                   │
    │  └─────────────────┘  │                       │                    │                   │
    │                       │                       │                    │                   │
    │  ATTENDANCE_MARKED    │                       │                    │                   │
    │◄──────────────────────────────────────────────│  (from QR or       │                   │
    │                       │                       │   faculty tap)     │                   │
    │                       │                       │                    │                   │
    │  Seat greys→green     │                       │                    │                   │
```
