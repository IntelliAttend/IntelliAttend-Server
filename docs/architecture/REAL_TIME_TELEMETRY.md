# Real-Time Telemetry & WebSockets - Architecture Design

## 1. Executive Summary
The **Real-Time Telemetry Module** provides persistent, low-latency communication for live attendance tracking (Faculty) and campus-wide density monitoring (Admin Heatmaps). It utilizes a Pub/Sub architecture to ensure scalable event distribution and strict RBAC to protect sensitive telemetry data.

## 2. Component Diagram
```mermaid
graph TD
    A[Student Phone] -->|Attendance Marked| B[Backend API]
    B -->|Publish Event| C[Event Bus / PubSub]
    C -->|Session Event| D[Faculty WebSocket]
    C -->|Global Event| E[Metrics Aggregator]
    E -->|Throttled Broadcast| F[Admin Heatmap WebSocket]
```

## 3. Technical Strategy

### 3.1 Faculty Telemetry (Micro-Level)
- **Pub/Sub Room:** Each session has a unique channel: `session_{session_id}`.
- **Latency:** Instant push upon validation (< 300ms).
- **Event:** `STUDENT_JOINED` (v3.2) / `ATTENDANCE_VERIFIED`.
- **Sync on Reconnect:** Connection triggers a `full_state_sync` to recover missed events.

### 3.2 Admin Heatmap (Macro-Level)
- **Endpoint:** `/api/v1/websocket/admin/heatmap`.
- **RBAC:** Requires `role_checker(["admin", "super_admin"])`.
- **Aggregation:** 
    - In-memory counters for `total_verified` and `active_sessions`.
    - Zone mapping: `classroom_id` -> `campus_zone` (Engineering, Library, etc.).
- **Throttling:** Broadcasts every 3-5 seconds using a background loop.

### 3.3 Connection Management
- **Heartbeat:** Ping/Pong every 30 seconds to prune "ghost connections."
- **Concurrency:** Lightweight `set` of `WebSocket` objects per room.
- **Transport Security:** WSS (TLS 1.3) enforced.

## 4. Data Contracts

### 4.1 STUDENT_JOINED (Faculty)
```json
{
  "event_type": "STUDENT_JOINED",
  "student_id": "STU_123",
  "student_name": "John Doe",
  "timestamp": "2026-03-21T10:30:00Z",
  "session_total": 42
}
```

### 4.2 CAMPUS_HEATMAP_UPDATE (Admin)
```json
{
  "total_verified": 1250,
  "active_sessions": 45,
  "zones": [
    {"zone_name": "Engineering Block", "current_occupancy": 450, "max_capacity": 1000},
    {"zone_name": "Library", "current_occupancy": 120, "max_capacity": 500}
  ]
}
```

## 5. Implementation Plan

### Phase 1: Enhanced ConnectionManager
- Implement Pub/Sub logic for Rooms vs. Global channels.
- Add heartbeat mechanism.

### Phase 2: Metrics Aggregator
- Create `TelemetryService` to maintain real-time counters.
- Implement zone-mapping logic.

### Phase 3: Admin WebSocket & Throttling
- Implement `/admin/heatmap` with RBAC.
- Implement background broadcast loop (3s interval).

### Phase 4: Integration
- Link `record_attendance` to the Telemetry Publisher.
