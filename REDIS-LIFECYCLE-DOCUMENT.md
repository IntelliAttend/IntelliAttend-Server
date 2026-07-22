# Redis Lifecycle Document

**Date:** July 22, 2026
**Auditor:** Engineering Validation Program (EVP) — Stage 1
**Production Server:** 68.183.83.100
**Redis Version:** 7.x (jemalloc-5.3.0)
**Max Memory:** 256MB
**Eviction Policy:** allkeys-lru
**Current Usage:** 1.28MB (511 keys)

---

## Overview

Redis serves as the **acceleration layer** for IntelliAttend. PostgreSQL is the authoritative data store. Redis provides:

- Active session metadata caching (sub-millisecond reads)
- WebSocket Pub/Sub backplane for cross-instance broadcasts
- Atomic counters for real-time attendance tracking
- Short-lived OTP and ticket storage
- Deduplication keys for notification alerts
- Board presence heartbeat tracking

---

## Key Pattern Inventory

### 1. `active_session:{session_id}`

```
Purpose:      Active session token + full metadata (JSON)
Format:       JSON string
Created By:   ActiveSessionsService.create_active_session()
Updated By:   rotate_token(), increment_attendance_and_check_completion()
Read By:      validate_token_against_session(), get_active_session()
Deleted By:   end_active_session() (heavy key deletion)
TTL:          7200 seconds (2 hours)
Fallback:     PostgreSQL attendance_sessions table
Monitoring:   Redis GET + JSON parse
Risk:         If deleted prematurely → token validation fails → 404
```

**JSON Structure:**
```json
{
  "session_id": "uuid",
  "session_secret": "base64...",
  "current_token": "IATT::...",
  "previous_token": "IATT::...",
  "rotation_sequence": 1,
  "status": "ACTIVE",
  "section_id": "ci_2025_a",
  "class_id": "ci_2025_a",
  "room_id": "4114",
  "subject_id": "CS101",
  "faculty_id": "faculty@mrcet.ac.in",
  "present_count": 0,
  "expected_count": 60,
  "created_at": "2026-07-22T10:00:00Z"
}
```

---

### 2. `session_secret:{session_id}`

```
Purpose:      Session HMAC secret for QR validation (split-knowledge crypto)
Format:       JSON string
Created By:   SessionService.create_session()
Updated By:   Never (immutable per session)
Read By:      TokenValidator.get_session_secret_from_cache()
Deleted By:   end_active_session() (extended to EOD TTL)
TTL:          10800 seconds (3 hours) or until end-of-day
Fallback:     PostgreSQL attendance_sessions.session_secret
Monitoring:   Redis GET
Risk:         If expired → QR fast-path fails → falls back to DB (~50ms slower)
```

**JSON Structure:**
```json
{
  "secret": "base64url-encoded-256bit-key",
  "room_id": "4114",
  "latitude": null,
  "longitude": null,
  "radius_meters": 200,
  "campus_id": null,
  "block_id": null,
  "floor_id": null
}
```

---

### 3. `active_sessions:ids`

```
Purpose:      SET of all active session IDs for fast enumeration
Format:       Redis SET
Created By:   ActiveSessionsService.activate_session() → SADD
Updated By:   end_active_session() → SREM
Read By:      get_all_active_sessions(), _resolve_faculty_session()
Deleted By:   end_active_session() removes individual IDs
TTL:          14400 seconds (4 hours) on the SET key itself
Fallback:     PostgreSQL query with status='active'
Monitoring:   Redis SCARD
Risk:         If expired → faculty can't auto-resolve session → manual selection needed
```

---

### 4. `session:{session_id}`

```
Purpose:      HSET with full session metadata (used by board hydration)
Format:       Redis Hash
Created By:   Various session lifecycle services
Updated By:   Session state changes
Read By:      Board hydration, WS handlers, faculty sync
Deleted By:   end_active_session() (extended to EOD TTL)
TTL:          Variable (set per field or key level)
Fallback:     PostgreSQL attendance_sessions
Monitoring:   Redis HGETALL
Risk:         If stale → board shows outdated session info
```

---

### 5. `present_count:{session_id}`

```
Purpose:      Atomic INCR counter for real-time present student count
Format:       Redis string (integer)
Created By:   increment_attendance_and_check_completion() → INCR
Updated By:   Each attendance mark → INCR
Read By:      Auto-close check (present_count >= expected_count)
Deleted By:   end_active_session() (heavy key deletion)
TTL:          14400 seconds (4 hours)
Fallback:     PostgreSQL COUNT(*)
Monitoring:   Redis GET
Risk:         If lost → auto-close won't trigger → session stays open
```

---

### 6. `session:auth:{session_id}`

```
Purpose:      WebSocket auth token + session secret half for state recovery
Format:       JSON string
Created By:   Session creation/auth flow
Updated By:   Token rotation
Read By:      /session/current-state endpoint
Deleted By:   end_active_session()
TTL:          Unknown (needs audit)
Fallback:     PostgreSQL session data
Monitoring:   Redis GET
Risk:         Unknown TTL → may persist longer than needed or expire too early
```

---

### 7. `session:context:{session_id}`

```
Purpose:      Session context for state recovery (secret half, websocket token)
Format:       JSON string
Created By:   Session creation flow
Updated By:   Session state changes
Read By:      /session/current-state endpoint
Deleted By:   end_active_session()
TTL:          Unknown (needs audit)
Fallback:     PostgreSQL session data
Monitoring:   Redis GET
Risk:         Unknown TTL → state recovery may fail if expired
```

---

### 8. `session:state:{section_id}`

```
Purpose:      Current session state for a section (for student WS state_request)
Format:       JSON string
Created By:   Session lifecycle events
Updated By:   Session state changes
Read By:      Student WS state_request handler
Deleted By:   end_active_session() (via section broadcast)
TTL:          Unknown (needs audit)
Fallback:     PostgreSQL query
Monitoring:   Redis GET
Risk:         Unknown TTL → students may see stale "no active session" state
```

---

### 9. `board:session:{board_id}`

```
Purpose:      Board-to-session mapping (for board auto-join on reconnect)
Format:       JSON string
Created By:   OTP verify flow / session creation
Updated By:   Session end
Read By:      Board WS auto-join, stale board monitor
Deleted By:   end_active_session()
TTL:          Unknown (needs audit)
Fallback:     PostgreSQL room-based session query
Monitoring:   Redis GET
Risk:         Unknown TTL → board may map to wrong session after end
```

---

### 10. `presence:board:{board_id}`

```
Purpose:      Board WebSocket presence heartbeat
Format:       JSON string
Created By:   Board WS handler on connect
Updated By:   Board WS ping (refreshes TTL)
Read By:      Stale board monitor (main.py)
Deleted By:   Auto-expire (TTL)
TTL:          300 seconds (5 minutes)
Fallback:     In-memory WS connection tracking
Monitoring:   Redis GET + TTL check
Risk:         Low — auto-expires; board reconnects to refresh
```

**JSON Structure:**
```json
{
  "board_id": "board_001",
  "session_id": "session-uuid",
  "role": "board"
}
```

---

### 11. `ws_ticket:{ticket}`

```
Purpose:      Short-lived WebSocket authentication ticket
Format:       JSON string
Created By:   POST /websocket/ticket
Updated By:   Never (single-use)
Read By:      WS connect handler (consumed on use)
Deleted By:   WS handler → Redis DELETE after successful auth
TTL:          Short-lived (seconds to minutes, set at creation)
Fallback:     None (ticket is one-time)
Monitoring:   Redis GET (should be empty after consumption)
Risk:         Low — single-use; expired tickets are harmless
```

---

### 12. `otp:auth:{purpose}:{user_id}`

```
Purpose:      OTP for password reset, registration, MFA
Format:       JSON string
Created By:   OTPService.generate_otp()
Updated By:   verify_otp() (increments attempts counter)
Read By:      verify_otp()
Deleted By:   verify_otp() on success (consume) or after 3 failed attempts
TTL:          300 seconds (5 minutes)
Fallback:     None (OTP is ephemeral)
Monitoring:   Redis GET
Risk:         Low — auto-expires; max 3 attempts enforced
```

**JSON Structure:**
```json
{
  "otp": "1234",
  "attempts": 0
}
```

---

### 13. `board_attendance_queue`

```
Purpose:      Redis LIST for async board scan processing
Format:       Redis LIST (JSON elements)
Created By:   AttendanceService.record_board_attendance() → RPUSH
Updated By:   BoardAttendanceWorker → BLPOP
Read By:      BoardAttendanceWorker.run_worker_loop()
Deleted By:   Worker processes each item (BLPOP consumes)
TTL:          NONE (no TTL)
Fallback:     Inline execution if Redis unavailable
Monitoring:   Redis LLEN
Risk:         CRITICAL — no TTL, no max-length; grows unbounded if worker is down
```

**Payload Structure:**
```json
{
  "student_id": "A001",
  "session": { "id": "...", "status": "active", ... },
  "trust_result": { "status": "ACCEPT", "score": 100.0, ... },
  "location_data": null,
  "device_fid": "SB_4114",
  "is_offline": false,
  "enqueued_at": 1690000000.0,
  "retry_count": 0
}
```

---

### 14. `v7:sid_hash:{hash}`

```
Purpose:      Session ID hash for fast token lookup
Format:       String
Created By:   Session creation flow
Updated By:   Never (immutable)
Read By:      Token validator
Deleted By:   end_active_session() (extended to EOD TTL)
TTL:          Until end-of-day (EOD)
Fallback:     Direct session ID lookup
Monitoring:   Redis GET
Risk:         Low — rebuilds on next session creation
```

---

### 15. `period_alert:{email}:{slot_id}:{date}:{window}min`

```
Purpose:      Deduplication key for period start/late/overdue alerts
Format:       String (value: "1" or similar)
Created By:   PeriodAlertService._scan_upcoming_periods()
Updated By:   Never (set once per alert window)
Read By:      Same service on next scan cycle (dedup check)
Deleted By:   UNKNOWN (no TTL detected)
TTL:          UNKNOWN
Fallback:     None (alert may re-send if key lost)
Monitoring:   Redis KEYS period_alert:*
Risk:         CRITICAL — 497+ keys accumulating; no TTL; memory leak
```

---

### 16. `timetable:overrides:{date}`

```
Purpose:      Timetable override cache for a specific date
Format:       JSON string
Created By:   Cache warmer / admin override creation
Updated By:   Daily hydration
Read By:      Timetable API, schedule validation
Deleted By:   Unknown (may persist across days)
TTL:          Unknown (needs audit)
Fallback:     PostgreSQL timetable_overrides table
Monitoring:   Redis GET
Risk:         Medium — may serve stale overrides if not refreshed
```

---

### 17. `session:events`

```
Purpose:      PubSub channel for session lifecycle events
Format:       PubSub message (JSON)
Created By:   end_active_session() → PUBLISH
Updated By:   N/A (PubSub)
Read By:      session_cache.py PubSub listener, internal subscribers
Deleted By:   N/A (ephemeral PubSub)
TTL:          N/A (PubSub channel)
Fallback:     None (events lost if no subscriber)
Monitoring:   Redis PUBSUB NUMSUB
Risk:         Low — PubSub is fire-and-forget
```

---

### 18. `student:events`

```
Purpose:      PubSub channel for student-facing events
Format:       PubSub message (JSON)
Created By:   end_active_session() → PUBLISH
Updated By:   N/A (PubSub)
Read By:      Internal subscribers
Deleted By:   N/A (ephemeral PubSub)
TTL:          N/A (PubSub channel)
Fallback:     None
Monitoring:   Redis PUBSUB NUMSUB
Risk:         Low
```

---

### 19. `ws:room:*`

```
Purpose:      PubSub channels for WebSocket room broadcasts (cross-instance)
Format:       PubSub message (JSON)
Created By:   broadcast_to_room() → PUBLISH
Updated By:   N/A (PubSub)
Read By:      _redis_backplane_listener() on other instances
Deleted By:   N/A (ephemeral PubSub)
TTL:          N/A (PubSub channel)
Fallback:     Local-only broadcast (no cross-instance sync)
Monitoring:   Redis PUBSUB NUMSUB
Risk:         Medium — if Redis down, cross-instance broadcasts lost
```

---

### 20. `ws:global:*`

```
Purpose:      PubSub channels for global broadcasts (admin heatmap)
Format:       PubSub message (JSON)
Created By:   broadcast_to_global() → PUBLISH
Updated By:   N/A (PubSub)
Read By:      _redis_backplane_listener() on other instances
Deleted By:   N/A (ephemeral PubSub)
TTL:          N/A (PubSub channel)
Fallback:     Local-only broadcast
Monitoring:   Redis PUBSUB NUMSUB
Risk:         Low
```

---

### 21. `sweeper:lifecycle:lock`

```
Purpose:      Distributed lock for SessionSweeper (prevents concurrent sweeps)
Format:       String ("1")
Created By:   SessionSweeper._sweep_once() → SET NX
Updated By:   Never (single-writer)
Read By:      Same service on next sweep
Deleted By:   Same service after sweep completes
TTL:          180 seconds (3 minutes)
Fallback:     Skip sweep if lock held
Monitoring:   Redis GET
Risk:         Low — auto-expires; prevents duplicate sweeps
```

---

## TTL Audit Summary

| Key Pattern | TTL | Status |
|---|---|---|
| `active_session:{id}` | 7200s | ✅ Defined |
| `session_secret:{id}` | 10800s / EOD | ✅ Defined |
| `active_sessions:ids` | 14400s | ✅ Defined |
| `session:{id}` | Variable | ⚠️ Needs audit |
| `present_count:{id}` | 14400s | ✅ Defined |
| `session:auth:{id}` | **Unknown** | ❌ Missing TTL |
| `session:context:{id}` | **Unknown** | ❌ Missing TTL |
| `session:state:{section_id}` | **Unknown** | ❌ Missing TTL |
| `board:session:{board_id}` | **Unknown** | ❌ Missing TTL |
| `presence:board:{board_id}` | 300s | ✅ Defined |
| `ws_ticket:{ticket}` | Short-lived | ✅ Defined |
| `otp:auth:{purpose}:{user_id}` | 300s | ✅ Defined |
| `board_attendance_queue` | **None** | ❌ No TTL |
| `v7:sid_hash:{hash}` | Until EOD | ✅ Defined |
| `period_alert:*` | **Unknown** | ❌ No TTL detected |
| `timetable:overrides:{date}` | **Unknown** | ❌ Needs audit |
| `session:events` | N/A (PubSub) | ✅ N/A |
| `student:events` | N/A (PubSub) | ✅ N/A |
| `ws:room:*` | N/A (PubSub) | ✅ N/A |
| `ws:global:*` | N/A (PubSub) | ✅ N/A |
| `sweeper:lifecycle:lock` | 180s | ✅ Defined |

---

## Memory Analysis

```
Current State (July 22, 2026):
├── Total Keys: 511
├── Used Memory: 1.28MB
├── RSS Memory: 9.25MB
├── Max Memory: 256MB
├── Eviction Policy: allkeys-lru
├── Fragmentation Ratio: 7.45 (HIGH)
└── Key Breakdown:
    ├── period_alert:* — ~497 keys (97% of all keys)
    ├── timetable:overrides:* — 1 key
    └── Other — ~13 keys (during active sessions only)
```

**Fragmentation Issue:** Ratio of 7.45 means Redis uses 7.45x more RSS than actual data. This is significantly above the recommended <1.5. Consider:
- `activedefrag yes` in redis.conf
- Or restart Redis to defragment

---

## Production Issues Identified

| # | Issue | Severity | Impact | Fix |
|---|---|---|---|---|
| 1 | `period_alert:*` keys accumulate (497+) | P1 | Memory leak over time | Add TTL or use sorted sets with expiry |
| 2 | `board_attendance_queue` has no TTL | P1 | Unbounded growth if worker down | Add max-length (MAXLEN 10000) |
| 3 | `session:auth:{id}` unknown TTL | P2 | May persist too long or expire too early | Set explicit TTL |
| 4 | `session:context:{id}` unknown TTL | P2 | State recovery may fail | Set explicit TTL |
| 5 | `session:state:{section_id}` unknown TTL | P2 | Students see stale state | Set explicit TTL |
| 6 | `board:session:{board_id}` unknown TTL | P2 | Board maps to wrong session | Set explicit TTL |
| 7 | `timetable:overrides:{date}` unknown TTL | P2 | Stale overrides served | Set TTL to 86400s (1 day) |
| 8 | Redis fragmentation ratio 7.45 | P2 | Wasted memory | Enable activedefrag or restart |
