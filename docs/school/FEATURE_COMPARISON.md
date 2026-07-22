# School vs College — Feature Comparison

This document defines the **IntelliAttend School OS** feature set for K-12 schools and explains how it differs from the original college/university attendance system.

---

## Core Philosophy

| Dimension | College Model (Original) | School Model (Now) |
|-----------|------------------------|-------------------|
| Primary user | Student (self-marks) | Teacher (marks for class) |
| Student device | Phone with app | None (no phones allowed) |
| Attendance flow | Scan QR → trust scoring → record | Teacher marks P/A/L → save |
| Location model | Students roam between rooms | Students stay in homeroom |
| Authority | Backend validates student's proof | Teacher is sole authority |

---

## Feature Comparison

### 🟢 School WILL HAVE

| Feature | Description | Priority |
|---------|-------------|----------|
| **Period-based timetable** | Fixed daily periods; teachers assigned to subjects per class | Critical |
| **Homeroom assignment** | Each class (e.g. 6A, 7B) assigned to a fixed room | Critical |
| **Class teacher** | One teacher per class oversees attendance | Critical |
| **Teacher attendance marking** | Mark each student Present / Absent / Late per period | Critical |
| **Bulk marking** | "Mark all present" then tap individual absentees | High |
| **Absent reason codes** | Record reason: sick, family event, unexplained, etc. | High |
| **SmartBoard live display** | Shows current period, roster, attendance grid, teacher info | Critical |
| **Teacher phone marking** | Teacher can also mark via faculty mobile app | High |
| **Daily attendance register** | Per-class per-day summary | Critical |
| **Subject-wise tracking** | Track which teacher taught which subject each period | High |
| **Parent notifications** | Auto SMS/email for absent students per period | Critical |
| **Monthly / term reports** | Attendance summaries for parent-teacher meetings | High |
| **Education dept export** | Standardized data export (CSV/PDF) for compliance | Medium |
| **School calendar** | Holidays, exam days, special schedules | Medium |
| **Late arrival tracking** | Record arrival time for late students | Medium |

### 🔴 School Will NOT HAVE (removed from college model)

| Feature | Why Removed |
|---------|-------------|
| **Student mobile app** | Students don't carry phones in school |
| **QR scanning by students** | No student-side QR interaction |
| **GPS geofencing** | Not needed — all attendance is in-school, teacher-verified |
| **BLE beacon proximity** | No student phones to detect beacons |
| **Wi-Fi fingerprinting** | No student phones to collect Wi-Fi |
| **Trust scoring engine** | No proxy-detection needed — teacher is authority |
| **Anti-proxy detection** | No self-marking = no proxy risk |
| **Device binding for students** | Students don't use devices |
| **PENDING_AUDIT pipeline** | No offline student submissions to audit |
| **Commit queue / batch writer** | No student scan queue |
| **Warming service** | No student cache to hydrate daily |
| **Session reminders to students** | Students don't receive push notifications |
| **Course/elective registration** | All students in a class take same subjects |
| **Semester credit system** | Terms, not credits |
| **Student-side validation** | All validation is teacher-side |
| **Replay attack prevention** | Teacher marks are authoritative, not cryptographic |
| **Student device fingerprinting** | No student devices to fingerprint |
| **Firestore** | Database is PostgreSQL only; Firebase used for Auth + FCM only |

---

## Key Workflow Differences

### College Flow (OLD)
```
Faculty starts session → Student scans QR on phone →
Phone collects GPS/Wi-Fi/BLE → Submits to server →
Trust engine scores → Decision (Accept/Flag/Reject) → Audit
```

### School Flow (NEW)
```
Teacher logs in (phone or board) → Selects period/class →
Roster displayed on SmartBoard →
Teacher marks P/A/L for each student (bulk or individual) →
Attendance saved → Parent notified if absent →
Period ends → Daily register updated
```

---

## Data Model Changes

| Entity | College | School |
|--------|---------|--------|
| Student | Has a `roll_number`, `section_id` | Has `roll_number`, `class_id`, `homeroom_id` |
| Teacher | Faculty with `employee_id` | Teacher with subjects, assigned classes |
| Section | Academic group (CSE-A) | Class group (6A, 7B) |
| Timetable | Course-based, variable slots | Period-based, fixed daily schedule |
| Room | Lecture hall (many sections use) | Homeroom (one class assigned) |
| Attendance | QR scan record per session | Teacher mark per student per period |
| Parent | Not in system | Direct stakeholder with contact info |

---

## Migration Notes

When moving from college to school model:
1. `student_profiles` needs `class_id`, `homeroom_id`, `parent_contact`
2. `timetable_slots` needs `period_number`, `is_homeroom` flag
3. New `periods` table: defines daily period schedule (period 1: 8:30-9:15, etc.)
4. New `parent_contacts` table: parent phone/email per student
5. `attendance_records` changes: now teacher-submitted, not student-submitted
6. `attendance_sessions` simplified: no trust scores, no scan payloads
7. Remove: `trust_engine`, `device_binding`, `pending_audit`, `warming_service`
