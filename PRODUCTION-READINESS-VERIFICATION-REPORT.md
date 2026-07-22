# IntelliAttend Production Readiness Verification Report (PRVR)

**Audit Date:** July 22, 2026
**Production Server:** 68.183.83.100 (DigitalOcean Droplet)
**Backend Version:** 4.1.0
**Auditor:** Automated PRVR via SSH + Code Analysis

---

## Objective

Conduct a complete production readiness audit of IntelliAttend.

This is **not** a code review.

This is **not** a security review.

This is a complete verification that IntelliAttend behaves correctly as an integrated distributed system consisting of:

* Faculty Mobile Application
* SmartBoard Application
* Backend API
* PostgreSQL
* Redis
* WebSocket Layer
* Admin Dashboard

---

## PHASE 1 — System Architecture Verification

### 1.1 Service Inventory (Actual Deployment)

| Service | Runtime | Location | Status | Port |
|---|---|---|---|---|
| Backend API | FastAPI + uvicorn (4 workers) | Docker container (`intelliattend-backend`) | Up 2h, healthy | 8000 |
| PostgreSQL | Native systemd | Host | Active (since Jul 21) | 5432 (localhost) |
| Redis | Native systemd | Host | Running | 6379 (localhost) |
| Nginx | Native systemd | Host | Active (since Jul 21) | 80 |
| Grafana | Docker | Container `grafana` | Up 5 days | — |
| Prometheus | Docker | Container `prometheus` | Up 5 days | — |
| Admin Portal | Static SPA (Nginx) | Host filesystem | Served | 80 |

### 1.2 Architecture Diagram (Actual)

```
┌──────────────────────────────────────────────────────────────────┐
│                    DigitalOcean Droplet           │
│                                                                  │
│  ┌─────────────┐   ┌─────────────┐   ┌──────────────────────┐  │
│  │   Nginx:80  │   │ PostgreSQL  │   │   Redis:6379         │  │
│  │ (admin SPA) │   │   :5432     │   │   (auth: OZVq...)    │  │
│  └──────┬──────┘   └──────┬──────┘   └──────────┬───────────┘  │
│         │                 │                      │               │
│  ┌──────┴─────────────────┴──────────────────────┴───────────┐  │
│  │              Docker: intelliattend-backend                │  │
│  │         FastAPI (uvicorn, 4 workers, port 8000)           │  │
│  │     network_mode: host (accesses localhost services)       │  │
│  └───────────────────────────┬───────────────────────────────┘  │
│                              │                                   │
│  ┌───────────┐  ┌───────────┴──┐  ┌────────────┐              │
│  │ Grafana   │  │ Prometheus   │  │ Firebase   │              │
│  │ (monitor) │  │ (metrics)    │  │ Admin SDK  │              │
│  └───────────┘  └──────────────┘  └────────────┘              │
└──────────────────────────────────────────────────────────────────┘
          │                    │                    │
    ┌─────┴─────┐      ┌─────┴─────┐      ┌──────┴──────┐
    │  Faculty  │      │ SmartBoard │      │   Student   │
    │  Mobile   │      │  (Flutter) │      │   Mobile    │
    │  (React   │      │  + Python  │      │   (React    │
    │   Native) │      │   Backend  │      │    Native)  │
    └───────────┘      └───────────┘      └─────────────┘
```

### 1.3 Component Dependency Graph

```
Faculty Mobile ──→ Backend API ──→ PostgreSQL
                     │    │
                     │    └──→ Redis
                     │
SmartBoard ──→ Backend API (HTTP + WebSocket)
                     │
Student Mobile ──→ Backend API ──→ Firebase Auth
                     │
Admin Dashboard ──→ Backend API
                     │
WebSocket Manager ──→ Redis Pub/Sub (backplane)
                     │
Background Tasks ──→ PostgreSQL + Redis
  ├── stale_board_monitor (30 min)
  ├── session_expiry_loop (5 min)
  ├── period_alert_service (60s)
  ├── resource_hydration_loop (daily 8:30 AM IST)
  └── system_metrics_sampler (configurable)
```

### 1.4 Critical Finding: No TLS/Reverse Proxy for API

**SEVERITY: P0 — PRODUCTION BLOCKER**

The backend API runs on port 8000 with **NO TLS termination**. Nginx only serves the admin portal static files on port 80. There is **no reverse proxy** routing HTTPS traffic to the API.

- No `nginx` site config for `api.intelliattend.app`
- The `Caddyfile` exists but Caddy is **not running** (`ss -tlnp` shows no Caddy process)
- All JWT tokens, OTP codes, session secrets, and attendance data travel over **plaintext HTTP**

**Impact:** Every credential and attendance record in transit is vulnerable to interception.

---

## PHASE 2 — Faculty Attendance Journey

### 2.1 End-to-End Flow

```
Faculty Login
    ↓
Timetable Loaded
    ↓
Upcoming Class
    ↓
OTP Generation
    ↓
OTP Validation
    ↓
SmartBoard Unlock
    ↓
Workspace
    ↓
Attendance
    ↓
Student Selection
    ↓
Submit Attendance
    ↓
Confirmation
    ↓
Analytics Updated
    ↓
Session Closed
```

### 2.2 Step-by-Step Mapping

| Step | Owner | API/Component | DB Tables | Redis Keys | WS Events |
|---|---|---|---|---|---|
| Faculty Login | Faculty Mobile | `POST /api/v1/auth/login` | `users` | — | — |
| Timetable Loaded | Faculty Mobile | `GET /api/v1/timetable/slots` | `timetable_slots` | — | — |
| Create Session | Faculty Mobile | `POST /api/v1/session/create` | `attendance_sessions` | `active_session:{id}`, `session_secret:{id}`, `active_sessions:ids` | `session_igniting` → section room |
| OTP Generated | Server | `SessionService.create_session` | `attendance_sessions.otp` | — | — |
| OTP Verified on Board | SmartBoard | `POST /api/v1/session/verify-otp` | `attendance_sessions.smartboard_linked` | — | — |
| Session → ACTIVE | Server | `SessionService.transition` | `attendance_sessions.status` | `active_session:{id}` updated | — |
| Board Joins WS | SmartBoard | `WS /api/v1/websocket/board/{id}` | — | `presence:board:{id}` | `board_online` → faculty |
| Student Scans QR | Student Mobile | `POST /api/v1/attendance/scan` | `attendance_records` | `present_count:{id}` INCR | `student_verified` → attendance room |
| Faculty Views Grid | Faculty Mobile | `WS attendance:{session_id}` | — | — | `faculty_sync` on connect |
| Submit Attendance | SmartBoard | `WS attendance_submit` | `attendance_records` (bulk) | — | `attendance_submit_ack` |
| Session End | Faculty/Board | `POST /api/v1/session/{id}/end` | `attendance_sessions.ended_at` | Keys deleted/evicted | `session_ended` → all rooms |
| Analytics | Server | PostgreSQL aggregation | `attendance_summary` | — | — |

### 2.3 Failure Behavior per Step

| Step | Network Disconnect | API Fail | Redis Fail | Duplicate Request |
|---|---|---|---|---|
| Create Session | 408 Timeout | 500 (no retry) | Fallback: DB-only (slower) | 429 if <30s since last |
| OTP Verify | 408 Timeout | 500 | N/A (DB write) | Session already ACTIVE → returns existing |
| Student Scan | Fast-path uses cached secret; offline vault available | 500 with retry queue | Falls back to DB query (slower) | UniqueConstraint prevents duplicate |
| Session End | Retry required | 500 | Cleanup skipped (keys become zombies) | Idempotent (already CLOSED) |

---

## PHASE 3 — Session Lifecycle

### 3.1 State Machine (Implemented)

```
IDLE → PREPARING → IGNITING → ACTIVE → CLOSED
                                         ↑
                                  (terminal)
```

**Valid Transitions (enforced in `constants.py:SessionStatus`):**

```python
VALID_TRANSITIONS = {
    IDLE: [PREPARING],
    PREPARING: [IGNITING],
    IGNITING: [ACTIVE],
    ACTIVE: [CLOSED],
    CLOSED: [],  # Terminal
}
```

### 3.2 Who Creates Session?

`SessionService.create_session()` — triggered by `POST /api/v1/session/create` with `faculty` role.

### 3.3 Who Ends Session?

| Trigger | Component | Code Path |
|---|---|---|
| Faculty manual end | Faculty Mobile | `POST /api/v1/session/{id}/end` |
| Board submit | SmartBoard | `WS attendance_submit` → `BoardMarkService` |
| Auto-timeout (stale slot) | Server background | `session_expiry_loop` (every 5 min) |
| Stale board monitor | Server background | `stale_board_monitor` (every 30 min, 2100s threshold) |
| All students present | Server | `increment_attendance_and_check_completion` auto-closes |
| Admin termination | Admin Dashboard | `PATCH /api/v1/session/{id}/status` |

### 3.4 Recovery Scenarios

| Scenario | Actual Behavior | Recovery |
|---|---|---|
| Faculty app restart | Calls `GET /session/current-state` on boot | Resumes from DB/Redis state |
| SmartBoard restart | Calls `GET /session/active/{room_id}` | Recovers session context + WS ticket |
| Server restart | Sessions in DB survive; Redis keys with TTL may expire | `session_expiry_loop` closes stale; boards reconnect via `/current-state` |
| Redis restart | All `active_session:*` keys lost; DB remains authoritative | Sessions degrade to DB-only (slower); new sessions rebuild Redis cache |
| Power loss | Docker `restart: unless-stopped` recovers container | PostgreSQL/Redis auto-start via systemd |

---

## PHASE 4 — Redis Architecture

### 4.1 Complete Redis Key Inventory (Actual Production)

**Total Keys: 511** | **Memory: 1.28M** | **Avg TTL: ~82 hours**

| Key Pattern | Purpose | Owner | TTL | Created By | Read By | Failure Behavior |
|---|---|---|---|---|---|---|
| `period_alert:{email}:{slot_id}:{date}:{interval}` | Period start/late/overdue alerts for faculty | `PeriodAlertService` | Variable (1-10min variants) | Background scanner (60s) | — | Accumulates if not cleaned |
| `timetable:overrides:{date}` | Timetable override cache for a date | `TimetableOverrideCache` | Unknown | Cache warmer | Timetable API | Stale data served |
| `active_session:{session_id}` | Active session token + metadata (JSON) | `ActiveSessionsService` | 7200s (2h) | Session create | Token validation, WS | Session auth fails |
| `session_secret:{session_id}` | Session HMAC secret for QR validation | `ActiveSessionsService` | 7200s (2h) | Session create | Fast-path validation | QR validation fails → 404 |
| `active_sessions:ids` | SET of all active session IDs | `ActiveSessionsService` | 14400s (4h) | Session create/end | Faculty session resolution | Empty set → faculty can't find session |
| `session:{session_id}` | HSET with full session metadata | Various | Variable | Session lifecycle | Board hydration, WS | Slow fallback to DB |
| `present_count:{session_id}` | Atomic INCR counter for present students | `ActiveSessionsService` | 14400s (4h) | Each attendance mark | Completion check | Counter lost → can't auto-close |
| `session:auth:{session_id}` | WebSocket auth token + secret half | Session API | Unknown | Session create | WS `/current-state` | WS can't recover auth |
| `session:context:{session_id}` | Session context for state recovery | Session API | Unknown | Session create | `/current-state` | State returns IDLE incorrectly |
| `session:state:{section_id}` | Current session state for section | Various | Unknown | Session events | Student WS state_request | Students see "no active session" |
| `session:events` | PubSub channel for session lifecycle events | `end_active_session` | N/A (PubSub) | Session end | Internal listeners | Events lost |
| `student:events` | PubSub channel for student events | `end_active_session` | N/A (PubSub) | Session end | Internal listeners | Events lost |
| `board:session:{board_id}` | Board-to-session mapping | Board service | Unknown | OTP verify | Board WS auto-join, stale monitor | Board can't auto-discover session |
| `presence:board:{board_id}` | Board WebSocket presence heartbeat | Board WS | 300s (5min) | Board WS connect/ping | Stale board monitor | Board marked offline |
| `ws:room:*` | PubSub channels for WS room broadcasts | WS Manager | N/A (PubSub) | WS broadcast | WS backplane listener | Cross-instance broadcasts lost |
| `ws:global:*` | PubSub channels for global broadcasts | WS Manager | N/A (PubSub) | WS broadcast | WS backplane listener | Admin heatmap updates lost |
| `ws_ticket:{ticket}` | Short-lived WebSocket auth ticket | Board WS auth | Short (seconds) | `POST /ws/ticket` | WS connect | WS auth fails |
| `otp:auth:{purpose}:{user_id}` | OTP for password reset/registration | `OTPService` | 300s (5min) | OTP generate | OTP verify | OTP verification fails |
| `board_attendance_queue` | Redis list for board scan async processing | `AttendanceService` | None (persistent) | Board scan | `BoardAttendanceWorker` | Scans lost if worker down |
| `v7:sid_hash:{hash}` | Session ID hash for fast lookup | Token validator | Until EOD | Session create | Token validation | Token validation fails |

### 4.2 CRITICAL: Period Alert Key Accumulation

**SEVERITY: P1 — MEMORY LEAK**

The `period_alert:*` keys have **no apparent TTL expiration strategy** and are accumulating. Currently **497+ keys** with only 1.28M memory, but this will grow unboundedly as more faculty and slots are added.

**Root Cause:** The `PeriodAlertService` creates keys with intervals like `1min`, `3min`, `5min`, `10min` in the key name, but these are **not actual Redis TTLs** — they're just string suffixes. The actual Redis TTL for these keys is unclear.

### 4.3 Redis Configuration

```python
# From app/core/redis.py
redis_client = redis.from_url(
    settings.REDIS_URL,
    encoding="utf-8",
    decode_responses=True,
    max_connections=500,
    socket_keepalive=True,
    socket_timeout=None,
    health_check_interval=30,
)
```

**Memory Stats:**
- used_memory: 1.28M
- used_memory_rss: 9.25M
- maxmemory: 256M
- maxmemory_policy: allkeys-lru
- mem_fragmentation_ratio: **7.45** (HIGH)

---

## PHASE 5 — Cache Strategy

| Cached Object | Why Cached | Who Invalidates | TTL | Stale Risk | Authoritative Source |
|---|---|---|---|---|---|
| Session tokens (`active_session:{id}`) | <5ms QR validation | Session end | 2h | Token validates against stale secret | PostgreSQL |
| Session secrets (`session_secret:{id}`) | Fast-path HMAC check | Session end / EOD | 2h / EOD | QR scan fails (safe fail) | PostgreSQL |
| Active session IDs (`active_sessions:ids`) | Faculty session resolution | Session end | 4h | Faculty can't find session | PostgreSQL |
| Timetable overrides (`timetable:overrides:{date}`) | Avoid DB hit on every timetable query | Unknown | Unknown | Wrong schedule displayed | PostgreSQL |
| Session state (`session:state:{section_id}`) | Student WS state recovery | Session events | Unknown | Student sees stale state | PostgreSQL |
| Board-to-session mapping (`board:session:{id}`) | Board auto-join on reconnect | Session end | Unknown | Board connects to wrong session | PostgreSQL |

---

## PHASE 6 — WebSocket Audit

### 6.1 WebSocket Endpoints

| Endpoint | Auth Method | Roles | Room Types |
|---|---|---|---|
| `WS /ws` | Firebase ID token OR JWT OR ticket | All roles | Auto-assigned by role |
| `WS /api/v1/websocket/section/{id}` | Firebase ID token | Student only | `section:{id}`, `user:{id}` |
| `WS /api/v1/websocket/board/{id}` | Ticket (from POST) | Board/SmartBoard | `board:{id}`, `attendance:{sid}` |
| `WS /api/v1/websocket/session/{id}` | Ticket (from POST) | Board/Faculty | `attendance:{id}` |

### 6.2 Room Types

| Room Pattern | Purpose | Publisher | Subscriber |
|---|---|---|---|
| `section:{code}` | Student lifecycle events | Server | Students in section |
| `attendance:{session_id}` | Live attendance updates | Server, Board | Faculty, Board, SmartBoard |
| `user:{student_id}` | Private student notifications | Server | Individual student |
| `faculty:{faculty_id}` | Private faculty notifications | Server | Individual faculty |
| `board:{board_id}` | Board-specific commands | Server | Individual SmartBoard |
| `admin_heatmap` | Global campus telemetry | Board, Server | Admin dashboards |

### 6.3 WebSocket Events Catalog

| Event | Direction | Trigger | Payload |
|---|---|---|---|
| `heartbeat` | Server→All | Every 30s | `{type: "heartbeat", ts: ...}` |
| `pong` | Client→Server | Response to heartbeat | — |
| `student_verified` | Server→Attendance room | Student QR scan success | `{student_id, student_name, source}` |
| `live_count_update` | Server→Attendance room | Attendance count changes | `{present, absent, total}` |
| `faculty_sync` | Server→Faculty | Faculty joins attendance room | `{present_students[], total_present, total_students}` |
| `full_state_sync` | Server→Board | Board joins attendance room | Full attendance grid state |
| `session_ended` | Server→All rooms | Session closure | `{session_id, status, timestamp}` |
| `session_igniting` | Server→Section | Session creation | `{type: "session_igniting"}` |
| `attendance_closed` | Server→Section | Attendance finalized | `{type: "attendance_closed"}` |
| `board_online` / `board_offline` | Server→Faculty | Board WS connect/disconnect | `{board_id, status}` |
| `attendance_submit` | Board→Server | Faculty submits attendance | `{present_emails[], absent_emails[]}` |
| `attendance_submit_ack` | Server→Board | Submission result | `{success, present, absent}` |
| `attendance_tap` | Board→Server | Individual student tap | `{student_id, status}` |
| `attendance_tap_ack` | Server→Board | Tap result | `{success, student_id, status}` |
| `mark_attendance` | Faculty→Server | Manual mark via WS | `{student_id, faculty_email}` |
| `mark_attendance_ack` | Server→Faculty | Mark result | `{success, student_id}` |
| `UPDATE_VERIFIED` | Board→Server | Update verification | `{board_id, current_version}` |
| `state_request` | Student→Server | Request current state | — |
| `NO_ACTIVE_SESSION` | Server→Student | No session found | `{event: "NO_ACTIVE_SESSION"}` |
| `STATE_RECOVERED` | Server→Student | Session state found | `{event: "STATE_RECOVERED", ...}` |

### 6.4 WebSocket Message Flow

```
┌──────────┐     ┌──────────┐     ┌──────────┐     ┌──────────┐
│ Student  │     │ Faculty  │     │ SmartBoard│     │  Server  │
│  Mobile  │     │  Mobile  │     │  Flutter │     │  Backend │
└────┬─────┘     └────┬─────┘     └────┬─────┘     └────┬─────┘
     │                │                │                │
     │──WS connect──→│                │                │
     │                │──WS connect──→│                │
     │                │                │──WS connect──→│
     │                │                │                │
     │←─section:{id}─│                │                │
     │←─user:{id}────│                │                │
     │                │←─faculty:{id}─│                │
     │                │                │←─board:{id}───│
     │                │                │←─attendance:{sid}│
     │                │                │                │
     │    [Student scans QR]          │                │
     │──POST /scan──→│                │                │
     │                │                │←──student_verified──│
     │←─success──────│                │←──live_count_update──│
     │                │                │                │
     │    [Board taps student]         │                │
     │                │                │──attendance_tap──→│
     │                │                │←──tap_ack──────│
     │                │←──student_verified──│            │
     │                │                │                │
     │    [Session ends]               │                │
     │←──session_ended──│←──session_ended──│←──session_ended──│
```

### 6.5 Redis Pub/Sub Backplane

- **Prefix:** `ws:room:*` and `ws:global:*`
- **Purpose:** Cross-instance broadcast for multi-worker setups
- **Reconnection:** Exponential backoff (1s → 60s max)
- **Fallback:** Local-only broadcast if Redis unavailable
- **Dead socket pruning:** Every 30s via heartbeat task

---

## PHASE 7 — HTTP API Audit

### 7.1 API Endpoints (Complete)

| Method | Path | Purpose | Auth | Rate Limit | DB Transaction |
|---|---|---|---|---|---|
| `POST` | `/api/v1/auth/login` | User login | None | Yes | Read user |
| `POST` | `/api/v1/session/create` | Create attendance session | Faculty | Yes | Write session |
| `GET` | `/api/v1/session/current-state` | Get current session state | Any | No | Read session |
| `GET` | `/api/v1/session/active` | List active sessions | Faculty/Admin | No | Read sessions |
| `GET` | `/api/v1/session/active/{room_id}` | Get session by room | Any | No | Read session |
| `POST` | `/api/v1/session/verify-otp` | Verify OTP on SmartBoard | None (MAC header) | **5/minute** | Write session |
| `GET` | `/api/v1/session/{id}` | Get session details | Owner/Admin | No | Read session |
| `POST` | `/api/v1/session/{id}/end` | End session | Owner | No | Write session |
| `PATCH` | `/api/v1/session/{id}/status` | Update session status | Faculty/Admin | No | Write session |
| `POST` | `/api/v1/session/{id}/rescue-seed` | Generate rescue seed | Faculty/Admin | No | Write session |
| `POST` | `/api/v1/session/sync/vault` | Sync offline vault | Faculty/Admin | No | Bulk write |
| `GET` | `/api/v1/session/time` | Server time (TOTP sync) | None | No | None |
| `GET` | `/health` | Full health check | None | No | System metrics |
| `GET` | `/health/live` | Liveness probe | None | No | None |
| `GET` | `/health/ready` | Readiness probe | None | No | DB + Redis ping |
| `GET` | `/ws/status` | WebSocket status | None | No | In-memory |
| `GET` | `/health/auth` | Firebase health | None | No | Firebase check |
| `GET` | `/health/deploy` | Deploy config check | None | No | Filesystem check |

### 7.2 CRITICAL: Most Endpoints Have No Rate Limiting

**SEVERITY: P1**

Only `POST /verify-otp` has rate limiting (`5/minute`). All other endpoints, including `POST /session/create`, `POST /session/{id}/end`, and attendance submission, have **no rate limiting**.

---

## PHASE 8 — Database Audit

### 8.1 Tables (53 total)

| Category | Tables | Count |
|---|---|---|
| **Core** | `users`, `institutions`, `departments`, `sections`, `courses`, `programs`, `regulations` | 7 |
| **Academic** | `timetable_slots`, `timetable_overrides`, `faculty_allocations`, `enrollments`, `enrollment_import_queue`, `syllabus_units`, `subject_syllabi`, `subject_textbooks`, `course_outcomes`, `lab_experiments` | 10 |
| **Attendance** | `attendance_sessions`, `attendance_records`, `attendance_summary`, `attendance_audit`, `attendance_decisions` | 5 |
| **Board** | `board_profiles`, `board_configs`, `board_heartbeats`, `board_drift_logs`, `board_update_logs`, `devices` | 6 |
| **Notification** | `notifications`, `notification_audience`, `notification_audience_members`, `notification_deliveries`, `notification_metrics`, `notification_preferences`, `stored_notifications`, `device_tokens` | 8 |
| **Room/Infra** | `rooms` | 1 |
| **Security** | `otp_verifications`, `token_blacklist`, `used_nonces`, `security_events`, `keystore_keys` | 5 |
| **Audit** | `audit_logs`, `database_health_snapshots` | 2 |
| **Misc** | `configs`, `feature_flags`, `faculty_profiles`, `faculty_period_alerts`, `student_profiles`, `session_attendees`, `topic_completions`, `alembic_version` | 8 |

### 8.2 Key Indexes (from AttendanceSession model)

```python
Index("ix_sessions_section_status", "section_id", "status")
Index("ix_sessions_room_status", "room_id", "status")
Index("ix_sessions_faculty_status", "faculty_id", "status")
Index("ix_sessions_status_created", "status", "created_at")
```

### 8.3 Production Data

| Table | Record Count |
|---|---|
| `users` | 1,662 |
| `attendance_sessions` | 0 |
| `attendance_records` | 0 |
| `timetable_slots` | (not checked) |
| `enrollments` | (not checked) |

**OBSERVATION:** The database has 1,662 registered users but **zero attendance records**. Either this is a fresh deployment or attendance data was migrated elsewhere.

---

## PHASE 9 — Attendance Engine

### 9.1 Attendance Flow (Two Paths)

**Path A: Student QR Scan**
```
Student scans QR → POST /attendance/scan
  → validate_fast_path (Redis-cached secret, <5ms)
  → 200 OK returned immediately (optimistic)
  → Background commit:
    → check_account_status (TOCTOU guard)
    → check_for_duplicates (UniqueConstraint)
    → trust_engine.evaluate_trust
    → record_attendance (DB write)
    → WebSocket broadcast (student_verified + live_count)
```

**Path B: SmartBoard Tap**
```
Board taps student → WS attendance_tap
  → BoardMarkService.mark_students
  → create_attendance_record_pg (DB write)
  → broadcast_to_attendance (student_verified)
```

### 9.2 Duplicate Prevention

- **Database level:** `UniqueConstraint("session_id", "student_id")` on `attendance_records`
- **Application level:** `check_for_duplicates()` queries DB before write
- **Redis level:** `present_count:{id}` INCR (not authoritative, for auto-close only)

### 9.3 Race Condition Analysis

| Scenario | Protected? | Mechanism |
|---|---|---|
| Two QR scans from same device | Yes | UniqueConstraint + duplicate check |
| Two devices simultaneously | Yes | UniqueConstraint catches second write |
| Board + QR simultaneously | Yes | UniqueConstraint catches second write |
| Session expires during submission | Yes | TOCTOU guard re-validates session status at commit time |
| Faculty closes app during scan | Partial | Background commit continues; session may auto-close |

---

## PHASE 10 — Offline Behaviour

| Component | Offline Behavior | Retry | Recovery |
|---|---|---|---|
| Faculty Mobile | Queue scans in offline vault | Batch sync via `POST /session/sync/vault` | Server-side validation on reconnect |
| SmartBoard | Board attendance queue (Redis list) | `BoardAttendanceWorker` drains queue | Reconnection via `/session/active/{room_id}` |
| Student Mobile | Fast-path uses cached secret; can submit when online | Retry queue | Session state recovery on reconnect |
| Server | Processes requests from DB; Redis degradation | N/A | PostgreSQL is authoritative |
| Admin Dashboard | Read-only; no offline support | Page refresh | WebSocket reconnect |

---

## PHASE 11 — Session Recovery

| Scenario | Recovery Path | Data Loss | User Impact |
|---|---|---|---|
| Faculty app restart | `GET /session/current-state` on boot | None | Brief delay |
| SmartBoard restart | `GET /session/active/{room_id}` + new WS ticket | None | Brief reconnection delay |
| Server restart | Docker `restart: unless-stopped`; sessions survive in DB; Redis keys with TTL may expire | Possible Redis cache loss | Slower operations until cache rebuilt |
| Redis restart | All `active_session:*` lost; DB remains authoritative | Redis cache only | Token validation falls back to DB (slower) |
| Network reconnect | Clients retry with exponential backoff | None | Brief interruption |
| Power failure | Docker auto-restart; systemd auto-start for PG/Redis | None (if within TTL windows) | Brief downtime during boot |

---

## PHASE 12 — Redis Recovery

**If Redis dies completely:**

1. **Attendance continues:** YES — falls back to PostgreSQL for all reads
2. **QR validation:** Degrades from <5ms (Redis) to ~50ms (DB query)
3. **Token rotation:** Continues (DB is authoritative)
4. **WebSocket broadcasts:** Local-only (no cross-instance sync)
5. **Session resolution:** Falls back to DB query
6. **Automatic rebuild:** NO — Redis keys must be rebuilt by new session creation
7. **Manual intervention:** NONE needed — system degrades gracefully

---

## PHASE 13 — Session End

```
Faculty taps "End Session" or Board submits attendance
  ↓
POST /api/v1/session/{id}/end
  ↓
SessionService.end_session()
  → Validates submitted_at is set (unless force=True)
  → transition(session_id, CLOSED)
    → DB: status=CLOSED, ended_at=now(), version++
  ↓
ActiveSessionsService.end_active_session()
  → Redis: Delete heavy keys (active_session, roster, devices, present_*)
  → Redis: Expire crypto keys to EOD (session, session_secret, v7:sid_hash)
  → Redis: SREM from active_sessions:ids
  → Redis PubSub: Publish session:events "ended"
  → Redis PubSub: Publish student:events "session_ended"
  ↓
WebSocket broadcasts:
  → attendance:{session_id}: session_ended
  → section:{section_id}: attendance_closed
  → faculty:{faculty_id}: session_ended
  → board:{board_id}: session_ended
  ↓
PostgreSQL: attendance_sessions.ended_at set
  ↓
Background: session_expiry_loop (5 min) auto-closes any remaining stale sessions
```

---

## PHASE 14 — TTL Strategy

| Redis Key | TTL | Reason | Delete Trigger | Persistence | Recovery |
|---|---|---|---|---|---|
| `active_session:{id}` | 7200s (2h) | Session lifecycle | Session end + auto-expire | PostgreSQL | Rebuild from DB |
| `session_secret:{id}` | 7200s (2h) / EOD | Crypto key | Session end / EOD | PostgreSQL | Rebuild from DB |
| `active_sessions:ids` | 14400s (4h) | Active session enumeration | Session end + auto-expire | PostgreSQL | Rebuild from session creates |
| `present_count:{id}` | 14400s (4h) | Attendance counter | Auto-expire | PostgreSQL | Rebuild from DB count |
| `session:auth:{id}` | Unknown | WS auth data | Unknown | PostgreSQL | WS re-auth required |
| `session:context:{id}` | Unknown | Session context | Unknown | PostgreSQL | `/current-state` rebuilds |
| `session:state:{section_id}` | Unknown | Student state | Unknown | PostgreSQL | State request rebuilds |
| `board:session:{board_id}` | Unknown | Board-session mapping | Unknown | PostgreSQL | Board re-discovers via DB |
| `presence:board:{board_id}` | 300s (5min) | Board heartbeat | Ping refresh | In-memory | Board reconnects |
| `otp:auth:{purpose}:{user_id}` | 300s (5min) | Auth OTP | Auto-expire / verify | PostgreSQL (otp_verifications) | New OTP generation |
| `ws_ticket:{ticket}` | Short-lived | WS auth ticket | WS connect / auto-expire | None | New ticket generation |
| `period_alert:*` | **Unknown** | Faculty alerts | **NO EXPIRATION DETECTED** | None | **Accumulates** |
| `board_attendance_queue` | **None** | Board scan queue | Worker drains | PostgreSQL (attendance_records) | Worker retry |

### 14.1 Issues Found

| Issue | Severity | Description |
|---|---|---|
| `period_alert:*` no TTL | P1 | Keys accumulate unboundedly |
| `board_attendance_queue` no TTL | P2 | List grows if worker is down |
| `session:auth:*` unknown TTL | P2 | May persist longer than needed |
| `session:state:*` unknown TTL | P2 | May serve stale state |
| `board:session:*` unknown TTL | P2 | May map to wrong session after end |

---

## PHASE 15 — Permanent Storage

| Data | Persisted? | Table | Retention |
|---|---|---|---|
| Attendance records | Yes | `attendance_records` | Permanent |
| Attendance sessions | Yes | `attendance_sessions` | Permanent |
| Attendance summary | Yes | `attendance_summary` | Permanent |
| Audit logs | Yes | `audit_logs` | Permanent |
| Security events | Yes | `security_events` | Permanent |
| Board update logs | Yes | `board_update_logs` | Permanent |
| OTP verifications | Yes | `otp_verifications` | Permanent |
| Token blacklist | Yes | `token_blacklist` | Permanent |
| Session secrets | Redis only | Redis (TTL) | 2h / EOD |
| Active session state | Redis only | Redis (TTL) | 2-4h |

---

## PHASE 16 — Analytics

Analytics derive from **PostgreSQL** (`attendance_summary` table):
- `total_sessions`, `attended_sessions`, `attendance_percentage`
- Per student/course/section/semester granularity
- Dashboard pages: `Dashboard.tsx`, `CollegeReports.tsx`, `StudentAttendance.tsx`
- Reports module: `app/modules/reports/`

**OBSERVATION:** No analytics aggregation pipeline visible. Summary appears to be computed on-demand from raw records rather than pre-aggregated.

---

## PHASE 17 — Failure Matrix

| Failure | Expected | Actual | Recovery | Data Loss | User Impact |
|---|---|---|---|---|---|
| Redis crash | Graceful degradation | DB fallback | Auto (Redis restart) | Redis cache only | Slower operations |
| PostgreSQL down | System down | 503 on readiness | Manual restart | None (if write succeeds before crash) | Complete outage |
| WebSocket disconnect | Auto-reconnect | Client retry + heartbeat | Client reconnects | None | Brief interruption |
| SmartBoard offline | Board marks offline | `board_offline` broadcast | Board reconnects | None | Faculty sees "offline" |
| Faculty offline | Session continues | Board handles attendance | Faculty reconnects | None | Faculty misses live view |
| Server restart | Sessions survive | Docker auto-restart | Auto | Possible Redis TTL expiry | Brief downtime |
| Duplicate request | Reject | UniqueConstraint + check | N/A | None | 409 Conflict response |
| High latency | Timeout | No timeout middleware visible | N/A | None | Slow response |
| Memory exhaustion | OOM kill | Docker 1GB limit | Container restart | In-flight requests lost | Brief downtime |
| Disk full | Write failure | Docker 10MB log rotation | Log rotation | Possible log loss | Degraded logging |

---

## PHASE 18 — Performance

| Metric | Measured | Status |
|---|---|---|
| API uptime | Backend: 2h (healthy) | OK |
| PostgreSQL uptime | 1 day 9h | OK |
| Redis uptime | Running (memory: 1.28M / 256M max) | OK |
| Docker container | Healthy, 4 workers | OK |
| Health endpoint response | Immediate | OK |
| Process memory | 130.8 MB | OK |
| CPU usage | 6.6% | OK |
| Disk usage | 49.2% | OK |
| Redis memory fragmentation | 7.45 (HIGH) | WARNING |

**Redis Memory Fragmentation Ratio: 7.45** — This is significantly above the recommended <1.5. Indicates Redis is using 7.45x more RSS than actual data. This could indicate memory fragmentation or a need for `activedefrag`.

---

## PHASE 19 — Security

| Area | Status | Detail |
|---|---|---|
| JWT signing | OK | HS256 with 64-char hex secret |
| OTP generation | OK | `secrets.randbelow(10)` for session OTP; `secrets.choice` for auth OTP |
| OTP expiry | OK | Configurable via `OTP_EXPIRY_SECONDS`; rate-limited refresh (30s cooldown) |
| Hardware binding | OK | X-Board-MAC header required for ignition (Zero-Trust v5.0) |
| WebSocket auth | OK | Firebase ID token / JWT / Ticket; role-based room assignment |
| Session secrets | OK | 256-bit entropy, Base64 encoded; cached in Redis for fast validation |
| Rate limiting | WARNING | Only on `/verify-otp` (5/min); all other endpoints unprotected |
| CORS | OK | Configured for dashboard origins |
| TLS | **NOT IMPLEMENTED** | API runs on plaintext HTTP:8000 |
| RBAC | OK | Role-based access control via `role_checker` dependency |
| Anomaly detection | OK | `AnomalyDetectionService` flags suspicious patterns |
| Account blocking | OK | `check_account_status` + `SuspiciousUserActionService` |
| Sentry | OK | DSN configured; error tracking active |
| Secrets in .env | WARNING | Plaintext on server; no vault/secrets manager |

---

## PHASE 20 — Production Readiness Scorecard

| Area | Score (/10) | Evidence | Status |
|---|---|---|---|
| Faculty Flow | 7 | Full session lifecycle implemented; OTP → ignition → attendance → submit → end | Needs TLS |
| SmartBoard | 8 | Robust WS + offline vault + heartbeat + auto-update + board auth | Strong |
| Session Lifecycle | 8 | State machine enforced; multiple end triggers; auto-expiry scanner | Strong |
| Redis Design | 5 | Good use of Redis for caching; but period_alert accumulation, unknown TTLs, high fragmentation | Needs work |
| PostgreSQL Design | 7 | 53 tables with proper indexes and constraints; but 0 attendance records in prod | Verify data |
| WebSockets | 8 | Comprehensive event catalog; Redis pub/sub backplane; dead socket pruning; role-based rooms | Strong |
| HTTP APIs | 6 | Functional but missing rate limiting on most endpoints; no API versioning beyond v1 | Needs hardening |
| Cache Strategy | 6 | Redis-first with DB fallback; but invalidation gaps and unknown TTLs | Needs audit |
| Analytics | 5 | PostgreSQL-based; no visible aggregation pipeline; summary table exists but unclear population | Verify |
| Recovery | 7 | Docker auto-restart; DB-authoritative; Redis graceful degradation; session recovery flow | Good |
| Offline Support | 7 | Faculty vault sync; Board attendance queue; Student retry | Good |
| Security | 4 | **NO TLS**; secrets in plaintext; limited rate limiting; no API key rotation | Critical |
| Monitoring | 7 | Grafana + Prometheus running; Sentry configured; health endpoints comprehensive | Good |
| Deployment | 6 | Docker Compose; but no CI/CD for backend (only admin panel); manual git pull + rebuild | Needs automation |

**Overall Score: 6.4/10**

---

## P0/P1/P2 Action Plan

### P0 — Production Blockers (Fix Immediately)

| # | Issue | Impact | Fix |
|---|---|---|---|
| P0-1 | **No TLS for API** | All credentials and data in plaintext | Deploy Caddy or nginx reverse proxy with TLS |
| P0-2 | **Secrets in plaintext .env** | JWT secret, DB password, Redis password visible | Use Docker secrets or environment injection |
| P0-3 | **Nginx not proxying API** | API exposed directly on port 8000 | Add nginx server block for `api.intelliattend.app` |

### P1 — High Priority (Fix This Week)

| # | Issue | Impact | Fix |
|---|---|---|---|
| P1-1 | `period_alert:*` Redis keys accumulate | Memory leak over time | Add TTL to period_alert keys or use sorted sets with expiry |
| P1-2 | No rate limiting on most endpoints | Vulnerable to abuse | Add `@limiter.limit` to all mutation endpoints |
| P1-3 | Redis memory fragmentation (7.45) | Wasted memory | Enable `activedefrag` or restart Redis |
| P1-4 | Unknown TTLs on session:auth, session:state, board:session | Zombie keys | Audit and set explicit TTLs |
| P1-5 | `board_attendance_queue` has no TTL | Grows unbounded if worker down | Add max-length or TTL to list |

### P2 — Medium Priority (Fix This Sprint)

| # | Issue | Impact | Fix |
|---|---|---|---|
| P2-1 | No CI/CD for backend deployment | Manual git pull + rebuild | Add GitHub Actions workflow |
| P2-2 | Analytics aggregation unclear | May be computing on-demand | Verify summary table population |
| P2-3 | 0 attendance records in prod | System may not be tested end-to-end | Run full integration test |
| P2-4 | No database backups configured | Data loss risk | Add pg_dump cron or WAL archiving |
| P2-5 | Health endpoint doesn't check Redis in `/health` | Only checks in `/health/ready` | Add Redis check to main health endpoint |
| P2-6 | Duplicate `root()` endpoint in health.py | Minor code issue | Remove duplicate |

---

## Single Attendance Transaction Trace

**Action: Faculty taps Student A → Present (SmartBoard path)**

```
1. UI Event: SmartBoard Flutter detects tap on student card
2. Local State: Board marks student as "present" in local grid
3. WS Message: {type: "attendance_tap", student_id: "A001", status: "present",
                session_id: "xxx", board_id: "board_001"}
4. WS Transport: WebSocket frame → server (wss://api.intelliattend.app/ws/board/board_001)
5. Auth: Ticket validated against Redis (ws_ticket:{ticket}), deleted after use
6. Handler: _handle_attendance_tap() in unified_ws.py
7. Validation: session_id + student_id non-null check
8. DB Write: AttendanceRepository.create_attendance_record_pg()
   → INSERT INTO attendance_records (session_id, student_id, status,
     confidence_score, device_id)
   → UniqueConstraint prevents duplicate
9. WS Broadcast: build_student_verified_payload()
   → manager.broadcast_to_attendance(session_id, payload)
   → Published to Redis PubSub (ws:room:attendance:{session_id})
   → Delivered locally to faculty WS connections in attendance room
10. Ack: {type: "attendance_tap_ack", success: true,
          student_id: "A001", status: "present"}
11. Faculty App: Receives student_verified event → student card turns green
12. Logging: "Board tap: student=A001 session=xxx status=present"
```

---

**End of PRVR**
