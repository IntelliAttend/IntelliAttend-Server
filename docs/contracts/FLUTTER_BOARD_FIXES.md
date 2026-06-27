# Flutter Board Client — Required Fixes

## 1. Send `{"type":"ping"}` via WebSocket every 30s

**Why:** If the server WS process dies silently, the board won't know for 30s (server heartbeat interval). The board must proactively detect dead connections.

**Implementation:**
```dart
Timer.periodic(Duration(seconds: 30), (_) {
  if (wsChannel != null && wsChannel!.sink != null) {
    wsChannel!.sink.add(jsonEncode({"type": "ping"}));
  }
});
```

The server responds with `{"type":"pong"}` (no action needed on receipt — the round-trip itself proves the connection is alive).

---

## 2. Exponential backoff on WS reconnection (not 1s spam)

**Current:** Board retries ticket endpoint every ~1s when WS is down. That's 86,400 auth calls/day/board.

**Desired:** Progressive backoff after disconnect:

| Attempt | Wait |
|---------|------|
| 1st     | 1s   |
| 2nd     | 2s   |
| 3rd     | 4s   |
| 4th     | 8s   |
| 5th+    | 15s  |

**Implementation notes:**
- Reset backoff to 1s on successful WS connection
- Cap backoff at 15s (don't exceed this)
- The existing document `docs/contracts/SMARTBOARD_WEBSOCKET_INTEGRATION.md` §5 already specifies this protocol — implement it.
- The ticket endpoint (`POST /api/v1/websocket/ticket`) is **not** rate-limited. Don't abuse it.

---

## 3. Stop HTTP polling when WS is connected

**Current:** Board fires **both** HTTP heartbeat (POST `...`) and HTTP hydrate (GET `...`) every 30s **while** a WebSocket is open.

**Desired:** When WS is in `Open` state:
- ❌ Stop ALL HTTP polling (heartbeat, hydrate, attendance counts)
- ✅ WS already delivers real-time attendance updates (`ATTENDANCE_MARKED`, `student_verified`, `attendance_updated`)

Fall back to HTTP only when WS is in `Disconnected` state (and even then, with exponential backoff — see §2).

---

## 4. Discover active session on WS connect

**Current:** Board connects to `/api/v1/websocket/board/{board_id}` and receives:
```json
{"type": "board_connected", "board_id": "IASB-4208"}
```
But no attendance session is joined (no seat-grid data arrives).

**Fix:** After receiving `board_connected`, call:
```
GET /api/v1/board/active-session
Authorization: Bearer <firebase_token>
```

**Response:**
```json
{"active": true, "session_id": "session_abc123", "status": "active"}
```
or:
```json
{"active": false, "session_id": null, "status": null}
```

If `active == true`, send this over the **open WebSocket**:
```json
{"type": "join_session", "session_id": "session_abc123"}
```

The server will respond with `ATTENDANCE_MARKED` for every student already marked, plus a count payload. From that point, real-time marks arrive automatically.

If `active == false`, the board should show a "No active session" state and re-check every ~30s via HTTP (or wait for `session_activated` push on WS).

---

## 5. Display `student_name` (now populated)

The server now sends `student_name` in all attendance broadcasts:

**`student_verified` payload:**
```json
{
  "type": "student_verified",
  "student_id": "2021CS001",
  "student_name": "John Doe",
  "status": "PRESENT",
  "marked_by": "qr_scan"
}
```

**`ATTENDANCE_MARKED` payload** (legacy format, still sent):
```json
{
  "type": "ATTENDANCE_MARKED",
  "student_name": "John Doe",
  ...
}
```

Previously `student_name` was always `""`. Use it to display names on the seat grid instead of falling back to student ID.

---

## Summary: Impact if NOT implemented

| Missing | User-visible impact |
|---------|---------------------|
| No ping | Board shows stale data for up to 30s after server crash |
| No backoff | 86,400 wasted API calls/day, possible rate-limiting |
| HTTP polling while WS live | Double network load, latency in attendance display (HTTP is slower than WS) |
| No session auto-join | Board shows "no active session" even when session is live — seat grid never loads |
| student_name not displayed | Board shows roll numbers instead of student names |
