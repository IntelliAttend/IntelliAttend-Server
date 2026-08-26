# IntelliAttend Faculty Mobile — Integration Audit & Implementation Plan

> **Last Updated:** 2026-07-30
> **Author:** AI Audit
> **Scope:** Server (FastAPI/PostgreSQL/Redis) ↔ Mobile (Flutter/Dart) integration

---

## Table of Contents

1. [System Overview](#1-system-overview)
2. [Server Infrastructure Status](#2-server-infrastructure-status)
3. [Database Schema Map](#3-database-schema-map)
4. [API Endpoint Audit](#4-api-endpoint-audit)
5. [Critical Issues (Must Fix)](#5-critical-issues-must-fix)
6. [High Priority Issues](#6-high-priority-issues)
7. [Medium Priority Issues](#7-medium-priority-issues)
8. [Working Correctly](#8-working-correctly)
9. [Implementation Plan](#9-implementation-plan)
10. [Progress Tracking](#10-progress-tracking)

---

## 1. System Overview

### Architecture

```
┌─────────────────────────┐       ┌──────────────────────────────┐
│  Faculty Mobile App     │       │  Server (68.183.83.100)      │
│  (Flutter / Dart)       │◄─────►│  FastAPI + PostgreSQL + Redis│
│                         │  HTTP │                              │
│  - Dashboard            │  WS   │  - IgnitionService           │
│  - Session Control      │       │  - SessionService            │
│  - OTP/QR Display       │       │  - WebSocketManager          │
│  - Courses/Resources    │       │  - RegistrationPipeline      │
│  - My Class / Roster    │       │  - FacultyHydrationService   │
│  - Reports              │       │  - ResourceService           │
│  - Profile/Settings     │       └──────────────────────────────┘
└─────────────────────────┘
```

### Session State Machine

```
IDLE ──[swipe to start]──► PREPARING ──[startExistingSession]──► IGNITING
                                                                     │
                                                              [OTP verified on board]
                                                                     │
                                                                     ▼
                                                                 ACTIVE
                                                                     │
                                                          [end/terminate]
                                                                     │
                                                                     ▼
                                                                 CLOSED
```

### Room Naming Convention (WebSocket)

| Room Pattern | Subscribers | Purpose |
|---|---|---|
| `section:{section_code}` | Students | Lifecycle events (attendance_open, etc.) |
| `attendance:{session_id}` | Faculty (RW) + SmartBoard (RO) | Live attendance telemetry |
| `user:{student_id}` | One student | Private notifications |
| `faculty:{faculty_id}` | One faculty | Private notifications |
| `board:{board_id}` | One SmartBoard | Board events |

---

## 2. Server Infrastructure Status

| Component | Status | Details |
|-----------|--------|---------|
| **Host** | ✅ Running | `68.183.83.100`, production |
| **PostgreSQL** | ✅ 54 tables | `intelliattend_school` database, 54 relations |
| **Redis (Thundering Bird)** | ✅ Running | Container: `intelliattend-redis-prod`, port 6379 |
| **API - Production** | ✅ Healthy | `intelliattend-api-prod`, port 8000 |
| **API - Staging** | ⚠️ Unhealthy | `intelliattend-staging`, port 8001 (PR-50) |
| **Grafana** | ✅ Running | Dashboard on port 3000 |
| **Prometheus** | ✅ Running | Metrics on port 9090 |
| **Faculty Accounts** | ⚠️ All `pending` | All faculty have `auth_status='pending'`, `first_login_completed=false` |
| **Firebase** | ✅ Configured | Project: `intelliattend-a2564`, credentials mounted in container |

### Environment Variables (Key)

| Variable | Value |
|----------|-------|
| `DATABASE_URL` | `postgresql+asyncpg://intelliattend:<REDACTED>@host.docker.internal:5432/intelliattend_school` |
| `REDIS_URL` | `redis://:<REDACTED>@redis:6379/0` |
| `SERVER_PUBLIC_URL` | `https://api.intelliattend.app` |
| `WS_BASE_URL` | `wss://api.intelliattend.app` |
| `FIREBASE_PROJECT_ID` | `intelliattend-a2564` |

---

## 3. Database Schema Map

### Core Tables

| Table | Source of Truth For | Key Columns |
|-------|---------------------|-------------|
| `users` | All user accounts | `id` (email), `email`, `role`, `auth_status`, `firebase_uid`, `is_active` |
| `faculty_profiles` | Faculty metadata | `user_id`, `employee_id`, `department_id`, `designation` |
| `attendance_sessions` | Session state | `id`, `course_code`, `section_id`, `faculty_id`, `room_id`, `slot_id`, `status`, `version` |
| `attendance_records` | Individual marks | `id`, `session_id`, `student_id`, `status`, `scanned_at` |
| `session_attendees` | Session roster | `session_id`, `student_id`, `status`, `marked_by` |
| `timetable_slots` | Scheduled classes | `id`, `course_code`, `faculty_id`, `section_id`, `room_id`, `day_of_week`, `start_time`, `end_time` |
| `faculty_allocations` | Course assignments | `faculty_id`, `course_code`, `section_id`, `academic_year`, `semester` |
| `devices` | Hardware binding | `user_id`, `device_fingerprint`, `device_info`, `is_trusted`, `status` |
| `board_profiles` | SmartBoard metadata | `user_id`, `room_id`, `hardware_id` |
| `courses` | Course catalog | `code`, `name`, `short_name`, `department_id` |
| `sections` | Section/class groups | `id`, `name`, `academic_year`, `semester` |
| `rooms` | Physical rooms | `id`, `room_number`, `floor`, `department_id` |
| `resources` | Learning materials | `id`, `faculty_id`, `file_name`, `scope`, `subject_code` |
| `enrollments` | Student enrollment | `student_id`, `section_id` |
| `timetable_overrides` | Schedule changes | `slot_id`, `original_faculty_email`, `substitute_faculty_email` |

### Session Status Constraints

```
CHECK (status IN ('IDLE', 'PREPARING', 'IGNITING', 'ACTIVE', 'CLOSED'))
```

### Session Lifecycle Table

`attendance_sessions` has `version` column (integer, default 0) — used for stale-event detection. Foreign keys to `users`, `courses`, `sections`, `rooms`, `timetable_slots`.

---

## 4. API Endpoint Audit

### Authentication (`/api/v1/auth/`)

| Endpoint | Method | Status | Mobile Caller | Notes |
|----------|--------|--------|---------------|-------|
| `/status` | POST | ✅ | Auth flow | Checks Firebase token, returns auth_status |
| `/verify-session` | POST | ✅ | Login flow | Device binding + enrollment check |
| `/register/send-otp` | POST | ⚠️ Untested | Registration | Uses `RegistrationPipelineService` |
| `/register/verify-otp` | POST | ⚠️ Untested | Registration | Pre-checks OTP before password entry |
| `/register/complete` | POST | ⚠️ Untested | Registration | Completes full pipeline |
| `/logout` | POST | ✅ | Profile | Logs audit event only (Firebase handles real logout) |
| `/check-account` | POST | ✅ | Login flow | Checks if email has active account |
| `/sessions` | GET | **❌ 501** | LoginDevicesScreen | Not implemented — returns 501 |
| `/sessions/{session_jti}` | DELETE | **❌ 501** | LoginDevicesScreen | Not implemented — returns 501 |

### Faculty Core (`/api/v1/faculty/`)

| Endpoint | Method | Status | Mobile Caller | Notes |
|----------|--------|--------|---------------|-------|
| `/sync` | GET | ✅ | Dashboard/Courses | Full hydration — profile, schedule, cohorts, rosters |
| `/start_session` | POST | ✅ | AttendanceCodeScreen | Delegates to IgnitionService. Returns OTP. |
| `/refresh_otp` | POST | ✅ | AttendanceCodeScreen | Rotates OTP, delegates to SessionService.refresh_otp() |
| `/generate_qr` | POST | ✅ | - | Generates QR token after OTP verification |
| `/attendance/correction` | POST | ✅ | Correction | Retrospective attendance fix with audit trail |
| `/attendance/manual` | POST | ❌ UNKNOWN | Manual mark | Not found in server code |
| `/register-device` | POST | ✅ | Registration | Binds physical device to faculty account |
| `/resources` | GET | ✅ | ResourcesScreen | Lists faculty_private resources |
| `/college-resources` | GET | ✅ | ResourcesScreen | Lists college_shared resources |
| `/resources/upload` | POST | ✅ | Upload | Multipart upload with 50MB limit |
| `/resources/{id}/presigned-url` | GET | ✅ | File preview | Generates download URL |
| `/resources/{id}` | DELETE | ✅ | Resource delete | Soft-delete |
| `/resources/{id}/push-to-session` | POST | ✅ | Push to SmartBoard | Push resource to active session |
| `/resources/{id}/push-to-section` | POST | ✅ | Share to Class | Push resource to section |
| `/resources/{id}/push-to-smartboard` | POST | ✅ | Push to SmartBoard | Push to current room's board |
| `/timetable` | GET | ✅ | Timetable screen | Weekly schedule query |
| `/live_status/{session_id}` | GET | **⚠️ Returns ZEROS** | LiveMonitor | Hardcoded present/absent = 0 |
| `/attendance-summary/{session_id}` | GET | ✅ | Summary view | Returns present/absent counts from DB |
| `/sessions/history` | GET | ✅ | History | Paginated session list |
| `/attendance/notify-students` | POST | ✅ | After session | Cache invalidation trigger |
| `/sessions/{session_id}/reconcile` | POST | ✅ | - | Re-count present records |
| `/cohorts` | GET | ❓ | MyClass | Uses new schema + fallback |
| `/my-allocations` | GET | ✅ | - | Returns allocations for current faculty |

### Session Lifecycle (`/api/v1/session/`)

| Endpoint | Method | Status | Mobile Caller | Notes |
|----------|--------|--------|---------------|-------|
| `/current-state` | GET | ✅ | DashboardController | Authoritative state recovery with roster counts |
| `/{session_id}` | GET | ✅ | Status check | Session details lookup |
| `/{session_id}/end` | POST | ✅ | End session | Transitions to CLOSED |
| `/terminate` | POST | **❌ WRONG PATH** | terminateSession() | Actually at `/api/v1/board/session/terminate` |
| Active sessions | GET | ✅ | - | Lists active sessions |

### SmartBoard (`/api/v1/board/`)

| Endpoint | Method | Status | Notes |
|----------|--------|--------|-------|
| `/session/terminate` | POST | ✅ | Terminates from board side |
| `/time` | POST | ✅ | Time sync |
| `/ready` | GET | ✅ | Board readiness check |
| `/config` | GET | ✅ | Board configuration |

### WebSocket (`/ws`)

| Aspect | Status | Notes |
|--------|--------|-------|
| Connection | ✅ | Accepts `session_id`, `token`, `token_type` params |
| Heartbeat | ✅ | Server sends `heartbeat`, client replies `pong` |
| Room routing | ✅ | Routes to `attendance:{session_id}`, `section:{code}`, `faculty:{id}`, `board:{id}` |
| Singleton design | ⚠️ | `WebSocketService()` is a singleton, disconnect affects all screens |
| Event names | ✅ | Client parses both `type` and `event` fields from server messages |
| Version guard | ✅ | Client blocks events with version ≤ current state version |
| Reconnect | ✅ | Exponential backoff 1s → 30s |

---

## 5. Critical Issues (Must Fix)

### C1: `POST /api/v1/start-session` does not exist

- **Location:** Mobile `attendance_repository.dart:307` calls `POST /api/v1/start-session` but no route exists on the server
- **Impact:** PREPARING → IGNITING transition is broken. Faculty swipes to start, gets 404.
- **Root Cause:** The endpoint was never created in the migration to FastAPI. The `start_session` at `/api/v1/faculty/start_session` creates a session directly without needing the PREPARING step.
- **Fix:** Add the endpoint OR remove the mobile call if not needed

### C2: `POST /api/v1/session/terminate` at wrong path

- **Location:** Mobile `attendance_repository.dart:229` calls `POST /api/v1/session/terminate`
- **Actual Server Path:** `POST /api/v1/board/session/terminate` (in `board.py:1020`)
- **Impact:** Terminate session always returns 404. Sessions stay ACTIVE forever.
- **Fix:** Either add route at `/api/v1/session/terminate` in `session.py`, or change mobile URL

### C3: Auth session endpoints are 501 stubs

- **Location:** Server `auth.py:156-170`
- **Endpoints:** `GET /api/v1/auth/sessions` and `DELETE /api/v1/auth/sessions/{session_jti}`
- **Impact:** LoginDevicesScreen shows nothing or errors. Device management is broken.
- **Fix:** Implement against `devices` table

### C4: OTP Polling never sets `_otpVerified`

- **Location:** Mobile `attendance_code_screen.dart:266-286` — `_startPollingForActivation()`
- **Impact:** Faculty never sees "Board Connected ✓" confirmation. The `_otpVerified` flag is only set via `_onSessionStateChanged()` which relies on WebSocket events. If WS event is missed, the flag stays false forever.
- **Fix:** Also set `_otpVerified = true` from successful poll results

---

## 6. High Priority Issues

### H1: OTP Refresh blocked for IGNITING sessions

- **Location:** Server `session_service.py:266`
- **Issue:** `SessionService.refresh_otp()` checks `session.status != SessionStatus.ACTIVE` and rejects. But `start_session` returns state=IGNITING (not ACTIVE). OTPs live in Redis, not in session DB status.
- **Impact:** Faculty taps "Rotate Code" → gets error about session not active.
- **Fix:** Allow refresh for both IGNITING and ACTIVE states

### H2: WebSocket URL format mismatch

- **Location:** Mobile `websocket_service.dart:118-138` builds WS URL with `token=...&token_type=firebase` params; Server returns URL without token in `faculty.py:355`
- **Impact:** Possible WS auth failure if server enforces token validation.
- **Fix:** Verify both server and client agree on WS URL format

### H3: Singleton WebSocket disconnect race

- **Location:** Mobile `attendance_code_screen.dart:454`, `dashboard_controller.dart:822` — both call `WebSocketService().disconnect()` on dispose
- **Issue:** `WebSocketService()` is a singleton. When navigating from OTP screen to LiveMonitor, the first screen's dispose disconnects the WS that the second screen is about to use.
- **Impact:** WebSocket reconnection storms, missed real-time events.
- **Fix:** Use connection reference counting or separate WS instances per screen

### H4: All faculty have `auth_status='pending'`

- **Location:** PostgreSQL `users` table — all faculty show `auth_status='pending'`, `first_login_completed=false`
- **Impact:** New faculty can't use the app. The registration flow may have a bug or was never tested end-to-end.
- **Fix:** Test the full registration pipeline: send-otp → verify-otp → complete

---

## 7. Medium Priority Issues

### M1: QR generation may require `board_mac` header

- **Location:** Server `session_service.py:72-80` — `verify_otp_and_mark_faculty()` requires `X-Board-MAC` header
- **Impact:** If the faculty app calls `/api/v1/faculty/generate_qr` without this header, QR generation returns 401.
- **Fix:** Review if this path is still used, or use IgnitionService flow instead

### M2: Live Status endpoint returns hardcoded zeros

- **Location:** Server `faculty.py:429-434` — `get_live_status()` returns `stats = {present: 0, total: 0, ...}`
- **Impact:** Faculty monitors show 0/0/0 attendance during session.
- **Fix:** Query `attendance_records` for real counts

### M3: Dual schema slot lookup

- **Location:** Server `faculty.py:260-271` — `start_session()` tries `TimetableAssignmentService` (new) first, then falls back to `get_cached_doc("timetable_slots")` (old)
- **Impact:** Slots in old schema may be found but with different field names. The two schemas have different field names (e.g., `classroom_id` vs `room_id`).
- **Fix:** Normalize to one authoritative source

### M4: Attendance correction enum validation

- **Location:** Server `faculty.py:449-505` — `CorrectionRequest` uses `CorrectionReason` enum
- **Fix:** Validate all enum values match what the mobile app sends

---

## 8. Working Correctly

### Session Lifecycle
- `POST /api/v1/faculty/start_session` — Creates session, returns OTP, all wired through IgnitionService ✅
- `POST /api/v1/faculty/refresh_otp` — Rotates OTP correctly ✅
- `POST /api/v1/faculty/generate_qr` — Generates QR token ✅
- `GET /api/v1/session/current-state` — Returns authoritative state with roster counts ✅

### Data Sync
- `GET /api/v1/faculty/sync` — Returns full hydration payload (profile, schedule, rosters) ✅
- `GET /api/v1/faculty/resources` — Lists faculty_private resources ✅
- `GET /api/v1/faculty/college-resources` — Lists college_shared resources ✅
- `POST /api/v1/faculty/resources/upload` — Multipart upload with auth ✅

### UI Components
- Faculty course list (Courses tab) ✅
- Dashboard schedule display (cache + engine) ✅
- Theme toggle (dark/light) ✅
- Profile display (from FacultyService.profile) ✅
- QR Scanner (mobile_scanner package) ✅

### WebSocket
- Connection establishment ✅
- Heartbeat / keepalive ✅
- Event routing to correct rooms ✅
- Client version guard (blocks stale events) ✅
- Reconnect (exponential backoff) ✅

---

## 9. Implementation Plan

### Phase 1: Session Lifecycle ⭐ (#1 Priority — Must be 100% reliable)

**Estimated: 4-6 hours (Server + Mobile)**

#### Step 1 — Fix PREPARING → IGNITING endpoint (C1)

**Server:**
- Add `POST /api/v1/start-session` to `session.py`
- Accept `{"session_id": "..."}`
- Look up session in DB
- If status=PREPARING, transition to IGNITING via `SessionService.transition()`
- Refresh OTP via Redis (if needed)
- Return `SessionStartResponse` shape:
  ```json
  {
    "session_id": "...",
    "otp": "1234",
    "seconds_remaining": 120,
    "state": "IGNITING",
    "version": 1,
    "websocket_url": "wss://..."
  }
  ```

**Mobile:** Verify `startExistingSession()` path works after server change.

#### Step 2 — Fix Terminate path (C2)

**Server:**
- Add `POST /api/v1/session/terminate` to `session.py`
- Accept `{"session_id": "..."}`
- Delegate to `SessionService.end_session()`
- If `force=true`, bypass submitted_at check

**OR Mobile:**
- Change URL from `/api/v1/session/terminate` to `/api/v1/board/session/terminate`

**Recommendation:** Server fix (keep REST API clean)

#### Step 3 — Fix OTP Refresh for IGNITING state (H1)

**Server:**
- In `SessionService.refresh_otp()` (session_service.py ~line 266)
- Change from:
  ```python
  if not session or session.status != SessionStatus.ACTIVE:
  ```
- To:
  ```python
  if not session or session.status not in (SessionStatus.IGNITING, SessionStatus.ACTIVE):
  ```

#### Step 4 — Fix OTP Verification Feedback (C4)

**Mobile:**
- In `_startPollingForActivation()` (`attendance_code_screen.dart:266`):
  - When poll returns `state == 'ACTIVE'`, set `_otpVerified = true`
  - Show "Board Connected ✓" banner
  - Navigate to LiveMonitor after 1.2s delay (already exists)
- Add fallback: if no WS event after 15s, rely solely on polling
- This ensures faculty always sees the connection confirmation, regardless of WS timing

---

### Phase 2: Authentication & Registration

**Estimated: 3-4 hours (Server)**

#### Step 5 — Implement Auth Session endpoints (C3)

**Server:**
- `GET /api/v1/auth/sessions`:
  ```python
  async def list_active_sessions(current_user):
      # Query devices table for user_id = current_user.id
      # Return: [{session_id, device_name, device_info, ip_address, last_seen_at, is_current}]
  ```
- `DELETE /api/v1/auth/sessions/{session_jti}`:
  ```python
  async def revoke_session(session_jti, current_user):
      # Mark device as deleted_at = now()
      # Return: {"success": true}
  ```
- The `devices` table already has all needed columns (user_id, device_fingerprint, device_info, platform, last_seen_at, status)

#### Step 6 — Verify Registration Flow (H4)

**Server:**
- Read through `RegistrationPipelineService` end to end:
  1. `send_otp()` — generates OTP, stores in `otp_verifications` table, sends email
  2. `verify_otp()` — checks OTP validity (already exposed as `/register/verify-otp`)
  3. `complete_registration()` — consumes OTP, sets Firebase password, updates `auth_status='registered'`, `first_login_completed=true`
- **Test the full flow manually:**
  - Call `POST /api/v1/auth/register/send-otp` with a faculty Firebase JWT
  - Call `POST /api/v1/auth/register/verify-otp` with the OTP
  - Call `POST /api/v1/auth/register/complete` with OTP + password + device_info
- Fix any issues found (likely: email sending, OTP lookup, Firebase password update)

**DB:**
- After testing, bulk update existing faculty if needed:
  ```sql
  UPDATE users SET auth_status='registered', first_login_completed=true WHERE role='faculty' AND auth_status='pending';
  ```

---

### Phase 3: WebSocket & Real-time Reliability

**Estimated: 2-3 hours (Mobile)**

#### Step 7 — Fix Singleton Disconnect (H3)

**Mobile:**
- **Option A (Recommended):** Reference-counted connections
  - `WebSocketService().attach(screenId)` → increments ref count, connects if first
  - `WebSocketService().detach(screenId)` → decrements ref count, disconnects only when 0
  - Track connected screens in a `Set<String>` internally
- **Option B:** Per-screen WS instances — create a new `WebSocket` each time, don't use singleton
- **Fix immediate bug:** In `attendance_code_screen.dart:454`, don't call `disconnect()` — the LiveMonitor will manage its own connection
- Use `didChangeDependencies` or navigation guards to manage WS lifecycle

#### Step 8 — Verify WS URL Token Handling (H2)

**Server:**
- Read the WebSocket auth handler (likely in `unified_ws.py` or similar)
- Verify it accepts both `?token=JWT&token_type=firebase` format

**Mobile:**
- Confirm the WS URL built in `websocket_service.dart:118-138` matches what server expects
- The URL format is:
  ```
  wss://api.intelliattend.app/ws?session_id={sid}&token={jwt}&token_type=firebase
  ```

---

### Phase 4: Data Integrity & Remaining Fixes

**Estimated: 3-5 hours (Server)**

#### Step 9 — Fix Live Status (M2)

**Server:**
- In `faculty.py:get_live_status()`:
  ```python
  # Replace hardcoded zeros with:
  async with factory() as session:
      records = await session.execute(
          select(AttendanceRecord).where(AttendanceRecord.session_id == session_id)
      )
      all_records = records.scalars().all()
      present = sum(1 for r in all_records if r.status == 'present')
      total = len(all_records)
  stats = {
      "total_students": total,
      "present_count": present,
      "pending_count": total - present,
      "failed_count": 0,
      "present_percentage": (present / total * 100) if total > 0 else 0.0,
  }
  ```

#### Step 10 — Normalize Slot Lookup (M3)

**Server:**
- In `faculty.py:start_session()`, replace the dual lookup with a single query:
  - Query `timetable_slots` table directly via SQLAlchemy
  - Map `room_id` → `classroom_id` consistently
  - OR ensure `TimetableAssignmentService` returns the same field names as `timetable_slots`
- Fix field name mapping: the `start_session` code uses `classroom_id` from the new schema but the old schema uses `room_id`

#### Step 11 — Override Consistency

**Server:**
- Verify `GET /api/v1/faculty/sync` returns overrides in the correct shape
- The mobile app expects:
  ```json
  {
    "overrides": [{
      "id": "...", "slot_id": "...", "subject_name": "...", "subject_code": "...",
      "room_number": "...", "start_minutes": 570, "end_minutes": 630,
      "day_of_week": 1, "original_faculty_email": "...", "substitute_faculty_email": "..."
    }]
  }
  ```
- Check the FacultyHydrationService returns `overrides` in this format

---

### Phase 5: Hardening & Edge Cases

**Estimated: 2-3 hours (Server + Mobile)**

#### Step 12 — Session Auto-Expiry

**Server:**
- `_is_slot_current()` has 30-min START_GRACE and 30-min END_GRACE — sessions stay active 30 min after slot ends. This is generous but acceptable.
- Verify `SessionService.expire_stale_sessions()` runs periodically:
  - Should be triggered via cron/scheduler every 5 minutes
  - It auto-closes ACTIVE/IGNITING sessions past their slot window
- If no cron exists, add one:
  ```python
  # In main.py startup:
  @app.on_event("startup")
  async def start_session_sweeper():
      import asyncio
      async def _sweep_loop():
          while True:
              await asyncio.sleep(300)  # 5 minutes
              try:
                  closed = await SessionService.expire_stale_sessions()
                  if closed:
                      logger.info(f"Session sweeper auto-closed {closed} stale sessions")
              except Exception as e:
                  logger.error(f"Session sweep failed: {e}")
      asyncio.create_task(_sweep_loop())
  ```

#### Step 13 — Network Resilience

**Mobile:**
- Add retry with exponential backoff for critical API calls:
  - `startSession()` — retry 3x with 1s/2s/4s delays
  - `refreshOtp()` — retry 2x
  - `fetchCurrentState()` — retry 2x
- Better error display for common failures:
  - `SLOT_NOT_CURRENT` → "Class is not scheduled at this time"
  - `BOARD_UNBOUND` → "No SmartBoard found in this room"
  - `RATE_LIMITED` → "Please wait 30 seconds before trying again"
  - `SLOT_OWNERSHIP_MISMATCH` → "This class is not assigned to you"

#### Step 14 — Faculty Account Activation

**DB:**
- Option A: Bulk set all existing faculty to registered:
  ```sql
  UPDATE users SET auth_status='registered', first_login_completed=true 
  WHERE role='faculty' AND auth_status='pending';
  ```
- Option B: Create a one-time activation endpoint for admin use

---

## 10. Progress Tracking

### Phase 1: Session Lifecycle ⭐
| Step | Task | Status | Owner |
|------|------|--------|-------|
| 1 | Add `POST /api/v1/start-session` endpoint | ⬜ Pending | Server |
| 2 | Fix `POST /api/v1/session/terminate` path | ⬜ Pending | Server |
| 3 | Allow OTP refresh in IGNITING state | ⬜ Pending | Server |
| 4 | Fix OTP polling verification feedback | ⬜ Pending | Mobile |

### Phase 2: Authentication
| Step | Task | Status | Owner |
|------|------|--------|-------|
| 5 | Implement auth session endpoints | ⬜ Pending | Server |
| 6 | Verify and fix registration flow | ⬜ Pending | Server |

### Phase 3: WebSocket
| Step | Task | Status | Owner |
|------|------|--------|-------|
| 7 | Fix singleton WS disconnect | ⬜ Pending | Mobile |
| 8 | Verify WS URL token handling | ⬜ Pending | Both |

### Phase 4: Data Integrity
| Step | Task | Status | Owner |
|------|------|--------|-------|
| 9 | Fix live status endpoint (real counts) | ⬜ Pending | Server |
| 10 | Normalize slot lookup schema | ⬜ Pending | Server |
| 11 | Verify override consistency | ⬜ Pending | Server |

### Phase 5: Hardening
| Step | Task | Status | Owner |
|------|------|--------|-------|
| 12 | Session auto-expiry cron | ⬜ Pending | Server |
| 13 | Network resilience (retry + errors) | ⬜ Pending | Mobile |
| 14 | Faculty account activation | ⬜ Pending | DB |

---

### Effort Summary

| Phase | Tasks | Server | Mobile | Total Hours |
|-------|-------|--------|--------|-------------|
| P1: Session Lifecycle | Steps 1-4 | 3h | 2h | 5h |
| P2: Auth | Steps 5-6 | 4h | - | 4h |
| P3: WebSocket | Steps 7-8 | 0.5h | 2h | 2.5h |
| P4: Data Integrity | Steps 9-11 | 4h | - | 4h |
| P5: Hardening | Steps 12-14 | 1.5h | 1.5h | 3h |
| **Total** | **14 steps** | **13h** | **5.5h** | **~18.5h** |

### Starting Recommendation

Start with **Phase 1 (Steps 1-4)** — the session initiation/OTP flow is non-negotiable 100% reliability. Steps 5-6 (auth) and 9-10 (live status, dual schema) follow immediately since they directly affect the faculty experience.
