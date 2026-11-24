# IntelliAttend Server: Remaining Tasks & Development Roadmap

This document identifies the features that are currently in progress or awaiting implementation to reach 100% production readiness for the IntelliAttend system.

---

##  COMPLETED

### 1. Faculty Manual Mark → SmartBoard Real-Time Sync (WebSocket Gap)
- **Problem**: When a faculty manually marks attendance, the endpoint used the old `AttendanceService` with **no WebSocket broadcast**. The SmartBoard's seat grid did NOT update in real-time.
- **Completed Tasks**:
    - [x] Refactored `POST /api/v1/faculty/manual-mark` to use `FacultyManualAttendanceService` — handles duplicate check, attendance record, audit trail, WebSocket broadcast (`marked_by="manual_faculty"`).
    - [x] Endpoint signature changed from `request: dict` to `body: dict + raw_request: Request` for client IP extraction.
    - [x] WebSocket broadcast fires on `session_{session_id}` room with `marked_by: "manual_faculty"`.
    - [x] Verified all import chains compile and resolve cleanly.
    - [ ] **Board team**: Handle `ATTENDANCE_MARKED` with `marked_by="manual_faculty"` in Flutter WS client (no QR trust icon, just green seat).

### 2. full_state_sync on WebSocket Connect
- **Problem**: When the SmartBoard connected via WebSocket, it had no way to know which students were already marked present.
- **Completed Tasks**:
    - [x] `board_websocket.py` now queries `AttendanceRepository.get_session_attendance_list()` on connect.
    - [x] Sends `full_state_sync` payload with full list of present students and their emails.
    - [x] Uses `build_full_state_sync_payload` from `broadcast_helper.py` for standardized format.

### 3. WebSocket Manager Import Cleanup (Stale References)
- **Problem**: 7 files imported from `app.services.websocket_manager` (old file without Redis backplane) instead of `app.services.system.websocket_manager` (with cross-instance Pub/Sub).
- **Completed Tasks**:
    - [x] Updated `board_websocket.py`, `websocket.py`, `main.py`, `telemetry_service.py`, `modules/shared/telemetry/api.py`, `modules/gatepass/service.py`.
    - [x] Added `await manager.start_backplane_listener()` in `main.py` to start Redis Pub/Sub listener on boot.
    - [x] Old `app/services/websocket_manager.py` remains but is no longer imported by any production code. Consider deleting in future cleanup.

### 4. SmartBoard WebSocket Integration Documentation
- [x] Created `docs/contracts/SMARTBOARD_WEBSOCKET_INTEGRATION.md` — covers OTP verify response schema, WS connection URL format, message types (`full_state_sync`, `ATTENDANCE_MARKED`, `ping`/`pong`), reconnection protocol, and test instructions.

### 5. Orphaned Scans (The 404 Vulnerability)
- **Problem**: If students' offline scans sync before the faculty's session seed arrives, the server returns a `404/400` error, causing the mobile app to discard the attendance data permanently.
- **Impact**: Significant potential for false "Absent" marks when the faculty phone has slower connectivity than students.
- **Completed Tasks**:
    - [x] Created `pending_offline_scans` PostgreSQL table via `repositories/pending_scans_repository.py`.
    - [x] Updated `api/v1/attendance_controller.py` to catch `SESSION_INACTIVE` / `SESSION_NOT_FOUND` errors and buffer the scan in `PendingScansService.buffer_scan()`, returning `202 Accepted`.
    - [x] Updated `api/v2/attendance.py` — `StudentScanService.process_scan()` already buffers orphaned offline scans via `PendingScansService.buffer_scan()`.
    - [x] Implemented reconciliation: `session_service.py` and `active_sessions_service.py` call `PendingScansService.reconcile_session()` on both session activation and session end.
    - [x] Deleted stale duplicate `services/pending_scans_service.py` (superseded by `services/attendance/pending_scans_service.py`).

##  HIGH PRIORITY
### 1. SmartBoard Flutter Client — WebSocket Integration
- **Required Tasks**:
    - [ ] Implement WebSocket client in Flutter using `websocket_url` from OTP verify response.
    - [ ] Handle `full_state_sync` on connect to initialize seat grid.
    - [ ] Handle `ATTENDANCE_MARKED` events for real-time seat updates.
    - [ ] Implement reconnection with exponential backoff (3s → 6s → 12s, cap 30s).
    - [ ] Send `ping` every 15-30s, handle `pong` response.
    - [ ] On auth failure (close code 1008), re-verify OTP to get new token.

### 2. AttendanceService.marked_by Dynamic Fix — OBSOLETE
- [x] Superseded: the root `attendance_service.py` this task referred to was deleted (PR #109). Live marking paths set `marked_by` from the `MARKED_BY` / `CORRECTION_BY` constants in `faculty_manual_service.py`; no broadcast hardcodes `"qr_scan"` anymore.

##  Partially Completed Tasks
*These features have a foundational implementation or documentation but require final logic refinement or "wiring."*

### 1. Role-Based Device Reset Enforcement 
- **Current Status**: Fully implemented.
- **Changes**:
    - `request_device_reset_with_role()` in `DeviceService` — enforces student→admin-only, faculty→self-service-or-admin.
    - `POST /api/v1/admin-devices/device/reset` — admin/super_admin one-click reset for any user.
    - `POST /api/v1/student/device/reset/request` + `/confirm` — two-step self-service for faculty.
    - **Pending**: SMTP email integration for faculty self-service magic link.

### 2. Static Attendance Percentages
- **Current Status**: Mathematical logic exists in `AnalyticsService` for on-demand calculation.
- **Remaining Work**:
    - [ ] Shift from a "Pull" model (calculate on request) to a "Push" model (store the result in the `students` table).
    - [ ] Update the `students` schema to include an `attendance_summary` JSON column that stores subject-wise and overall percentages.

### 3. AI Anomaly Tracking
- **Current Status**: `AnomalyDetectionService` is implemented and flags individual records.
- **Remaining Work**:
    - [ ] Integrate anomaly flags into the `intelligence_report` dashboard.
    - [ ] Create a "High-Risk Student" view based on a frequency threshold of suspicious flags.

---

##  Pending Works (Roadmap)
*These features are currently not implemented and require new scripts or background processes.*

### 1. Automated Nightly Compilation (Cron Jobs)
- **Objective**: Run a daily background process at 12:00 AM to process the previous day's data.
- **Required Tasks**:
    - [ ] Implement a `backend/scripts/maintenance/nightly_compilation.py` script.
    - [ ] Script must iterate through all active students and update their `attendance_percentage` based on the previous day's logs.
    - [ ] Set up a scheduler (system crontab) to trigger this script.

### 2. Attendance Threshold Auto-Flagging
- **Objective**: Automatically identify and flag students who fall below the university's 75% attendance requirement.
- **Required Tasks**:
    - [ ] Add logic to the nightly job to compare calculated percentages against the `THRESHOLD_75` constant.
    - [ ] Update student `status` or add a `low_attendance_flag` in PostgreSQL for those below the threshold.
    - [ ] Generate a daily "Shortage Report" for HODs and Principals.

### 3. Automated Security Audit Summaries
- **Objective**: Provide a daily summary of security violations (Device Mismatches, Rooted Devices).
- **Required Tasks**:
    - [ ] Implement a background job to aggregate `security_audit_log` entries.
    - [ ] Generate an automated notification for the Super Admin if more than $X$ critical violations occur in a 24-hour window.

---

**Last Updated**: June 2026
**Status**: Development Active
