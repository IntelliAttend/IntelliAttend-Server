# WebSocket Redis Backplane

## 1. Problem: The Serverless WebSocket Island

Cloud Run runs multiple container instances. Instance A processes a student scan and calls `manager.broadcast_to_room("session_CS101", message)`. But the SmartBoard's WebSocket is connected to Instance B. The message is lost — Instance A broadcasts into an empty room.

## 2. Solution: Redis Pub/Sub Backplane

Every Cloud Run instance runs a background `_redis_backplane_listener` subscribed to `ws:room:*` and `ws:global:*` via Redis PSUBSCRIBE.

### Broadcast Flow

```
Instance A (HTTP request)                 Instance B (WebSocket)
         │                                      │
         ▼                                      │
  broadcast_to_room("session_CS101")            │
         │                                      │
         ▼                                      │
  PUBLISH ws:room:session_CS101 <json>          │
         │                                      │
         ▼                                      │
  ┌─────────────────┐                           │
  │  Redis Backplane  │                          │
  │  (Upstash Pub/Sub)│                          │
  └─────────────────┘                           │
         │                                      │
         ├──── PSUBSCRIBE ws:room:* ────────────┤
         │                                      │
         ▼                                      ▼
  _local_broadcast_to_room()            _local_broadcast_to_room()
  (no local sockets)                    (forwards to SmartBoard WS)
                                                │
                                                ▼
                                         SmartBoard UI updates
                                         student row → green
```

### Fallback

If Redis is unavailable, `broadcast_to_room()` falls back to direct local broadcast — a Redis blip never breaks real-time telemetry.

### Channel Naming

| Pattern | Purpose | Example |
|---|---|---|
| `ws:room:{room_id}` | Session room broadcasts | `ws:room:session_CS101` |
| `ws:global:{channel}` | Admin global channel | `ws:global:admin_heatmap` |

### Listener Resilience

The backplane listener is wrapped in a `while True / try-except / asyncio.sleep(5)` retry loop — identical pattern to the L1 cache invalidator.

## 3. Security: The Ticket Pattern

### Problem

WebSocket URLs with `?token=<JWT>` leak JWTs into Cloud Run access logs, load balancer logs, and proxy logs — all of which are plain text.

### Solution: Single-Use Ticket

```
SmartBoard                              Server
   │                                      │
   │  POST /api/v1/websocket/ticket       │
   │  Authorization: Bearer <JWT>         │  ← JWT in header, never in URL
   │─────────────────────────────────────>│
   │                                      │  decode_token(JWT)
   │                                      │  ticket = "tkt_" + secrets.token_hex(16)
   │                                      │  SET ticket:{ticket} → payload, EX 10
   │  {"ticket": "tkt_8f92a...",          │
   │   "expires_in": 10}                  │
   │<─────────────────────────────────────│
   │                                      │
   │  WS wss://.../session/{id}           │
   │  ?ticket=tkt_8f92a...                │  ← URL logged, but ticket is opaque
   │─────────────────────────────────────>│  ← 10s TTL, single-use
   │                                      │  GETDEL ticket:{ticket} → payload
   │                                      │  (atomic: read + delete in one op)
   │  full_state_sync                     │
   │<─────────────────────────────────────│
```

### Security Properties

| Property | Detail |
|---|---|
| **10s TTL** | Long enough for 3G handshake, short enough to self-destruct if intercepted |
| **Single-use (GETDEL)** | Atomically read + delete — no race window for parallel WS hijack |
| **Opaque tokens** | Logs show `tkt_a7b3c9...` — meaningless hex, not JWTs |
| **No JWT in URL** | JWT only appears in `Authorization` header (REST call), never in WebSocket URL |

### API Reference

**`POST /api/v1/websocket/ticket`**
- Headers: `Authorization: Bearer <JWT>`
- Response: `{"ticket": "tkt_<32hex>", "expires_in": 10}`
- Status 401: Invalid or expired token

**`WS /api/v1/websocket/session/{session_id}`**
- Query: `?ticket=<ticket>`
- On connect: receives `full_state_sync` with `total_present` and `present_students`

**`WS /api/v1/websocket/admin/heatmap`**
- Query: `?ticket=<ticket>`
- Role required: `admin` or `super_admin`

## 4. All Broadcast Sources

All 6 paths converge to `manager.broadcast_to_room("session_{id}", message)`:

| Source | Trigger |
|---|---|
| `student_scan_service.py:511` | Student phone scan |
| `reactive_attendance_service.py:203,590` | Board QR scan |
| `attendance_service.py:255` | Admin manual mark |
| `audit_worker.py:121` | Audit queue processor |
| `student.py:897` | Contract verification |
| `active_sessions_service.py:217` | Session ended |

## 5. Full State Sync (Reconnection Recovery)

WebSockets drop on Wi-Fi blips. On reconnect, the server sends:

```json
{
  "type": "full_state_sync",
  "session_id": "sess_CS101",
  "total_present": 23,
  "present_students": [
    {"student_id": "stu_001", "student_name": "Alice", "status": "PRESENT"},
    {"student_id": "stu_005", "student_name": "Bob", "status": "PRESENT"}
  ],
  "message": "Connected and state synchronized"
}
```

The SmartBoard repaints all rows to match the authoritative server state. Missed events during disconnection are irrelevant — the full state is the truth.

## 6. Key Files

| File | Role |
|---|---|
| `backend/app/services/websocket_manager.py` | ConnectionManager + Redis backplane listener |
| `backend/app/api/v1/websocket.py` | WS endpoints + ticket issuance/consumption |
| `backend/main.py` | Lifespan: start/stop backplane listener |
| `backend/app/core/redis.py` | Redis client (`decode_responses=True`) |
