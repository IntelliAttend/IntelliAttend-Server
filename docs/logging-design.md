# Logging System Redesign — Session Lifecycle Tracing

## Why Change?

Currently, debugging a session requires grepping for `student_id` or `session_id` across 80+ files, with each module inventing its own log format. There is no way to view a **single session's full timeline** — from faculty ignition → board preflight → student scan → Gate decisions → attendance marked — in chronological order.

## Design Goals

1. **Every log line for a session carries session_id, section_id, faculty_id** — so one grep shows the full timeline
2. **Standard event taxonomy** — filter by event type (SCAN_RECEIVED, GATE_PASSED, ATTENDANCE_MARKED, etc.)
3. **Zero effort for developers** — DomainLogger auto-attaches the active context
4. **Backward compatible** — all existing logs still work, we just layer on top

---

## 1. DomainLogger — Core Class

A wrapper that auto-injects domain context into every log line.

```python
# Usage:
logger = DomainLogger(__name__, domain="SCAN", session_id=sid, faculty_id=fid)
logger.event("GATE_2c", result="PASSED", student_id=uid, gate_ms=42)
logger.info("Checking geofence...")  # still gets context auto-attached
```

### Produces (dev format):
```
2026-06-10 11:22:39 [SCAN]       session=d9313bd  section=CSE-AIML-A  faculty=fac03  |  GATE_2c       student=n7EnoQm2...  result=PASSED  gate_ms=42
2026-06-10 11:22:40 [SCAN]       session=d9313bd  section=CSE-AIML-A  faculty=fac03  |  INFO          Checking geofence...
```

### Produces (JSON / production):
```json
{
  "timestamp": "2026-06-10 11:22:39",
  "domain": "SCAN",
  "event": "GATE_2c",
  "session_id": "d9313bd",
  "section_id": "CSE-AIML-A",
  "faculty_id": "fac03",
  "student_id": "n7EnoQm2...",
  "result": "PASSED",
  "gate_ms": 42,
  "trace_id": "..."
}
```

---

## 2. Event Taxonomy

Every significant action gets a standardized event name:

### Session Lifecycle (`SESSION` domain)
| Event | When | Payload |
|-------|------|---------|
| `SESSION_START_REQUESTED` | Faculty clicks start | faculty_id, board_id, section_id |
| `SESSION_PREFLIGHT` | Board preflight check | board_id, session_id, preflight_status |
| `OTP_GENERATED` | OTP created on board | session_id |
| `OTP_VERIFIED` | Faculty enters OTP | session_id, faculty_id |
| `SESSION_ACTIVATED` | Session goes LIVE | session_id, board_id, roster_size, device_count |
| `SESSION_ENDED` | Session closes | session_id, reason, present_count |
| `SESSION_EXPIRED` | TTL expiry | session_id |

### Scan Lifecycle (`SCAN` domain)
| Event | When | Payload |
|-------|------|---------|
| `SCAN_RECEIVED` | Request arrives | student_id, session_id, is_v7, offline |
| `QR_DECODED` | QR payload parsed | student_id, payload_len, has_sig |
| `ECDSA_VERIFIED` | Signature check done | student_id, sig_valid |
| `GATE_0` | Legacy client check | student_id, result |
| `GATE_1` | HMAC-TOTP QR binding | student_id, session_resolved, half1_found |
| `GATE_2a` | Anti-proxy fence | student_id, concurrency_ok |
| `GATE_2b` | Rooted device check | student_id, is_rooted, result |
| `GATE_2c` | Device fingerprint | student_id, expected_fp, got_fp, result |
| `GATE_2d` | Clock drift check | student_id, drift_ms, result |
| `GATE_3` | GPS geofence | student_id, distance_m, accuracy_m, result |
| `ATTENDANCE_MARKED` | Scan accepted | student_id, trust_score, flags |
| `ATTENDANCE_REJECTED` | Scan rejected | student_id, reason, gate |

### Board Lifecycle (`BOARD` domain)
| Event | When | Payload |
|-------|------|---------|
| `BOARD_HEARTBEAT` | Board ping | board_id, session_id |
| `BOARD_CONNECTED` | Board comes online | board_id, ip |
| `BOARD_DISCONNECTED` | Board goes offline | board_id, last_seen |
| `QR_RENDERED` | QR shown on board | session_id, board_id |

### Auth Lifecycle (`AUTH` domain)
| Event | When | Payload |
|-------|------|---------|
| `LOGIN_SUCCESS` | User logs in | user_id, role |
| `LOGIN_FAILED` | Wrong credentials | user_id, reason |
| `TOKEN_REFRESHED` | Token rotated | user_id |
| `SESSION_EXPIRED` | Auth session expired | user_id |

---

## 3. Context Propagation

### Per-Request Context (via contextvars)

The `DomainContext` carries the active domain context for the current request:

```python
class DomainContext:
    session_id: str | None = None
    section_id: str | None = None
    faculty_id: str | None = None
    student_id: str | None = None
    board_id: str | None = None
    domain: str | None = None

# contextvars.ContextVar("domain_context")
```

Middleware sets `domain` from the URL category. Service functions extend it as they resolve the entities. The DomainLogger reads from this context var if no explicit context is passed.

### Flow

```
HTTP Request
  │
  ▼
trace_id_middleware          → sets trace_id contextvar
  │
  ▼
log_request_middleware       → sets domain from URL (e.g. "ATTEND")
  │
  ▼
Route handler (attendance.py)
  │  sets student_id from auth token
  │  sets session_id from request body
  ▼
student_scan_service.py
  │  DomainLogger reads context → auto-attaches to every log line
  │  .event("GATE_2c", result="PASSED") → event + current context
  ▼
Response
```

---

## 4. Log Format (Dev Mode)

```
{timestamp} [{domain:>8}]  {ctx_fields}  |  {event:<12}  {key=val  key=val ...}
```

Fixed-width columns for easy visual scanning:
- Timestamp: `2026-06-10 11:22:39`
- Domain: right-aligned, 8 chars: `[   SCAN]`
- Context fields: `session=xxx  section=xxx  fac=xxx`
- Separator: `|`
- Event name: left-aligned, 12 chars: `GATE_2c     `
- Key-value pairs: `student=xxx  result=PASSED  gate_ms=42`

### Real Example
```
2026-06-10 11:22:39 [   SCAN]  session=d9313bd  section=CSE-AIML-A  fac=fac03  |  SCAN_RECEIVED  student=n7EnoQm2...  is_v7=True  offline=False
2026-06-10 11:22:39 [   SCAN]  session=d9313bd  section=CSE-AIML-A  fac=fac03  |  QR_DECODED     student=n7EnoQm2...  payload_len=27  has_sig=True
2026-06-10 11:22:39 [   SCAN]  session=d9313bd  section=CSE-AIML-A  fac=fac03  |  GATE_0         student=n7EnoQm2...  result=SKIPPED  reason=legacy_client
2026-06-10 11:22:39 [   SCAN]  session=d9313bd  section=CSE-AIML-A  fac=fac03  |  GATE_1         student=n7EnoQm2...  result=PASSED  half1_found=True
2026-06-10 11:22:39 [   SCAN]  session=d9313bd  section=CSE-AIML-A  fac=fac03  |  GATE_2c        student=n7EnoQm2...  result=PASSED  device_match=True
2026-06-10 11:22:39 [   SCAN]  session=d9313bd  section=CSE-AIML-A  fac=fac03  |  ATTENDANCE_MARKED  student=n7EnoQm2...  trust_score=85  flags=[]
```

---

## 5. Implementation Plan

### Phase 1: Core Infrastructure
1. Add `TimedRotatingFileHandler` to `setup_logging()` — daily rotation, 30-day retention
2. Create `DomainLogger` class in `app/core/logging.py`
3. Create `DomainContext` with `contextvars` for automatic context propagation
4. Add `LoggerAdapter`-style wrapper that merges context into every record

### Phase 2: Middleware Integration
5. Update `log_request_middleware` to set initial domain context
6. Auto-detect session_id, student_id from request path/headers/body where possible

### Phase 3: Service Layer Refactor
7. Rewrite `student_scan_service.py` gates to use `.event()` calls
8. Rewrite `ignition_service.py` lifecycle events
9. Rewrite `board_attendance_worker.py` events
10. Add context setters in route handlers before calling services

### Phase 4: Migration
11. Migrate remaining services (auth, faculty, admin)
12. Drop old-format log calls as we touch each file

---

## 6. Files to Modify

| File | Change |
|------|--------|
| `app/core/logging.py` | Add DomainLogger, DomainContext, TimedRotatingFileHandler, new formatter |
| `main.py` | Update middleware to set domain context |
| `app/services/auth/ignition_service.py` | Replace logger with DomainLogger, add .event() calls |
| `app/services/attendance/student_scan_service.py` | Replace Gate log lines with .event() calls |
| `app/services/board/board_attendance_worker.py` | Add .event() calls for board lifecycle |
| `app/services/auth/session_service.py` | Add .event() calls for session lifecycle |
| `app/api/v2/attendance.py` | Set student_id, session_id context before calling service |
| `app/api/v1/faculty.py` | Set faculty_id, section_id context |
| `app/api/v1/board.py` | Set board_id, session_id context |

---

## 7. Example: Before vs After

### Before (current)
```
2026-06-10 11:22:39 - app.api.v2.attendance - [trace] - INFO - V2 scan received: student=n7EnoQm2... session=57ce0d4f5bd7 is_v7=True offline=False
2026-06-10 11:22:39 - app.services.student_scan_service - [trace] - WARNING - Gate 0 SKIPPED: student=n7EnoQm2... pre-2.0.0 legacy client
2026-06-10 11:22:39 - app.services.student_scan_service - [trace] - INFO - Gate 1: session=xxx half1_found=True hw_id_found=True
2026-06-10 11:22:39 - app.services.student_scan_service - [trace] - INFO - Gate 1 PASSED: student=n7EnoQm2...
2026-06-10 11:22:39 - app.services.student_scan_service - [trace] - WARNING - Gate 2c REJECTED: student=n7EnoQm2... device not in devices:xxx
```

### After (new)
```
2026-06-10 11:22:39 [   SCAN]  session=d9313bd  section=CSE-AIML-A  fac=fac03  |  SCAN_RECEIVED  student=n7EnoQm2...  is_v7=True  offline=False
2026-06-10 11:22:39 [   SCAN]  session=d9313bd  section=CSE-AIML-A  fac=fac03  |  GATE_0         student=n7EnoQm2...  result=SKIPPED  reason=legacy_client
2026-06-10 11:22:39 [   SCAN]  session=d9313bd  section=CSE-AIML-A  fac=fac03  |  GATE_1         student=n7EnoQm2...  result=PASSED  half1=True  hw_id=True
2026-06-10 11:22:39 [   SCAN]  session=d9313bd  section=CSE-AIML-A  fac=fac03  |  GATE_2c        student=n7EnoQm2...  result=REJECTED  reason=DEVICE_UNREGISTERED
```

The key difference: **every single line** has `session=d9313bd  section=CSE-AIML-A  fac=fac03` — so one grep gives you the full timeline, and events are filterable by name.
