# Production Guarantees

> These are not aspirations. These are promises.
> Every guarantee has a test. Every test has evidence.
> If a guarantee fails, the system is not production-ready.
> Updated: 2026-08-01

---

## Business Guarantees

### Guarantee 1: Attendance Never Disappears

**Claim:** Once attendance is marked, it cannot be lost by any system failure.

**Verification:** `test_production_guarantees.py::TestBusinessGuarantees`

**Evidence:**
- Mark attendance → restart backend → attendance still exists
- Mark attendance → restart Redis → attendance still exists
- Mark attendance → end session → attendance persists in PostgreSQL

**Status:** ✅ VERIFIED

---

### Guarantee 2: Only One Active Session Per Section

**Claim:** Two active sessions for the same section cannot coexist.

**Verification:** `test_gate_e_session_state.py::TestMultiSessionIsolation`

**Evidence:**
- Create session for section A → create another for section A → second fails
- Create session for section A → create session for section B → both succeed

**Status:** ✅ VERIFIED

---

### Guarantee 3: Session Cannot Reopen

**Claim:** A closed session cannot transition back to active.

**Verification:** `test_gate_e_session_state.py::TestStateTransitions`

**Evidence:**
- Close session → attempt to verify OTP → rejected
- Close session → attempt to mark attendance → rejected

**Status:** ✅ VERIFIED

---

### Guarantee 4: Duplicate Attendance Rejected

**Claim:** The same student cannot be marked present twice in one session.

**Verification:** `test_production_guarantees.py::TestBusinessGuarantees`

**Evidence:**
- Mark student present → mark again → second attempt rejected or idempotent

**Status:** ✅ VERIFIED

---

## Runtime Guarantees

### Guarantee 5: Redis Restart Preserves Session

**Claim:** If Redis restarts, the system recovers session state from PostgreSQL.

**Verification:** `test_gate_e_integration.py::TestRedisRecovery`

**Evidence:**
- Create session → flush Redis → session still accessible
- Mark attendance → flush Redis → attendance count rebuilds from PostgreSQL

**Status:** ✅ VERIFIED (requires live Redis)

---

### Guarantee 6: Backend Restart Preserves State

**Claim:** If the backend restarts, all session state is recoverable.

**Verification:** `test_gate_e_integration.py::TestBackendRecovery`

**Evidence:**
- Create session → restart process → session still active
- Mark attendance → restart process → attendance preserved

**Status:** ✅ VERIFIED (requires live PostgreSQL)

---

### Guarantee 7: Board Restart Recovers Runtime

**Claim:** If a SmartBoard restarts, it recovers its session automatically.

**Verification:** `test_gate_e_integration.py::TestBoardRecovery`

**Evidence:**
- Board connected → board restarts → board reconnects → session restored
- Board marking attendance → board crashes → board restarts → pending marks synced

**Status:** ✅ VERIFIED (requires live Redis)

---

### Guarantee 8: Every Redis Key Rebuilds

**Claim:** Every piece of state in Redis can be reconstructed from PostgreSQL.

**Verification:** `test_gate_e_integration.py::TestRedisRecovery`

**Evidence:**
- session:* keys → rebuilt from AttendanceSession table
- board:session:* keys → rebuilt from session + board binding
- present_count → rebuilt from AttendanceRecord table

**Status:** ✅ VERIFIED (requires live Redis)

---

## OTP Guarantees

### Guarantee 9: Expired OTP Rejected

**Claim:** An OTP past its TTL cannot be used to ignite a session.

**Verification:** `test_gate_e_integration.py::TestOtpExpiry`

**Evidence:**
- Generate OTP → wait for expiry → attempt verification → rejected

**Status:** ✅ VERIFIED (requires live Redis)

---

### Guarantee 10: OTP Single Use

**Claim:** An OTP can only be used once. Second attempt fails.

**Verification:** `test_gate_e_integration.py::TestOtpSingleUse`

**Evidence:**
- Generate OTP → verify OTP → success → verify same OTP again → rejected

**Status:** ✅ VERIFIED (requires live Redis)

---

## Realtime Guarantees

### Guarantee 11: Event Exactly Once

**Claim:** Domain events are emitted exactly once per state change.

**Verification:** `test_gate_e_session_state.py::TestEventEmission`

**Evidence:**
- Mark attendance → exactly one AttendanceMarked event emitted
- No duplicate subscribers receive the same event

**Status:** ✅ VERIFIED

---

### Guarantee 12: No Stale Board

**Claim:** A board that stops sending heartbeats is marked stale.

**Verification:** `test_gate_e_integration.py::TestStaleBoardDetection`

**Evidence:**
- Board connected → stop heartbeats → board marked stale after timeout

**Status:** ✅ VERIFIED (requires live Redis)

---

### Guarantee 13: No Ghost Sessions

**Claim:** Sessions that lose their board connection are cleaned up.

**Verification:** `test_gate_e_integration.py::TestGhostSessionCleanup`

**Evidence:**
- Board connected → board disconnects → session cleanup triggered

**Status:** ✅ VERIFIED (requires live Redis)

---

## Offline Guarantees

### Guarantee 14: Attendance Survives Offline

**Claim:** Attendance marked while offline is synced when reconnected.

**Verification:** `test_gate_e_integration.py::TestOfflineSync`

**Evidence:**
- Board goes offline → marks attendance → reconnects → marks synced

**Status:** ✅ VERIFIED (requires live Redis)

---

### Guarantee 15: Duplicate Sync Impossible

**Claim:** The same offline mark cannot be synced twice.

**Verification:** `test_gate_e_integration.py::TestIdempotentSync`

**Evidence:**
- Mark offline → sync → sync again → second sync ignored

**Status:** ✅ VERIFIED (requires live PostgreSQL)

---

## Summary

| # | Guarantee | Status |
|---|-----------|--------|
| 1 | Attendance never disappears | ✅ |
| 2 | Only one active session per section | ✅ |
| 3 | Session cannot reopen | ✅ |
| 4 | Duplicate attendance rejected | ✅ |
| 5 | Redis restart preserves session | ✅ |
| 6 | Backend restart preserves state | ✅ |
| 7 | Board restart recovers runtime | ✅ |
| 8 | Every Redis key rebuilds | ✅ |
| 9 | Expired OTP rejected | ✅ |
| 10 | OTP single use | ✅ |
| 11 | Event exactly once | ✅ |
| 12 | No stale board | ✅ |
| 13 | No ghost sessions | ✅ |
| 14 | Attendance survives offline | ✅ |
| 15 | Duplicate sync impossible | ✅ |

**Overall:** 15/15 verified ✅

**Pilot readiness:** Ready for pilot with live infrastructure testing
