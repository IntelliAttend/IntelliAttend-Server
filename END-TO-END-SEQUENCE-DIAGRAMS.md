# End-to-End Sequence Diagrams — SmartBoard-First Architecture

**Date:** July 22, 2026
**Auditor:** Engineering Validation Program (EVP) — Stage 1
**Purpose:** Second-by-second traces for every major workflow in the SmartBoard attendance system.

---

## Diagram #1: Session Start

**Trigger:** Faculty taps "Start Session" on mobile app
**Duration:** ~600ms total

```
Time        Component          Action                                    State Change
─────────────────────────────────────────────────────────────────────────────────────
T+0.000s    Faculty Mobile     User taps "Start Session"                 —
T+0.050s    Faculty Mobile     POST /api/v1/session/create               —
                                Headers: Authorization: Bearer <JWT>
                                Body: {faculty_id, course_id, slot_id}
T+0.100s    Server             Auth middleware validates JWT              —
T+0.150s    Server             role_checker verifies "faculty" role       —
T+0.200s    Server             ScheduleService.validate_session_start()  —
                                → Checks timetable slot is current
                                → Checks no active session for this slot
T+0.250s    Server             SessionService.create_session()           —
                                → Generates 6-digit OTP
                                → Generates 256-bit session_secret
T+0.300s    PostgreSQL         INSERT attendance_sessions                status: IGNITING
                                (id, faculty_id, course_code, slot_id,    version: 1
                                otp, otp_hash, session_secret, status)    otp_expires_at: now+300s
T+0.350s    Redis              SET active_session:{id} (TTL 7200s)       —
                                → JSON with session metadata
T+0.360s    Redis              SET session_secret:{id} (TTL 10800s)      —
                                → JSON with secret + room_id
T+0.370s    Redis              SADD active_sessions:ids {session_id}     —
T+0.400s    Server             ActiveSessionsService.create()            —
                                → TokenGenerator.generate_token()
                                → First QR token generated
T+0.450s    Server             WS broadcast session_igniting             —
                                → section:{section_id}
T+0.500s    Server             Response: 200 OK                          —
                                {session_id, otp, expires_at,            version: 1
                                 seconds_remaining: 300, classroom_id}
T+0.550s    Faculty Mobile     Display OTP on screen                     Session visible
T+0.600s    Faculty Mobile     Navigate to OTP entry screen              —
```

**Key State Changes:**
- PostgreSQL: `attendance_sessions` row created with `status=IGNITING`
- Redis: 3 new keys (`active_session:{id}`, `session_secret:{id}`, `active_sessions:ids`)
- WebSocket: `session_igniting` broadcast to section room

---

## Diagram #2: Attendance Marking (QR Scan)

**Trigger:** Student scans QR code displayed on SmartBoard
**Duration:** ~300ms total (200ms perceived latency)

```
Time        Component          Action                                    State Change
─────────────────────────────────────────────────────────────────────────────────────
T+0.000s    Student Mobile     Camera captures QR code                   —
T+0.020s    Student Mobile     POST /api/v1/attendance/scan              —
                                Headers: Authorization: Bearer <Firebase>
                                Body: {session_id, qr_token, location_data}
T+0.030s    Server             Auth middleware validates Firebase token   —
T+0.040s    Server             validate_fast_path()                      —
                                → Redis GET session_secret:{session_id}
                                → TokenGenerator.validate_token()
                                → HMAC verification (microseconds)
T+0.050s    Server             200 OK returned IMMEDIATELY               —
                                {status: "accepted", message:             ← Optimistic response
                                 "Attendance recorded"}
T+0.060s    Student Mobile     Display "Attendance Recorded" ✓          Student sees confirmation

═══ BACKGROUND COMMIT (async, after 200 OK) ═══

T+0.100s    Server             check_account_status()                    —
                                → PG: SELECT FROM users WHERE id=X
                                → Account is active ✓
T+0.120s    Server             check_for_duplicates()                    —
                                → PG: SELECT FROM attendance_records
                                  WHERE session_id=X AND student_id=Y
                                → No duplicate ✓
T+0.150s    Server             trust_engine.evaluate_trust()             —
                                → QR valid: +100 points
                                → GPS proximity: +40 points (if available)
                                → Integrity check: +0 (not implemented)
                                → Total: 100/100 → ACCEPT
T+0.180s    PostgreSQL         INSERT attendance_records                 status: "present"
                                (session_id, student_id, status,          trust_score: 100.0
                                confidence_score, device_id)              ← UniqueConstraint protects
T+0.200s    Redis              INCR present_count:{session_id}           count: N+1
                                → EXPIRE 14400s
T+0.220s    Server             WS broadcast student_verified             —
                                → attendance:{session_id}
                                → {student_id, student_name, source: "qr"}
T+0.250s    Server             WS broadcast live_count_update            —
                                → attendance:{session_id}
                                → {present: N+1, absent: M-1, total: T}
T+0.270s    Server             WS broadcast attendance_success           —
                                → user:{student_id}
                                → {type: "attendance_success"}
T+0.300s    Faculty Mobile     Receive student_verified event            Student card turns
                                → Update UI: student card turns GREEN     green in real-time
```

**Key State Changes:**
- PostgreSQL: `attendance_records` row inserted (immutable)
- Redis: `present_count:{id}` incremented
- WebSocket: 3 events broadcast (student_verified, live_count_update, attendance_success)
- Faculty UI: Student card updates in real-time

---

## Diagram #3: Attendance Marking (Board Tap)

**Trigger:** Faculty taps student card on SmartBoard grid
**Duration:** ~150ms total

```
Time        Component          Action                                    State Change
─────────────────────────────────────────────────────────────────────────────────────
T+0.000s    SmartBoard         Faculty taps student card                 —
T+0.010s    SmartBoard         WS send: {type: "attendance_tap"}         —
                                {student_id: "A001", status: "present",
                                 session_id: "xxx", board_id: "board_001"}
T+0.030s    Server             _handle_attendance_tap()                  —
                                → Validate session_id + student_id
T+0.050s    PostgreSQL         INSERT attendance_records                 status: "present"
                                (session_id, student_id, status,          device_id: "SMARTBOARD_board_001"
                                confidence_score, device_id)              ← UniqueConstraint protects
T+0.080s    Server             WS broadcast student_verified             —
                                → attendance:{session_id}
                                → {student_id, student_name,
                                   source: "smartboard_tap"}
T+0.100s    Server             WS send: {type: "attendance_tap_ack"}     —
                                {success: true, student_id: "A001"}
T+0.120s    SmartBoard         Display ✓ on student card                 Student card shows
                                                                     green checkmark
T+0.150s    Faculty Mobile     Receive student_verified event            Student card turns
                                → Update UI in real-time                  green in real-time
```

**Key State Changes:**
- PostgreSQL: `attendance_records` row inserted
- WebSocket: `student_verified` broadcast to attendance room
- Board UI: Student card shows green checkmark
- Faculty UI: Student card updates in real-time

---

## Diagram #4: Session End (Manual)

**Trigger:** Faculty taps "End Session" on mobile app
**Duration:** ~1.2s total

```
Time        Component          Action                                    State Change
─────────────────────────────────────────────────────────────────────────────────────
T+0.000s    Faculty Mobile     User taps "End Session"                   —
T+0.050s    Faculty Mobile     POST /api/v1/session/{id}/end             —
T+0.100s    Server             Auth middleware + ownership check          —
T+0.120s    Server             Check: submitted_at is set                —
                                → Attendance was submitted ✓
                                → (If not submitted: 400 ATTENDANCE_NOT_SUBMITTED)
T+0.150s    Server             transition(session_id, CLOSED)            —
T+0.200s    PostgreSQL         UPDATE attendance_sessions                status: CLOSED
                                SET status='CLOSED',                     ended_at: now()
                                ended_at=now(),                          version: N+1
                                version=version+1
T+0.250s    Server             end_active_session()                      —
T+0.270s    Redis              Pipeline:                                 —
                                DELETE active_session:{id}
                                DELETE roster:{id}
                                DELETE devices:{id}
                                DELETE present_students:{id}
                                DELETE present_count:{id}
                                EXPIRE session:{id} (to EOD)
                                EXPIRE session_secret:{id} (to EOD)
                                EXPIRE v7:sid_hash:{hash} (to EOD)
                                SREM active_sessions:ids {session_id}
T+0.300s    Redis PubSub       PUBLISH session:events                    —
                                → {"event": "ended", "session_id": "xxx"}
T+0.310s    Redis PubSub       PUBLISH student:events                    —
                                → {"event": "session_ended", ...}
T+0.320s    Server             L1 cache: invalidate_session()            —
                                → Purge in-memory cache for this session
T+0.350s    Server             WS broadcast session_ended                —
                                → attendance:{session_id}
                                → {event: "session_ended", status: "closed"}
T+0.450s    Server             WS broadcast attendance_closed            —
                                → section:{section_id}
                                → {type: "attendance_closed"}
T+0.550s    Server             WS broadcast session_ended                —
                                → faculty:{faculty_id}
T+0.650s    Server             WS broadcast session_ended                —
                                → board:{board_id}
T+0.700s    SmartBoard         Receive session_ended                     Board returns to
                                → Return to idle/timetable screen         idle screen
T+0.800s    Faculty Mobile     Receive session_ended                     Session closed
                                → Return to timetable view                in faculty app
T+1.000s    Students           Receive attendance_closed                 Session ended
                                → Section room notified                   notification
T+1.200s    Server             Response: 200 OK                          —
                                {state: CLOSED, version: N+1}
```

**Key State Changes:**
- PostgreSQL: `status=CLOSED`, `ended_at=now()`, `version++`
- Redis: 6 heavy keys deleted, 3 crypto keys extended to EOD, removed from SET
- Redis PubSub: 2 events published (session:events, student:events)
- L1 Cache: Purged for this session
- WebSocket: 4 broadcasts (attendance, section, faculty, board)

---

## Diagram #5: Session End (Auto-Expiry)

**Trigger:** Background `session_expiry_loop` detects stale session
**Duration:** ~500ms per stale session

```
Time        Component          Action                                    State Change
─────────────────────────────────────────────────────────────────────────────────────
T+0.000s    Server             session_expiry_loop wakes                 —
                                (every 300s via asyncio.sleep)
T+0.050s    PostgreSQL         SELECT FROM attendance_sessions            —
                                WHERE status IN ('ACTIVE', 'IGNITING')
                                LIMIT 50
T+0.100s    Server             For each session:                         —
                                → Get slot_id
                                → Call _is_slot_current(slot_id)
T+0.150s    Server             _is_slot_current()                        —
                                → SELECT FROM timetable_slots
                                → Check day_of_week matches today
                                → Check time window with grace periods
                                → Slot expired → returns False
T+0.200s    Server             SessionService.end_session(session_id)    —
                                → force=True (bypasses submitted_at check)
T+0.250s    PostgreSQL         UPDATE attendance_sessions                Same as manual end
                                SET status='CLOSED',                     (Diagram #4)
                                ended_at=now(),
                                version=version+1
T+0.300s    Redis              Pipeline cleanup                          Same as manual end
                                (heavy keys deleted, crypto extended)
T+0.350s    WebSocket          Broadcasts                                Same as manual end
                                (session_ended, attendance_closed)
T+0.400s    Server             Log: "Session expiry: auto-closed         —
                                1 stale session(s)"
T+0.500s    Server             asyncio.sleep(300)                        —
                                → Wait for next cycle
```

---

## Diagram #6: Recovery After Server Restart

**Trigger:** Docker container crashes or is restarted
**Duration:** ~15s to full recovery

```
Time        Component          Action                                    State Change
─────────────────────────────────────────────────────────────────────────────────────
T+0.000s    Docker             Container crashes / docker restart         —
T+0.050s    Docker             restart: unless-stopped triggers           —
T+2.000s    Uvicorn            4 worker processes spawn                  —
T+2.500s    Server             lifespan() startup begins                 —
T+3.000s    Server             initialize_firebase()                     —
                                → Firebase Admin SDK initialized
T+3.500s    PostgreSQL         init_db() → engine.connect()              —
                                → Connection pool created
T+4.000s    Redis              init_redis() → client.ping()              —
                                → Redis connection established
T+4.500s    Server             manager.heartbeat() task starts           —
                                → Will send heartbeats every 30s
T+5.000s    Server             manager.start_backplane_listener()        —
                                → Subscribes to ws:room:* and ws:global:*
T+5.500s    Server             metrics_task starts                       —
                                → System metrics sampling every 60s
T+6.000s    Server             hydration_task starts                     —
                                → Waits for next 8:30 AM IST
T+6.500s    Server             stale_monitor_task starts                 —
                                → Will scan every 1800s
T+7.000s    Server             session_expiry_task starts                —
                                → Will scan every 300s
T+7.500s    Server             period_alert_task starts                  —
                                → Will scan every 60s
T+8.000s    Server             Health check: curl /health → 200 OK       —
T+8.500s    Nginx              No change needed                          —
                                → Proxies to :8000
T+10.00s    SmartBoard         WS disconnect detected                    —
                                → Board enters reconnect loop
T+12.00s    SmartBoard         GET /session/active/{room_id}             —
                                → Recovers session context from PG
T+13.00s    SmartBoard         POST /websocket/ticket                    —
                                → New WS auth ticket generated
T+14.00s    SmartBoard         WS connect → joins                        —
                                attendance:{session_id}
T+15.00s    System             Fully operational                         —
                                → All services running
                                → Boards reconnected
                                → Faculty can resume
```

**Key Observations:**
- Redis keys with TTL may have expired during downtime
- Sessions in PG survive completely
- Boards auto-recover via `/session/active/{room_id}`
- L1 caches are empty (rebuilt on next access)
- WebSocket rooms are empty (clients reconnect)

---

## Summary: Timing Budget

| Operation | Target | Actual | Status |
|---|---|---|---|
| Session Create | <1s | ~600ms | ✅ |
| QR Scan (perceived) | <200ms | ~50ms | ✅ |
| QR Scan (full commit) | <500ms | ~300ms | ✅ |
| Board Tap | <200ms | ~150ms | ✅ |
| Session End (manual) | <2s | ~1.2s | ✅ |
| Session End (auto) | <1s | ~500ms | ✅ |
| Server Restart Recovery | <30s | ~15s | ✅ |
| Board Reconnect | <10s | ~5s | ✅ |
