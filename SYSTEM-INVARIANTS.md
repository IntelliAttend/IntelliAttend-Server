# System Invariants

**Date:** July 22, 2026
**Auditor:** Engineering Validation Program (EVP) — Stage 1
**Purpose:** Non-negotiable rules the system must never violate. Every engineer must know these. When someone changes code, they must prove they didn't violate an invariant.

---

## Invariant #1: One ACTIVE Session Per Room

```
INV-01: Only one ACTIVE session may exist per room at any time.
```

| Property | Value |
|---|---|
| **Owner** | `SessionService.create_session()` |
| **Enforcement** | `ScheduleService.validate_session_start()` checks for existing active session in room |
| **Code** | `app/services/session_service.py:create_session()` — returns existing session if one exists |
| **Violation Impact** | Duplicate OTPs, confused SmartBoards, split attendance |
| **Detection** | Query: `SELECT COUNT(*) FROM attendance_sessions WHERE room_id=X AND status='active'` |
| **Test** | Create two sessions for same room simultaneously; second should return existing |

---

## Invariant #2: Attendance Requires Session

```
INV-02: An attendance record cannot exist without a valid session.
```

| Property | Value |
|---|---|
| **Owner** | `AttendanceRepository` |
| **Enforcement** | PostgreSQL ForeignKey(`session_id`) → `attendance_sessions.id` with `ON DELETE RESTRICT` |
| **Code** | `app/models/attendance_session.py:AttendanceRecord.session_id` |
| **Violation Impact** | Orphaned records, broken analytics, referential integrity failure |
| **Detection** | Query: `SELECT COUNT(*) FROM attendance_records ar LEFT JOIN attendance_sessions a ON ar.session_id=a.id WHERE a.id IS NULL` |
| **Test** | Insert record with non-existent session_id → should fail with FK violation |

---

## Invariant #3: Monotonic Version

```
INV-03: Session version only increases. It never decreases or resets.
```

| Property | Value |
|---|---|
| **Owner** | `SessionService.transition()` |
| **Enforcement** | `session.version += 1` on every state transition |
| **Code** | `app/services/session_service.py:transition()` — line: `session.version += 1` |
| **Violation Impact** | State corruption, optimistic lock failure, stale reads |
| **Detection** | Query: `SELECT id, version FROM attendance_sessions WHERE version < (SELECT MAX(version) FROM attendance_sessions)` |
| **Test** | Transition session 3 times; version should be 3 |

---

## Invariant #4: Redis Is Ephemeral

```
INV-04: Redis never owns permanent data. All critical data must persist to PostgreSQL.
```

| Property | Value |
|---|---|
| **Owner** | All Redis-using services |
| **Enforcement** | All writes go to PG first; Redis is cache-only |
| **Code** | System-wide pattern: PG INSERT → Redis SET |
| **Violation Impact** | Data loss on Redis restart; state corruption |
| **Detection** | Redis restart should not lose any permanent data |
| **Test** | Restart Redis during active session; all data should be recoverable from PG |

---

## Invariant #5: PostgreSQL Is Authoritative

```
INV-05: PostgreSQL is always the source of truth. Redis is acceleration only.
```

| Property | Value |
|---|---|
| **Owner** | System-wide |
| **Enforcement** | All critical reads fall back to PG when Redis unavailable |
| **Code** | Every Redis read has a PG fallback path |
| **Violation Impact** | State divergence between Redis and PG |
| **Detection** | Compare Redis session count with PG active session count |
| **Test** | Kill Redis; system should continue operating (slower) via PG |

---

## Invariant #6: Attendance Immutability

```
INV-06: Attendance records are immutable once written. They cannot be updated or deleted.
```

| Property | Value |
|---|---|
| **Owner** | `AttendanceRepository` |
| **Enforcement** | No UPDATE/DELETE operations on `attendance_records` table |
| **Code** | `app/repositories/attendance_repository.py` — only INSERT operations |
| **Violation Impact** | Audit trail corruption, compliance failure |
| **Detection** | Query: `SELECT COUNT(*) FROM pg_stat_user_tables WHERE relname='attendance_records' AND n_tup_upd > 0` |
| **Test** | Attempt UPDATE on attendance_records → should be blocked |

---

## Invariant #7: Closed Is Terminal

```
INV-07: Session status CLOSED is a terminal state. It never transitions to any other state.
```

| Property | Value |
|---|---|
| **Owner** | `SessionStatus` state machine |
| **Enforcement** | `VALID_TRANSITIONS[CLOSED] = []` — empty list |
| **Code** | `app/core/constants.py:SessionStatus` |
| **Violation Impact** | Ghost sessions, duplicate attendance, state machine corruption |
| **Detection** | Any transition from CLOSED should raise ValueError |
| **Test** | Call `transition(session_id, "ACTIVE")` on CLOSED session → should fail |

---

## Invariant #8: OTP Expiry

```
INV-08: OTP expires after OTP_EXPIRY_SECONDS (300 seconds default). Expired OTPs are rejected.
```

| Property | Value |
|---|---|
| **Owner** | `OTPService` |
| **Enforcement** | Redis SETEX with TTL; verify_otp checks expiry |
| **Code** | `app/services/auth/otp_service.py:generate_otp()` — `setex(redis_key, OTP_TTL_SECONDS, payload)` |
| **Violation Impact** | Stale OTP reuse, security breach |
| **Detection** | OTP key should not exist after TTL |
| **Test** | Generate OTP, wait 301s, attempt verify → should fail |

---

## Invariant #9: Board Presence Auto-Expire

```
INV-09: Board presence expires automatically after 300 seconds without a heartbeat ping.
```

| Property | Value |
|---|---|
| **Owner** | Board WS handler |
| **Enforcement** | Redis SETEX `presence:board:{id}` with TTL 300s; ping refreshes TTL |
| **Code** | `app/api/v1/unified_ws.py:board_websocket()` — `setex(presence_key, 300, ...)` |
| **Violation Impact** | Ghost board connections, stale "online" status |
| **Detection** | Board presence key should not exist if board is offline |
| **Test** | Connect board, kill board, wait 301s, check key → should be gone |

---

## Invariant #10: Audit Trail

```
INV-10: Every attendance submission creates an audit trail in the database.
```

| Property | Value |
|---|---|
| **Owner** | `AttendanceRepository` + optional `audit_logs` |
| **Enforcement** | PG INSERT on every attendance mark |
| **Code** | `app/repositories/attendance_repository.py:create_attendance_record_pg()` |
| **Violation Impact** | Compliance failure, no traceability |
| **Detection** | Query: `SELECT COUNT(DISTINCT session_id) FROM attendance_records` should match `SELECT COUNT(*) FROM attendance_sessions WHERE submitted_at IS NOT NULL` |
| **Test** | Mark attendance → verify record exists in PG |

---

## Invariant #11: Secret Non-Transmission

```
INV-11: Session secret is never transmitted in plaintext over the network.
```

| Property | Value |
|---|---|
| **Owner** | Session API + WS handlers |
| **Enforcement** | Secret cached in Redis; only HMAC/token sent to clients |
| **Code** | `app/services/session_service.py:create_session()` — secret stored in Redis, not returned in response |
| **Violation Impact** | Credential leak, session hijacking |
| **Detection** | API responses should never contain `session_secret` |
| **Test** | Capture all API responses; verify no plaintext secret |

---

## Invariant #12: Single Board Connection

```
INV-12: Only one WebSocket connection per board per session is active at any time.
```

| Property | Value |
|---|---|
| **Owner** | WS manager |
| **Enforcement** | Board WS handler replaces stale connections |
| **Code** | `app/services/system/websocket_manager.py:ConnectionManager` — replaces old socket |
| **Violation Impact** | Split-brain attendance updates, duplicate broadcasts |
| **Detection** | `WS /ws/status` should show max 1 connection per board |
| **Test** | Connect board twice; first connection should be replaced |

---

## Invariant Checklist for Code Changes

When modifying any code, verify:

```
□ INV-01: Did I introduce a way to create multiple active sessions per room?
□ INV-02: Did I break the foreign key relationship between attendance_records and sessions?
□ INV-03: Did I change how session version is incremented?
□ INV-04: Did I store permanent data only in Redis (not PG)?
□ INV-05: Did I make Redis the authoritative source for any critical data?
□ INV-06: Did I add UPDATE/DELETE operations on attendance_records?
□ INV-07: Did I add a transition FROM the CLOSED state?
□ INV-08: Did I change OTP expiry behavior?
□ INV-09: Did I change board presence TTL or heartbeat logic?
□ INV-10: Did I bypass the audit trail for attendance submissions?
□ INV-11: Did I expose session_secret in any API response?
□ INV-12: Did I allow multiple board connections without replacing stale ones?
```

If any answer is "yes" — the change requires architecture review before merge.
