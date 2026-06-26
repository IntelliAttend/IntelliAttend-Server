# 📄 IntelliAttend School OS

## K-12 School Attendance Management System — Requirements Specification

**Document Type:** Functional + Non-Functional Requirements
**Version:** v2.0 (School Edition)
**Status:** Approved for Implementation
**Audience:** Backend, SmartBoard, Faculty App, Architecture Review
**Last Updated:** 2026-06-24

---

## 1. Purpose

This document defines the requirements for a **K-12 school attendance management system** where:
- **Teachers** mark attendance (students do not self-report)
- **SmartBoards** display live attendance per period
- **Parents** receive automatic notifications for absent students
- **Admin** generates reports for internal and external compliance

The system replaces paper-based registers with a digital, real-time flow while respecting that students in K-12 schools **do not carry phones** and **attendance authority rests with the teacher**.

---

## 2. Design Philosophy

### 2.1 Teacher as Authority

> **The teacher is the sole authority for attendance decisions.**
> The system records the teacher's marking; it does not validate or challenge it.

### 2.2 Real-Time by Default

Attendance status flows immediately to SmartBoard, admin dashboard, and parent SMS — no polling, no batching.

### 2.3 Offline Resilience

SmartBoard and teacher phones must continue working during network outages. Data syncs when connectivity returns.

### 2.4 Privacy-First

Student attendance data is sensitive. Parent contact info, attendance records, and reports must be access-controlled by role.

---

## 3. Actors

| Actor | Description | Primary Action |
|-------|-------------|----------------|
| **Teacher (Faculty)** | Subject teacher or class teacher | Marks attendance per period |
| **Class Teacher** | Teacher responsible for a homeroom | Oversees daily attendance, reviews reports |
| **SmartBoard** | Display device in each classroom | Shows roster, status, teacher actions |
| **Admin** | School administrator | Configures timetable, generates reports |
| **Parent** | Student's guardian | Receives absence notifications, views reports |
| **Education Dept** | External body | Receives standardized attendance data |

---

## 4. High-Level Workflow

1. School admin configures: classes, sections, subjects, teachers, timetable
2. Each classroom has a **SmartBoard** assigned
3. A **period** starts — the scheduled teacher arrives at the room
4. Teacher authenticates (PIN on board or QR scan from phone)
5. SmartBoard shows the **class roster** for that period
6. Teacher marks attendance:
   - **Bulk**: "All Present" then tap absentees individually
   - **Individual**: Mark each student P (Present) / A (Absent) / L (Late)
   - **Reason**: Select reason for absence (sick, family, unexplained)
7. Attendance is saved → SmartBoard updates live
8. **Parent notification** fires automatically for each absent student
9. Period ends → daily register updated → term report accumulated
10. **End of day**: Daily summary generated for each class

---

## 5. Functional Requirements

---

### 5.1 Timetable & Period Management

#### FR-TT-01: Period Definitions

The system must support a configurable daily period schedule:
- Number of periods per day (e.g., 6 + break + lunch)
- Start/end time for each period
- Break and lunch periods
- Different schedules for different days / class levels

#### FR-TT-02: Teacher-Subject Assignment

Each timetable slot defines:
- Class + Section (e.g., 6A, 7B)
- Subject
- Teacher
- Room
- Day of week + period number

#### FR-TT-03: Homeroom Assignment

Each class must have:
- A **homeroom** (fixed room)
- A **class teacher** assigned
- A list of enrolled students

#### FR-TT-04: Calendar Support

The system must support:
- School holidays (no attendance expected)
- Exam days (modified schedule)
- Special events (assembly period, etc.)

---

### 5.2 Attendance Marking

#### FR-AM-01: Teacher Authentication

Teacher must authenticate before marking:
- **Option A**: PIN code on SmartBoard touchscreen
- **Option B**: QR scan via teacher phone (SmartBoard displays QR)

#### FR-AM-02: Roster Display

SmartBoard must display:
- Current period: subject, class, time remaining
- Full class roster: name, roll number
- Attendance status (P/A/L) for each student
- Bulk action buttons: "Mark All Present", "Clear All"

#### FR-AM-03: Marking Actions

Teacher can:
- Tap a student to toggle P → A → L → P
- Use "Mark All Present" then tap absentees
- Select reason code when marking absent
- Add a note/comment per student
- Undo last action

#### FR-AM-04: Absent Reason Codes

Configurable reason codes:
- `SICK` — Medical absence
- `FAMILY` — Family event
- `UNEXPLAINED` — No reason given
- `LATE` — Arrived after period start
- `EXCUSED` — Pre-approved absence

#### FR-AM-05: Late Arrival Tracking

When marking "Late", teacher records arrival time. System tracks:
- Minutes late
- Cumulative late count per student

#### FR-AM-06: Concurrent Marking

Only **one teacher** can mark attendance for a given class+period at a time. If another teacher tries, they are shown read-only mode.

---

### 5.3 SmartBoard Display

#### FR-SB-01: Period View

SmartBoard shows:
- Current date and time
- Current period: subject name, teacher name, time remaining
- List of upcoming periods today
- Class name + section

#### FR-SB-02: Attendance Grid

Shows all students in the class for this period:
- Name, roll number, photo (optional)
- Current status (Present/Absent/Late) with color coding
- Attendance percentage for the term to date

#### FR-SB-03: Real-Time Sync

Attendance changes by the teacher must appear on the SmartBoard **within 1 second** via WebSocket.

#### FR-SB-04: Teacher QR Login

SmartBoard must display a **rotating QR code** that the teacher scans with their phone to authenticate (alternative to PIN).

---

### 5.4 Parent Notifications

#### FR-PN-01: Absence Alert

When a student is marked absent, the system must notify the parent within **2 minutes** via:
- SMS (primary)
- Email (secondary)

#### FR-PN-02: Daily Summary

At end of each school day, parents receive a summary:
- Periods the student was present / absent
- Total attendance % for the day
- Any late arrivals

#### FR-PN-03: Opt-Out

Parents may opt out of per-period notifications but must still receive daily summaries.

---

### 5.5 Reporting

#### FR-RP-01: Daily Register

Per-class daily attendance sheet showing:
- All students with P/A/L per period
- Per-student daily total
- Class average attendance

#### FR-RP-02: Monthly Report

Per-student monthly summary:
- Attendance % by subject
- Total absent days
- Late arrival count
- Reason breakdown

#### FR-RP-03: Term Report

Official term attendance report for parent-teacher meetings.

#### FR-RP-04: Education Dept Export

Standardized CSV/PDF export with:
- School name, class, section
- Student name, roll number
- Attendance % per term
- Total instructional days

---

## 6. Non-Functional Requirements

### Performance

| Metric | Target |
|--------|--------|
| Attendance save -> SmartBoard update | ≤ 1 second |
| Attendance save -> Parent SMS | ≤ 2 minutes |
| Roster load on SmartBoard | ≤ 2 seconds |
| Daily register generation | ≤ 5 seconds |

### Availability

| Component | Target |
|-----------|--------|
| Core API (marking, roster) | 99.5% uptime |
| SmartBoard offline operation | Full functionality |
| Teacher phone offline marking | Full functionality |

### Security

- All API routes require JWT authentication
- RBAC: Teacher, Class Teacher, Admin, Super Admin roles
- SmartBoard authentication via signed token (not JWT)
- Attendance records are immutable after end of day

### Scalability

- Support up to 50 concurrent classes marking simultaneously
- Support up to 2,000 students per school
- Support multiple schools (multi-tenant)

---

## 7. Error Conditions

| Condition | Behavior |
|-----------|----------|
| Teacher tries to mark wrong period | Reject + show current period |
| Network lost during marking | Queue locally, sync on reconnect |
| SmartBoard offline at period start | Show cached roster, mark offline |
| Duplicate mark for same student+period | Update (last teacher mark wins) |
| Parent SMS fails | Retry 3x, then email fallback |

---

## 8. Acceptance Criteria

- [ ] Teacher can mark all 40 students present in ≤ 10 seconds
- [ ] SmartBoard reflects attendance changes in real time
- [ ] Parent receives SMS within 2 minutes of absence mark
- [ ] Daily register generates at end of day automatically
- [ ] SmartBoard continues working during 30-minute network outage
- [ ] Education dept CSV export matches required format
- [ ] Admin can configure periods, assignments without restart

---

## 8. Firebase Usage

Firebase is used for:
- **Authentication**: Identity provider for teacher/admin login (Firebase Auth)
- **Push Notifications**: FCM (Firebase Cloud Messaging) for parent absence alerts and teacher notifications

**Firestore is NOT used.** All application data resides in PostgreSQL.

---

## 9. Key Differences from College Model

| Aspect | College (v1.x) | School (v2.0) |
|--------|---------------|----------------|
| Who marks | Student (self) | Teacher |
| Student device | Phone + app | None |
| Validation | Trust scoring (QR + GPS + BLE) | Teacher authority |
| Location proof | GPS geofence + Wi-Fi + BLE | Teacher presence in room |
| Anti-proxy | Cryptographic + sensor correlation | N/A (teacher marks) |
| Parent role | None | Core stakeholder |
| Report audience | Faculty, admin | Parents, admin, education dept |
| Timetable | Course-slots, variable | Periods, fixed daily |
| Offline model | Queued student submissions | Queued teacher marks + cached roster |
