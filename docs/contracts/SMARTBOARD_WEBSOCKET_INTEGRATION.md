# SmartBoard WebSocket Integration (v3.1 Protocol)

## Overview

The SmartBoard (native Flutter app) connects to the IntelliAttend backend via WebSocket for real-time seat-grid updates. The flow is:

1. **OTP Verify** — Board scans QR / enters OTP → server returns `access_token` + `websocket_url`
2. **WebSocket Connect** — Board opens persistent WS to the returned URL
3. **full_state_sync** — Server immediately sends current attendance state
4. **ATTENDANCE_MARKED** — Server broadcasts every new mark in real-time

---

## 1. OTP Verify Response

**Endpoint:** `POST /api/v1/board/session/initiate`

**Response (200):**
```json
{
  "status": "success",
  "message": "Handshake successful. Session ignited.",
  "data": {
    "session_id": "session_abc123",
    "access_token": "eyJhbG...",
    "websocket_url": "wss://intelliattend.balaseetharamanjaneyulu.com/ws/board?session_id=session_abc123&token=eyJhbG...",
    "websocket_protocol": "v3.1",
    "session_secret": "...",
    "server_time": "2026-06-12T10:30:00Z",
    "server_timestamp_ms": 1770820200000,
    "course_name": "Data Structures",
    "faculty_name": "Dr. Smith",
    "roster_count": 60,
    "context_ids": {
      "faculty_id": "faculty@mrcet.ac.in",
      "subject_id": "CS301",
      "section_id": "CSE-A",
      "room_id": "classroom_lh_03"
    }
  }
}
```

Key fields for WebSocket:
- `websocket_url` — Use this to open the WS connection
- `access_token` — The JWT passed as the `token` query param
- `websocket_protocol` — Always `"v3.1"`; use for feature gating
- `session_id` — Used as the `session_id` query param

---

## 2. WebSocket Connection

### URL Format
```
ws://<host>/ws/board?session_id={session_id}&token={access_token}
```

Production: `wss://intelliattend.balaseetharamanjaneyulu.com/ws/board?session_id=...&token=...`

### Token Payload (JWT decoded)
```json
{
  "sub": "session_abc123",
  "role": "smartboard",
  "room_id": "classroom_lh_03",
  "type": "smartboard_access",
  "exp": 1770823800
}
```
- Token expires in 4 hours (`BOARD_TOKEN_EXPIRY_HOURS`)
- The token must match the `session_id` query param (server validates)

### Connection States
| State | Action |
|-------|--------|
| Connecting | Open WebSocket to `websocket_url` |
| Open | Receive messages (see message types below) |
| Disconnected | Wait 3 seconds, reconnect with same URL |
| Auth failure (1008) | Re-verify OTP to get new token |

---

## 3. Message Types (Server → Board)

### 3.1 full_state_sync (sent once on connect)

```json
{
  "type": "full_state_sync",
  "session_id": "session_abc123",
  "total_present": 24,
  "total_students": 24,
  "present_students": [
    {
      "student_id": "2021CS001",
      "student_email": "student@mrcet.ac.in",
      "student_name": "",
      "trust_score": 95,
      "marked_by": "qr_scan"
    }
  ]
}
```

- Sent immediately after WebSocket connects
- `present_students` contains every student marked present so far
- Use `student_email` as the seat-map key
- `total_students` = `total_present` (only present students are sent)

### 3.2 ATTENDANCE_MARKED (real-time broadcast)

```json
{
  "type": "ATTENDANCE_MARKED",
  "student_id": "2021CS001",
  "student_email": "student@mrcet.ac.in",
  "student_name": "",
  "status": "PRESENT",
  "trust_score": 95,
  "marked_by": "qr_scan",
  "recorded_at": "2026-06-12T10:30:05.123456Z"
}
```

Sent for every attendance event:
- `marked_by` values: `"qr_scan"`, `"manual_faculty"`, `"board_rfid"`, `"gps_verify"`
- Update the seat grid immediately on receipt
- `recorded_at` is ISO 8601 with microseconds

---

## 4. Message Types (Board → Server)

### 4.1 ping (keep-alive)

```json
{
  "type": "ping"
}
```

Server responds with:
```json
{
  "type": "pong"
}
```

Send every 15-30 seconds. If the server doesn't receive a ping within 60 seconds it may close the connection.

---

## 5. Reconnection Protocol

1. On disconnect, wait **3 seconds** (`WS_RECONNECT_DELAY_SECONDS`)
2. Reconnect using the **same** `websocket_url` (token is valid for 4 hours)
3. On reconnection, the server sends a fresh `full_state_sync`
4. If the server closes with code `1008` (auth failure), the token has expired or is invalid → re-verify OTP to get a new `websocket_url`
5. Implement exponential backoff (3s → 6s → 12s) capped at 30 seconds for repeated failures

---

## 6. Test Endpoint

For testing without a real board, use a WebSocket client (e.g., `websocat`, Postman WebSocket):
```
ws://localhost:8000/ws/board?session_id=session_test&token=<valid_jwt>
```

Generate a test token:
```python
from app.core.security import create_access_token
token = create_access_token(
    data={"sub": "session_test", "role": "smartboard", "type": "smartboard_access"},
    expires_delta=timedelta(hours=4),
)
```

---

## 7. Architecture Notes

- The WebSocket is served at `/ws/board` via `board_websocket.py`
- All broadcasters publish to room `session_{session_id}` — the board subscribes to this room
- The Redis Pub/Sub backplane ensures cross-instance broadcast in Cloud Run
- The `websocket_url` in the OTP response contains both `session_id` and `token` — the board just needs to open it
