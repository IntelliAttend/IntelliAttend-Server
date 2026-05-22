# Real-Time Telemetry & WebSockets - Architecture Design

## 1. Executive Summary
The **Real-Time Telemetry Module** provides persistent, low-latency communication for live attendance tracking (Faculty) and campus-wide density monitoring (Admin Heatmaps). It utilizes a Pub/Sub architecture to ensure scalable event distribution and strict RBAC to protect sensitive telemetry data.

> **Note:** The original in-memory-only WebSocket broadcast has been upgraded with a **Redis Pub/Sub backplane** for cross-instance delivery in Cloud Run. See [WEBSOCKET_BACKPLANE.md](./WEBSOCKET_BACKPLANE.md) for full details.

## 2. Component Diagram
```mermaid
graph TD
    A[Student Phone] -->|Attendance Marked| B[Backend API]
    B -->|Publish Event| C[Redis Pub/Sub Backplane]
    C -->|ws:room:session_{id}| D[Faculty WebSocket<br/>Instance A]
    C -->|ws:room:session_{id}| E[SmartBoard WebSocket<br/>Instance B]
    C -->|ws:global:admin_heatmap| F[Admin Heatmap]
```

## 3. Technical Strategy

### 3.1 Faculty Telemetry (Micro-Level)
- **Pub/Sub Room:** Each session has a unique channel: `ws:room:session_{session_id}`.
- **Cross-Instance:** Redis backplane ensures Instance A (HTTP) → Instance B (WS) delivery.
- **Latency:** Instant push upon validation (< 300ms end-to-end).
- **Event:** `ATTENDANCE_MARKED` (all sources converge on this single event type).
- **Sync on Reconnect:** Connection triggers a `full_state_sync` to recover missed events.

### 3.2 Admin Heatmap (Macro-Level)
- **Endpoint:** `/api/v1/websocket/admin/heatmap` (uses `?ticket=` — see Ticket Pattern below).
- **RBAC:** Requires `role in ["admin", "super_admin"]`.
- **Aggregation:**
    - In-memory counters for `total_verified` and `active_sessions`.
    - Zone mapping: `classroom_id` → `campus_zone` (Engineering, Library, etc.).
- **Throttling:** Broadcasts every 3-5 seconds using a background loop.

### 3.3 Connection Management
- **Heartbeat:** Ping/Pong every 30 seconds to prune "ghost connections."
- **Concurrency:** Lightweight `set` of `WebSocket` objects per room.
- **Transport Security:** WSS (TLS 1.3) enforced.
- **Auth:** Single-use ticket pattern (see `WEBSOCKET_BACKPLANE.md` §3).

## 4. Data Contracts

### 4.1 ATTENDANCE_MARKED (Faculty / SmartBoard)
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

### 4.2 full_state_sync (On Reconnect)
```json
{
  "type": "full_state_sync",
  "session_id": "sess_CS101",
  "total_present": 23,
  "present_students": [
    {"student_id": "stu_001", "student_name": "Alice", "status": "PRESENT"}
  ],
  "message": "Connected and state synchronized"
}
```

### 4.3 session_ended (On Session Close)
```json
{
  "type": "session_ended",
  "session_id": "sess_CS101",
  "status": "completed",
  "timestamp": "2026-05-22T11:30:00Z"
}
```

## 5. Architecture Evolution

| Phase | Change | Status |
|---|---|---|
| Original | In-memory `ConnectionManager` per instance | ✅ Legacy |
| Phase 1 | Redis Pub/Sub backplane for cross-instance broadcast | ✅ Done |
| Phase 2 | Ticket auth pattern (no JWT in URL) | ✅ Done |
| Phase 3 | Full State Sync on reconnect | ✅ Done |

