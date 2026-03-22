# 📋 IntelliAttend Server: Remaining Tasks & Development Roadmap

This document identifies the features that are currently in progress or awaiting implementation to reach 100% production readiness for the IntelliAttend system.

---

## 🔴 CRITICAL PRIORITY (URGENT FIX)
### 1. Orphaned Scans (The 404 Vulnerability)
- **Problem**: If students' offline scans sync before the faculty's session seed arrives, the server returns a `404/400` error, causing the mobile app to discard the attendance data permanently.
- **Impact**: Significant potential for false "Absent" marks when the faculty phone has slower connectivity than students.
- **Required Tasks**:
    - [ ] Create a `pending_offline_scans` Firestore collection.
    - [ ] Update `attendance_controller.py` to catch `SESSION_INACTIVE` or `SESSION_NOT_FOUND` errors and store the scan in the pending collection for up to 24 hours.
    - [ ] Implement a Firestore Trigger or Background Worker to reconcile pending scans when a session is created/ended.

## ⚠️ Partially Completed Tasks
*These features have a foundational implementation or documentation but require final logic refinement or "wiring."*

### 1. Role-Based Device Reset Enforcement
- **Current Status**: Documented in `DEVICE_RESET_POLICIES.md` and basic reset methods exist in `DeviceService`.
- **Remaining Work**:
    - [ ] Update `DeviceService.request_device_reset` to explicitly check the `ActorRole`.
    - [ ] Strictly restrict `student` ID resets to `admin` or `super_admin` roles only.
    - [ ] Enable `faculty` self-service reset via email verification link.

### 2. Static Attendance Percentages
- **Current Status**: Mathematical logic exists in `AnalyticsService` for on-demand calculation.
- **Remaining Work**:
    - [ ] Shift from a "Pull" model (calculate on request) to a "Push" model (store the result in the `students` collection).
    - [ ] Update the `students` schema to include an `attendance_summary` object that stores subject-wise and overall percentages.

### 3. AI Anomaly Tracking
- **Current Status**: `AnomalyDetectionService` is implemented and flags individual records.
- **Remaining Work**:
    - [ ] Integrate anomaly flags into the `intelligence_report` dashboard.
    - [ ] Create a "High-Risk Student" view based on a frequency threshold of suspicious flags.

---

## 🕒 Pending Works (Roadmap)
*These features are currently not implemented and require new scripts or background processes.*

### 1. Automated Nightly Compilation (Cron Jobs)
- **Objective**: Run a daily background process at 12:00 AM to process the previous day's data.
- **Required Tasks**:
    - [ ] Implement a `backend/scripts/maintenance/nightly_compilation.py` script.
    - [ ] Script must iterate through all active students and update their `attendance_percentage` based on the previous day's logs.
    - [ ] Set up a scheduler (Google Cloud Scheduler or System Crontab) to trigger this script.

### 2. Attendance Threshold Auto-Flagging
- **Objective**: Automatically identify and flag students who fall below the university's 75% attendance requirement.
- **Required Tasks**:
    - [ ] Add logic to the nightly job to compare calculated percentages against the `THRESHOLD_75` constant.
    - [ ] Update student `status` or add a `low_attendance_flag` in Firestore for those below the threshold.
    - [ ] Generate a daily "Shortage Report" for HODs and Principals.

### 3. Automated Security Audit Summaries
- **Objective**: Provide a daily summary of security violations (Device Mismatches, Rooted Devices).
- **Required Tasks**:
    - [ ] Implement a background job to aggregate `security_audit_log` entries.
    - [ ] Generate an automated notification for the Super Admin if more than $X$ critical violations occur in a 24-hour window.

---

**Last Updated**: March 2026  
**Status**: Development Active
