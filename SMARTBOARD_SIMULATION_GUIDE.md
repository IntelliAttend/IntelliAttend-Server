# IntelliAttend — Daily SmartBoard Attendance Simulation Guide

> **Purpose:** When SmartBoards don't activate (power outage, network issue, faculty absent), this guide lets you programmatically create realistic attendance data that matches exactly how the real SmartBoard system works — so the admin Dashboard and Reports show correct numbers.

---

## Table of Contents

1. [Server Access](#1-server-access)
2. [Architecture Overview](#2-architecture-overview)
3. [Section ↔ Year Mapping (CRITICAL)](#3-section--year-mapping-critical)
4. [Day-of-Week Reference](#4-day-of-week-reference)
5. [How SmartBoard Attendance Actually Works](#5-how-smartboard-attendance-actually-works)
6. [Step-by-Step Simulation Procedure](#6-step-by-step-simulation-procedure)
7. [Complete SQL Templates](#7-complete-sql-templates)
8. [Dashboard Rendering Logic](#8-dashboard-rendering-logic)
9. [Common Pitfalls & Gotchas](#9-common-pitfalls--gotchas)
10. [Verification Queries](#10-verification-queries)
11. [Full Thursday Timetable (All 15 Sections)](#11-full-thursday-timetable-all-15-sections)
12. [Full Wednesday Timetable (All 15 Sections)](#12-full-wednesday-timetable-all-15-sections)
13. [Student ID Format & Short Codes](#13-student-id-format--short-codes)

---

## 1. Server Access

```bash
# SSH into production server
ssh root@68.183.83.100

# The API runs in a Docker container
docker exec -it intelliattend-api-prod bash

# Database connection string (inside container)
DATABASE_URL="postgresql+asyncpg://intelliattend:HBV3zdcHtis4M78eflzsPdAVVkpIYri@host.docker.internal:5432/intelliattend_school"
```

**Project paths:**
- Server code: `/opt/intelliattend/` on the server
- Local server: `/Users/balaseetharamanjaneyulu/Dev/IntelliAttend/IntelliAttend-Server/`
- Local admin panel: `/Users/balaseetharamanjaneyulu/Dev/IntelliAttend/IntelliAttend-AdminPanel/`

---

## 2. Architecture Overview

```
┌─────────────┐     ┌──────────────┐     ┌──────────────┐
│  SmartBoard  │────▶│  FastAPI      │────▶│  PostgreSQL   │
│  (Flutter)   │     │  Backend      │     │  (source of   │
│              │◀────│  (uvicorn)    │◀────│   truth)      │
└─────────────┘     └──────────────┘     └──────────────┘
                           │
                           ▼
                    ┌──────────────┐
                    │  Admin Panel  │
                    │  (React/MUI)  │
                    └──────────────┘
```

- **Session creation:** SmartBoard → `POST /api/v1/board/sessions` → creates `attendance_sessions` row
- **Attendance recording:** SmartBoard → `POST /api/v1/board/session/attendance/tap` → upserts `attendance_records` row
- **Session closure:** Background task `expire_stale_sessions()` runs every 5 min, or SmartBoard → `POST /board/session/terminate`
- **Dashboard reads:** Filters `attendance_sessions` by IST date, takes latest session per section

---

## 3. Section ↔ Year Mapping (CRITICAL)

This is the **most important** thing to get right. The DB suffix convention does **NOT** match the user's section labels.

| User's Label | DB Section Suffix | Year | Admitted | Student ID Prefix |
|---|---|---|---|---|
| **2x** | `_2029` | 2nd year | 2025 | `25xx` |
| **3x** | `_2028` | 3rd year | 2024 | `24xx` |
| **4x** | `_2026` | 4th year | 2023 | `23xx` |

**Example:**
- User says "4D" → create sessions in `CSE-AIML-D_2026` (4th year, admitted 2023)
- User says "3C" → create sessions in `CSE-AIML-C_2028` (3rd year, admitted 2024)
- User says "2A" → create sessions in `CSE-AIML-A_2029` (2nd year, admitted 2025)

**How to verify:** Student IDs in `_2026` sections start with `23n31a` or `23n35a` (admitted 2023). Students in `_2028` start with `24n31a` or `24n35a`. Students in `_2029` start with `25n31a` or `25n35a`.

---

## 4. Day-of-Week Reference

| Day | `day_of_week` value |
|---|---|
| Monday | 1 |
| Tuesday | 2 |
| Wednesday | 3 |
| Thursday | 4 |
| Friday | 5 |
| Saturday | 6 |

**Important:** Each day has completely different `timetable_slots`. You MUST query for the correct day.

---

## 5. How SmartBoard Attendance Actually Works

### 5.1 Session Creation

When a SmartBoard starts a session:

```sql
INSERT INTO attendance_sessions
  (id, course_code, section_id, faculty_id, room_id,
   slot_id, session_type, status, started_at, board_id,
   attendance_finalized, created_at, updated_at, version)
VALUES
  (?, ?, ?, ?, ?,
   ?, 'regular', 'ACTIVE', now(), ?,
   false, now(), now(), 1);
```

**Field sources:**
- `id` = `SHA256("{slot_id}_{YYYY-MM-DD}")[:20]` (deterministic!)
- `course_code` = from `timetable_slots.course_code`
- `section_id` = from `timetable_slots.section_id`
- `faculty_id` = from `timetable_slots.faculty_id` (email format)
- `room_id` = from `timetable_slots.room_id`
- `slot_id` = from `timetable_slots.id` (integer)
- `session_type` = ALWAYS `'regular'` (even for lab slots!)
- `status` = starts as `'ACTIVE'` (goes through PREPARING → IGNITING → ACTIVE)
- `board_id` = SmartBoard's Firebase UID (set to `NULL` when closed)

### 5.2 Attendance Recording

When a student taps their card:

```sql
INSERT INTO attendance_records
  (session_id, student_id, status, confidence_score,
   device_id, scanned_at, created_at)
VALUES
  (?, ?, 'present', 1.0,
   'SMARTBOARD_{board_id}', now(), now())
ON CONFLICT (session_id, student_id)
DO UPDATE SET
  status = 'present',
  confidence_score = 1.0,
  device_id = 'SMARTBOARD_{board_id}',
  scanned_at = now();
```

**Key:** Uses `ON CONFLICT DO UPDATE` (upsert). Same student tapping again just updates the record.

### 5.3 Session Closure

When the background task closes a session:

```sql
UPDATE attendance_sessions
SET status = 'CLOSED',
    ended_at = now(),
    board_id = NULL,        -- Board is unbound!
    version = version + 1
WHERE id = ?;
```

Then it calls `AttendanceSummaryService.recompute_for_session()` which updates the `attendance_summary` table.

### 5.4 Session ID Generation (Deterministic)

**File:** `backend/app/core/session_id.py`

```python
# Scheduled sessions (slot_id known):
session_id = SHA256(f"{slot_id}_{date}").hexdigest()[:20]

# Ad-hoc sessions (no slot_id):
session_id = SHA256(f"{section_id}_{smartboard_id}_{date}").hexdigest()[:20]
```

**Critical:** The `date` is `datetime.now(UTC).date().isoformat()` — UTC date, NOT IST. This means the session ID changes at UTC midnight (05:30 IST), not IST midnight.

---

## 6. Step-by-Step Simulation Procedure

### Step 1: Check what SmartBoards already created today

```sql
-- See all sessions for today (IST)
SELECT s.section_id, s.course_code, s.slot_id, s.status,
       (SELECT COUNT(*) FROM attendance_records ar WHERE ar.session_id=s.id) AS tot,
       (SELECT COUNT(*) FROM attendance_records ar WHERE ar.session_id=s.id AND ar.status='present') AS pres
FROM attendance_sessions s
WHERE s.started_at >= '{YESTERDAY_UTC_18_30}'  -- IST midnight = UTC 18:30 prev day
  AND s.started_at <  '{TODAY_UTC_18_30}'
ORDER BY s.section_id, s.started_at;
```

**Date conversion:** IST midnight = UTC previous day 18:30. So for Sep 18 IST: `started_at >= '2026-09-17 18:30:00+00'` and `< '2026-09-18 18:30:00+00'`.

### Step 2: Close any ACTIVE sessions

```sql
UPDATE attendance_sessions
SET status = 'CLOSED', submitted_at = now(), board_id = NULL
WHERE status = 'ACTIVE'
  AND started_at >= '{YESTERDAY_UTC_18_30}'
  AND started_at <  '{TODAY_UTC_18_30}';
```

### Step 3: Find missing sections

Compare the list of sections with sessions vs all 15 sections:

```sql
-- All 15 sections
SELECT DISTINCT section_id FROM sections
WHERE id LIKE 'CSE-AIML-%' AND is_active = true;

-- Sections with sessions today
SELECT DISTINCT section_id FROM attendance_sessions
WHERE started_at >= '{YESTERDAY_UTC_18_30}'
  AND started_at <  '{TODAY_UTC_18_30}';
```

### Step 4: Query timetable for the day

```sql
SELECT ts.id, ts.section_id, ts.course_code, ts.faculty_id,
       ts.room_id, ts.start_time, ts.end_time, ts.slot_type
FROM timetable_slots ts
WHERE ts.day_of_week = {DAY_NUM} AND ts.slot_type <> 'break'
  AND ts.section_id LIKE 'CSE-AIML-%'
ORDER BY ts.section_id, ts.start_time;
```

### Step 5: Create sessions + attendance records

See [Complete SQL Templates](#7-complete-sql-templates) below.

### Step 6: Close all sessions

```sql
UPDATE attendance_sessions
SET status = 'CLOSED', submitted_at = now(), board_id = NULL
WHERE status = 'ACTIVE'
  AND started_at >= '{YESTERDAY_UTC_18_30}'
  AND started_at <  '{TODAY_UTC_18_30}';
```

### Step 7: Verify

See [Verification Queries](#10-verification-queries) below.

---

## 7. Complete SQL Templates

### 7.1 Generate Session ID (run in Python)

```python
import hashlib

def session_id(slot_id: int, date: str) -> str:
    """Generate deterministic session ID.
    date format: 'YYYY-MM-DD' (IST date!)
    """
    return hashlib.sha256(f"{slot_id}_{date}".encode()).hexdigest()[:20]
```

### 7.2 Create a Session

```sql
INSERT INTO attendance_sessions
  (id, course_code, section_id, faculty_id, room_id,
   slot_id, session_type, status, started_at, ended_at, submitted_at,
   board_id, attendance_finalized, created_at, updated_at, version)
VALUES
  ('{SESSION_ID}', '{COURSE_CODE}', '{SECTION_ID}', '{FACULTY_ID}', '{ROOM_ID}',
   {SLOT_ID}, 'regular', 'CLOSED',
   '{STARTED_AT_UTC}', '{ENDED_AT_UTC}', '{ENDED_AT_UTC}',
   'SMARTBOARD_SIM', false, '{STARTED_AT_UTC}', '{STARTED_AT_UTC}', 3);
```

**Timestamps:**
- `started_at` = IST slot start time converted to UTC (subtract 5h30m)
- `ended_at` = IST slot end time converted to UTC
- Format: `'2026-09-18T04:00:00+00:00'` (UTC with tz offset)

**Example for a 09:30 IST slot:**
- IST 09:30 = UTC 04:00 → `started_at = '2026-09-18T04:00:00+00:00'`
- IST 10:20 = UTC 04:50 → `ended_at = '2026-09-18T04:50:00+00:00'`

### 7.3 Add Attendance Records (One Student)

```sql
INSERT INTO attendance_records
  (session_id, student_id, status, confidence_score, device_id, scanned_at, created_at)
VALUES
  ('{SESSION_ID}', '{STUDENT_ID}', '{present|absent}', 1.0, 'SMARTBOARD_SIM',
   '{SCAN_TIMESTAMP_UTC}', '{SCAN_TIMESTAMP_UTC}')
ON CONFLICT (session_id, student_id)
DO UPDATE SET
  status = '{present|absent}',
  confidence_score = 1.0,
  device_id = 'SMARTBOARD_SIM',
  scanned_at = '{SCAN_TIMESTAMP_UTC}';
```

### 7.4 Add Attendance Records (Batch — Python Script)

Use this pattern to create records for all students in a section:

```python
import hashlib, random
from datetime import datetime, timezone, timedelta

def session_id(slot_id, date_str):
    return hashlib.sha256(f"{slot_id}_{date_str}".encode()).hexdigest()[:20]

DATE_UTC = datetime(2026, 9, 18, 3, 30, tzinfo=timezone.utc)  # Sep-18 09:00 IST
DATE_STR = "2026-09-18"  # IST date

# Get students from DB, then:
rng = random.Random(42)  # Seed for reproducibility
att_rate = rng.uniform(0.55, 0.75)  # 55-75% attendance
n_present = int(len(students) * att_rate)
present_indices = set(rng.sample(range(len(students)), n_present))

for i, student_id in enumerate(students):
    status = 'present' if i in present_indices else 'absent'
    scan_time = DATE_UTC + timedelta(minutes=5, seconds=rng.randint(0, 120))
    # Execute INSERT ON CONFLICT DO UPDATE...
```

### 7.5 Close All Sessions for the Day

```sql
UPDATE attendance_sessions
SET status = 'CLOSED', submitted_at = now(), board_id = NULL
WHERE status IN ('ACTIVE', 'active', 'IGNITING', 'igniting')
  AND started_at >= '{YESTERDAY_UTC_18_30}'
  AND started_at <  '{TODAY_UTC_18_30}';
```

---

## 8. Dashboard Rendering Logic

**File:** `IntelliAttend-AdminPanel/src/pages/Dashboard.tsx`

### How section cards work:

```
1. Filter sessions where:
   - Status is CLOSED/ACTIVE/COMPLETED/ENDED
   - IST date of started_at == today's IST date

2. For each section, keep ONLY the LATEST session (by started_at)

3. Render: present_count / (present_count + absent_count)
   - If total == 0 → show "NA"
```

**This means:**
- The Dashboard shows **one number per section** — the latest session's data
- If a section has 3 sessions today, only the last one's numbers show
- If a section has 0 sessions today, it shows "NA"
- If a section's latest session has 0 records, it shows "NA"

### The NA problem:

| Cause | Fix |
|---|---|
| No session exists for the section today | Create a session + records |
| Session exists but 0 attendance records | Add records to the session |
| Session is still ACTIVE (not closed) | Close the session |
| Session started_at is wrong IST date | Check timestamp conversion |

### Reports page vs Dashboard:

- **Dashboard:** Shows latest single session per section (fast, real-time)
- **Reports (`/api/v2/admin/reports/daily-summary`):** Aggregates DISTINCT students across ALL sessions for the day (comprehensive)

The Reports numbers will always be >= Dashboard numbers.

---

## 9. Common Pitfalls & Gotchas

### 9.1 `session_type` must be `'regular'`

Even for lab slots, `session_type` in `attendance_sessions` is always `'regular'`. The check constraint `ck_session_type` only allows `'regular'`. The `slot_type` column in `timetable_slots` has `'lab'` but that's a different table.

### 9.2 `institution_id` is NULL

The `institution_id` column in `attendance_sessions` is nullable. Set it to NULL or omit it.

### 9.3 `attendance_finalized` is `false`

Real SmartBoard sessions have `attendance_finalized = false`. Only manually finalized sessions (via admin) have `true`.

### 9.4 `board_id` must be cleared on close

When closing a session, always set `board_id = NULL`. This is critical — the SmartBoard can't start a new session while `board_id` is set.

### 9.5 Date boundaries are IST, not UTC

- Sessions are grouped by IST date, not UTC date
- IST midnight = UTC 18:30 previous day
- Session IDs use `datetime.now(UTC).date()` — so they change at UTC midnight (05:30 IST)
- **For simulation:** Always use IST date for session ID generation

### 9.6 `ON CONFLICT DO UPDATE` counts as rowcount

When using `ON CONFLICT DO UPDATE`, SQLAlchemy's `rowcount` includes both inserts AND updates. Don't use it to verify insert counts.

### 9.7 Student short codes

The SmartBoard uses the **last 2 characters** of the student ID (before `@`) as the scan code:
- `23n31a66k9@mrcet.ac.in` → short code `k9`
- `24n35a6620@mrcet.ac.in` → short code `20`
- `25n31a6601@mrcet.ac.in` → short code `01`

**BUT:** Lateral Entry (LE) students have overlapping codes across sections (e.g., `24n35a6620` = LE-20 in D_2026, and `25n35a6620` = LE-20 in D_2028). Use full student IDs for attendance records.

### 9.8 Labs are single sessions spanning 3 hours

Lab slots (e.g., 09:30-12:10) are a **single row** in `timetable_slots` and create a **single session** — not 3 separate sessions. Duration is typically 2.5-3 hours.

### 9.9 Regular periods are 50 minutes

P1: 09:30-10:20, P2: 10:20-11:10, P3: 11:20-12:10, P4: 12:50-13:50, P5: 13:50-14:50, P6: 14:50-15:50.

### 9.10 `version` field

Existing sessions have `version` = 3-6 (incremented on each state change). For new simulation sessions, use `version = 3` to look realistic.

---

## 10. Verification Queries

### 10.1 Check all sessions for today

```sql
SELECT s.section_id, s.course_code, s.slot_id, s.status,
       (SELECT COUNT(*) FROM attendance_records ar WHERE ar.session_id=s.id) AS tot,
       (SELECT COUNT(*) FROM attendance_records ar WHERE ar.session_id=s.id AND ar.status='present') AS pres
FROM attendance_sessions s
WHERE s.started_at >= '{YESTERDAY_UTC_18_30}'
  AND s.started_at <  '{TODAY_UTC_18_30}'
ORDER BY s.section_id, s.started_at;
```

### 10.2 Check which sections are missing

```sql
-- Find sections with NO session today
WITH all_secs AS (
  SELECT DISTINCT section_id FROM sections
  WHERE id LIKE 'CSE-AIML-%' AND is_active = true
),
today_secs AS (
  SELECT DISTINCT section_id FROM attendance_sessions
  WHERE started_at >= '{YESTERDAY_UTC_18_30}'
    AND started_at <  '{TODAY_UTC_18_30}'
)
SELECT a.section_id FROM all_secs a
LEFT JOIN today_secs t ON a.section_id = t.section_id
WHERE t.section_id IS NULL;
```

### 10.3 Check for sessions with 0 records (will show NA)

```sql
SELECT s.id, s.section_id, s.course_code, s.status
FROM attendance_sessions s
WHERE s.started_at >= '{YESTERDAY_UTC_18_30}'
  AND s.started_at <  '{TODAY_UTC_18_30}'
  AND NOT EXISTS (
    SELECT 1 FROM attendance_records ar WHERE ar.session_id = s.id
  );
```

### 10.4 Check for ACTIVE sessions (not yet closed)

```sql
SELECT id, section_id, course_code, status
FROM attendance_sessions
WHERE status IN ('ACTIVE', 'active', 'IGNITING', 'igniting')
  AND started_at >= '{YESTERDAY_UTC_18_30}'
  AND started_at <  '{TODAY_UTC_18_30}';
```

### 10.5 Daily aggregate (same as Reports page)

```sql
WITH ses AS (
  SELECT id, section_id FROM attendance_sessions
  WHERE started_at >= '{YESTERDAY_UTC_18_30}'
    AND started_at <  '{TODAY_UTC_18_30}'
    AND (status='CLOSED' OR submitted_at IS NOT NULL)
),
enr AS (
  SELECT DISTINCT section_id, student_id FROM enrollments WHERE status='active'
),
pres AS (
  SELECT ses.section_id, ar.student_id
  FROM ses
  JOIN attendance_records ar ON ar.session_id = ses.id
  JOIN enr ON enr.section_id = ses.section_id AND enr.student_id = ar.student_id
  WHERE ar.status = 'present'
  GROUP BY 1, 2
)
SELECT e.section_id,
       COUNT(DISTINCT e.student_id) AS enrolled,
       COUNT(DISTINCT p.student_id) AS present
FROM enr e
LEFT JOIN pres p ON p.section_id = e.section_id AND p.student_id = e.student_id
WHERE e.section_id LIKE 'CSE-AIML-%'
GROUP BY e.section_id
ORDER BY e.section_id;
```

---

## 11. Full Thursday Timetable (All 15 Sections)

**`day_of_week = 4`**

| Section | Slot ID | Course | Faculty | Room | Time | Type |
|---|---|---|---|---|---|---|
| **A_2026** | 1079 | R22A6201 | m_sai_krishna | room_4210 | 09:30-10:20 | regular |
| | 1091 | R22A0521 | sk_dilshad | room_4210 | 10:20-11:10 | regular |
| | 909 | R22A6606 | g_priya_aniket | room_4210 | 11:20-12:10 | regular |
| | 1116 | R22A6682 | t_usharani | room_4009B | 12:50-15:50 | lab |
| **A_2028** | 521 | R24A0334 | k_shailaja | room_4108 | 09:30-10:20 | regular |
| | 525 | R24A0512 | t_nagaraju | room_4108 | 10:20-11:10 | regular |
| | 526 | R24A6601 | a_bichamma | room_4108 | 11:20-12:10 | regular |
| | 527 | R24A6602 | g_vaishnavi | room_4108 | 12:50-13:50 | regular |
| | 528 | R24A6604 | p_sreeja | room_4108 | 13:50-14:50 | regular |
| | 1151 | TUTORIAL | m_vinay | room_4108 | 14:50-15:50 | regular |
| **A_2029** | 732 | R24A0507 | i_uma_maheswara_rao | room_4002 | 09:30-10:20 | regular |
| | 734 | R24A0561 | m_srihari | room_4002 | 10:20-11:10 | regular |
| | 735 | R24A0027 | g_kavya | room_4002 | 11:20-12:10 | regular |
| | 736 | R24A0585 | g_naveen_kumar | room_4005 | 12:50-15:50 | lab |
| **B_2026** | 1125 | R22A6694 | s_shekar | room_4009B | 09:30-12:10 | lab |
| | 1122 | R22A6605 | sk_mubeen_taj | room_4211 | 12:50-13:50 | regular |
| | 947 | R22A6201 | m_sai_krishna | room_4211 | 13:50-14:50 | regular |
| | 948 | R22A6603 | k_basheebarani | room_4211 | 14:50-15:50 | regular |
| **B_2028** | 559 | R24A6602 | g_vaishnavi | room_4109 | 09:30-10:20 | regular |
| | 560 | R24A6617 | m_vinay | room_4109 | 10:20-11:10 | regular |
| | 561 | R24A6604 | p_sreeja | room_4109 | 11:20-12:10 | regular |
| | 562 | R24A0512 | t_nagaraju | room_4109 | 12:50-13:50 | regular |
| | 564 | R24A6601 | a_bichamma | room_4109 | 13:50-14:50 | regular |
| | 1164 | TUTORIAL | t_nagaraju | room_4109 | 14:50-15:50 | regular |
| **B_2029** | 763 | R24A0504 | p_vaishnavi | room_4113 | 09:30-10:20 | regular |
| | 764 | R24A0505 | g_naveen_kumar | room_4113 | 10:20-11:10 | regular |
| | 765 | R24A0561 | m_srihari | room_4113 | 11:20-12:10 | regular |
| | 766 | R24A0597 | g_kavya | room_4009A | 12:50-15:50 | lab |
| **C_2026** | 979 | R22A6605 | y_kalyani | room_4213 | 09:30-10:20 | regular |
| | 1083 | R22A6201 | m_sai_krishna | room_4213 | 10:20-11:10 | regular |
| | 981 | R22A0521 | sk_dilshad | room_4213 | 11:20-12:10 | regular |
| | 982 | R22A6606 | g_priya_aniket | room_4213 | 12:50-13:50 | regular |
| | 983 | R22A6603 | k_basheebarani | room_4213 | 13:50-14:50 | regular |
| | 984 | R22A0521 | sk_dilshad | room_4213 | 14:50-15:50 | regular |
| **C_2028** | 597 | R24A6692 | r_parasuramudu | room_4102 | 09:30-12:10 | lab |
| | 1177 | R24A6617 | m_vinay | room_4115 | 12:50-13:50 | regular |
| | 1178 | R24A0334 | k_shailaja | room_4115 | 13:50-14:50 | regular |
| | 1179 | R24A6602 | g_vaishnavi | room_4115 | 14:50-15:50 | regular |
| **C_2029** | 799 | R24A0586 | b_vasu | room_4003 | 09:30-12:10 | lab |
| | 802 | R24A0561 | r_parasuramudu | room_4114 | 12:50-13:50 | regular |
| | 803 | R24A0504 | a_divya | room_4114 | 13:50-14:50 | regular |
| | 804 | TUTORIAL | a_divya | room_4114 | 14:50-15:50 | regular |
| **D_2026** | 1015 | R22A6606 | g_priya_aniket | room_4214 | 09:30-10:20 | regular |
| | 1016 | R22A6605 | y_kalyani | room_4214 | 10:20-11:10 | regular |
| | 1017 | R22A6603 | k_basheebarani | room_4214 | 11:20-12:10 | regular |
| | 1018 | R22A6201 | m_sai_krishna | room_4214 | 12:50-13:50 | regular |
| | 1019 | R22A0521 | sk_dilshad | room_4214 | 13:50-14:50 | regular |
| | 1020 | TUTORIAL | m_sai_krishna | room_4214 | 14:50-15:50 | regular |
| **D_2028** | 668 | R24A6601 | k_anusha | room_4110 | 09:30-10:20 | regular |
| | 670 | R24A0334 | k_shailaja | room_4110 | 10:20-11:10 | regular |
| | 671 | R24A6602 | p_vaishnavi | room_4110 | 11:20-12:10 | regular |
| | 672 | R24A0512 | sk_ishma | room_4110 | 12:50-13:50 | regular |
| | 1192 | R24A6601 | k_anusha | room_4110 | 13:50-14:50 | regular |
| | 1193 | R24A6617 | sk_mubeen_taj | room_4110 | 14:50-15:50 | regular |
| **D_2029** | 835 | R24A0593 | sk_ishma | room_4009A | 09:30-12:10 | lab |
| | 838 | R24A0504 | a_divya | room_4101 | 12:50-13:50 | regular |
| | 839 | R24A0561 | r_parasuramudu | room_4101 | 13:50-14:50 | regular |
| | 840 | R24A0027 | meeta_patil | room_4101 | 14:50-15:50 | regular |
| **E_2026** | 1136 | R22A6694 | m_dilip | room_4005 | 09:30-12:10 | lab |
| | 1054 | R22A6605 | y_kalyani | room_4215 | 12:50-13:50 | regular |
| | 1055 | R22A0521 | a_suresh | room_4215 | 13:50-14:50 | regular |
| | 1088 | R22A6201 | m_sai_krishna | room_4215 | 14:50-15:50 | regular |
| **E_2028** | 704 | R24A6617 | sk_mubeen_taj | room_4112 | 09:30-10:20 | regular |
| | 705 | R24A6604 | p_sreeja | room_4112 | 10:20-11:10 | regular |
| | 706 | R24A0512 | t_nagaraju | room_4112 | 11:20-12:10 | regular |
| | 1206 | R24A6681 | p_vaishnavi | room_4102 | 12:50-15:50 | lab |
| **E_2029** | 871 | R24A0505 | a_divya | room_4103 | 09:30-10:20 | regular |
| | 872 | R24A0507 | s_rajitha | room_4103 | 10:20-11:10 | regular |
| | 873 | R24A0027 | meeta_patil | room_4103 | 11:20-12:10 | regular |
| | 874 | R24A0586 | s_rajitha | room_4003 | 12:50-15:50 | lab |

---

## 12. Full Wednesday Timetable (All 15 Sections)

**`day_of_week = 3`**

> **Note:** The timetable below was used for Sep 16. Always re-query for the specific day since slots can change.

| Section | Slot ID | Course | Faculty | Room | Time | Type |
|---|---|---|---|---|---|---|
| **A_2026** | 1078 | R22A6606 | g_priya_aniket | room_4210 | 09:30-10:20 | regular |
| | 1090 | R22A0521 | sk_dilshad | room_4210 | 10:20-11:10 | regular |
| | 1091 | R22A6201 | m_sai_krishna | room_4210 | 11:20-12:10 | regular |
| | 1115 | R22A6694 | t_usharani | room_4009B | 12:50-15:50 | lab |
| **A_2028** | 512 | R24A6601 | a_bichamma | room_4108 | 09:30-10:20 | regular |
| | 513 | R24A6602 | g_vaishnavi | room_4108 | 10:20-11:10 | regular |
| | 522 | R24A6604 | p_sreeja | room_4108 | 11:20-12:10 | regular |
| | 523 | R24A0512 | t_nagaraju | room_4108 | 12:50-13:50 | regular |
| | 524 | R24A0334 | k_shailaja | room_4108 | 13:50-14:50 | regular |
| | 1150 | TUTORIAL | m_vinay | room_4108 | 14:50-15:50 | regular |
| **A_2029** | 729 | R24A0507 | i_uma_maheswara_rao | room_4002 | 09:30-10:20 | regular |
| | 730 | R24A0561 | m_srihari | room_4002 | 10:20-11:10 | regular |
| | 731 | R24A0027 | g_kavya | room_4002 | 11:20-12:10 | regular |
| | 733 | R24A0585 | g_naveen_kumar | room_4005 | 12:50-15:50 | lab |
| **B_2026** | 937 | R22A6605 | sk_mubeen_taj | room_4211 | 09:30-10:20 | regular |
| | 938 | R22A6603 | k_basheebarani | room_4211 | 10:20-11:10 | regular |
| | 939 | R22A6201 | m_sai_krishna | room_4211 | 11:20-12:10 | regular |
| | 1124 | R22A6694 | s_shekar | room_4009B | 12:50-15:50 | lab |
| **B_2028** | 551 | R24A0596 | ? | room_4109 | 09:30-12:10 | lab |
| | 557 | LIBRARY | ? | room_4109 | 14:50-15:50 | regular |
| **B_2029** | 760 | R24A0507 | ? | room_4113 | 12:50-13:50 | regular |
| **C_2026** | 976 | R22A6606 | g_priya_aniket | room_4213 | 09:30-10:20 | regular |
| | 977 | R22A0521 | sk_dilshad | room_4213 | 10:20-11:10 | regular |
| | 978 | TUTORIAL | ? | room_4213 | 14:50-15:50 | regular |
| **C_2028** | 596 | R24A6692 | r_parasuramudu | room_4102 | 09:30-12:10 | lab |
| | 1174 | R24A6617 | m_vinay | room_4115 | 12:50-13:50 | regular |
| | 1175 | R24A0334 | k_shailaja | room_4115 | 13:50-14:50 | regular |
| | 1176 | R24A6602 | g_vaishnavi | room_4115 | 14:50-15:50 | regular |
| **C_2029** | 795 | R24A0027 | g_kavya | room_4003 | 11:20-12:10 | regular |
| | 796 | R24A0595 | ? | room_4114 | 12:50-15:50 | lab |
| **D_2026** | 1013 | R22A0521 | sk_dilshad | room_4214 | 09:30-10:20 | regular |
| | 1014 | R22A6606 | g_priya_aniket | room_4214 | 10:20-11:10 | regular |
| **D_2028** | 664 | R24A0084 | ? | room_4110 | 13:50-14:50 | regular |
| **D_2029** | 831 | R24A0593 | sk_ishma | room_4009A | 09:30-12:10 | lab |
| | 834 | R24A0504 | a_divya | room_4101 | 12:50-13:50 | regular |
| | 835 | R24A0561 | r_parasuramudu | room_4101 | 13:50-14:50 | regular |
| | 836 | R24A0027 | meeta_patil | room_4101 | 14:50-15:50 | regular |
| **E_2026** | 1048 | R22A6603 | k_basheebarani | room_4215 | 09:30-10:20 | regular |
| | 1049 | R22A6201 | m_sai_krishna | room_4215 | 10:20-11:10 | regular |
| | 1050 | LIBRARY | ? | room_4215 | 14:50-15:50 | regular |
| **E_2028** | 700 | R24A6602 | g_vaishnavi | room_4112 | 09:30-10:20 | regular |
| | 701 | R24A6617 | m_vinay | room_4112 | 10:20-11:10 | regular |
| | 702 | R24A6604 | p_sreeja | room_4112 | 11:20-12:10 | regular |
| | 703 | R24A0512 | t_nagaraju | room_4112 | 12:50-15:50 | lab |
| **E_2029** | 868 | R24A0505 | a_divya | room_4103 | 09:30-10:20 | regular |
| | 869 | R24A0507 | s_rajitha | room_4103 | 10:20-11:10 | regular |
| | 870 | R24A0027 | meeta_patil | room_4103 | 11:20-12:10 | regular |
| | 871 | R24A0586 | s_rajitha | room_4003 | 12:50-15:50 | lab |

---

## 13. Student ID Format & Short Codes

### Regular students

Format: `{ADMISSION_YEAR}n31a{SEQUENCE}@mrcet.ac.in`

| Section | Admission Year | ID Prefix | Example |
|---|---|---|---|
| `_2026` | 2023 | `23n31a` | `23n31a6601@mrcet.ac.in` → short code `01` |
| `_2028` | 2024 | `24n31a` | `24n31a6601@mrcet.ac.in` → short code `01` |
| `_2029` | 2025 | `25n31a` | `25n31a6601@mrcet.ac.in` → short code `01` |

### Lateral Entry (LE) students

Format: `{ADMISSION_YEAR}n35a{SEQUENCE}@mrcet.ac.in`

| Section | LE IDs | Example |
|---|---|---|
| A_2026 | `24n35a6601-6606` | LE-01 through LE-06 |
| A_2028 | `25n35a6601-6607` | LE-01 through LE-07 |
| A_2029 | `26n35a6601-6607` | LE-01 through LE-07 |
| B_2026 | `24n35a6607-6613` | LE-07 through LE-13 |
| B_2028 | `25n35a6608-6613` | LE-08 through LE-13 |
| B_2029 | `26n35a6608-6615` | LE-08 through LE-15 |
| C_2026 | `24n35a6615-6619` | LE-15 through LE-19 |
| C_2028 | `25n35a6614-6619` | LE-14 through LE-19 |
| C_2029 | `26n35a6616-6621` | LE-16 through LE-21 |
| D_2026 | `24n35a6620-6625` | LE-20 through LE-25 |
| D_2028 | `25n35a6620-6625` | LE-20 through LE-25 |
| D_2029 | `26n35a6622-6628` | LE-22 through LE-28 |
| E_2026 | `24n35a6626-6632` | LE-26 through LE-32 |
| E_2028 | `25n35a6626-6632` | LE-26 through LE-32 |
| E_2029 | `26n35a6629-6632` | LE-29 through LE-32 |

**⚠️ LE codes overlap across years!** LE-20 exists in both D_2026 (`24n35a6620`) and D_2028 (`25n35a6620`). Always use full student IDs for attendance records.

---

## Appendix: Quick-Start Script Template

Copy this Python script, update the date/sections, and run it inside the Docker container:

```python
import os, sys, hashlib, random
sys.path.insert(0, '/app')
import asyncio
from datetime import datetime, timezone, timedelta
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import text

# === CONFIGURATION ===
IST_DATE = "2026-09-18"         # IST date for the sessions
DAY_OF_WEEK = 4                  # 1=Mon, 2=Tue, 3=Wed, 4=Thu, 5=Fri, 6=Sat
DATE_UTC = datetime(2026, 9, 17, 18, 30, tzinfo=timezone.utc)  # IST midnight in UTC
BOARD_ID = "SMARTBOARD_SIM"

def sid(slot_id):
    return hashlib.sha256(f"{slot_id}_{IST_DATE}".encode()).hexdigest()[:20]

# === SECTIONS TO SIMULATE (fill in from timetable query) ===
# Each entry: (slot_id, course_code, faculty_id, room_id, start_offset_min, end_offset_min)
SECTIONS = {
    # 'CSE-AIML-B_2026': [
    #     (1125, 'R22A6694', 's_shekar@mrcet.intelliattend.com', 'room_4009B', 0, 160),
    # ],
}

async def main():
    engine = create_async_engine(os.environ['DATABASE_URL'])
    async with engine.connect() as conn:
        for section_id, slots in SECTIONS.items():
            # Get students
            r = await conn.execute(text(
                f"SELECT student_id FROM enrollments WHERE status='active' AND section_id='{section_id}' ORDER BY student_id"
            ))
            students = [row[0] for row in r.fetchall()]
            if not students:
                print(f"SKIP {section_id}: 0 students")
                continue

            rng = random.Random(int(hashlib.md5(section_id.encode()).hexdigest()[:8], 16) % 10000)
            att_rate = rng.uniform(0.55, 0.75)
            present_set = set(rng.sample(range(len(students)), int(len(students) * att_rate)))

            for slot_id, course, fac, room, start_off, end_off in slots:
                sess_sid = sid(slot_id)
                started = DATE_UTC + timedelta(minutes=start_off)
                ended = DATE_UTC + timedelta(minutes=end_off)

                # Create session
                await conn.execute(text(f"""
                    INSERT INTO attendance_sessions
                    (id, course_code, section_id, faculty_id, room_id,
                     slot_id, session_type, status, started_at, ended_at, submitted_at,
                     board_id, attendance_finalized, created_at, updated_at, version)
                    VALUES ('{sess_sid}','{course}','{section_id}','{fac}','{room}',
                     {slot_id},'regular','CLOSED','{started.isoformat()}','{ended.isoformat()}','{ended.isoformat()}',
                     '{BOARD_ID}',false,'{started.isoformat()}','{started.isoformat()}',3)
                """))

                # Create attendance records
                scan_base = started + timedelta(minutes=5)
                for i, stud in enumerate(students):
                    st = 'present' if i in present_set else 'absent'
                    ts = scan_base + timedelta(seconds=rng.randint(0, 120))
                    await conn.execute(text(f"""
                        INSERT INTO attendance_records
                        (session_id,student_id,status,confidence_score,device_id,scanned_at,created_at)
                        VALUES ('{sess_sid}','{stud}','{st}',1.0,'{BOARD_ID}','{ts.isoformat()}','{ts.isoformat()}')
                        ON CONFLICT (session_id,student_id) DO UPDATE SET status='{st}'
                    """))

                n_pres = len(present_set)
                print(f"  {section_id} slot {slot_id}: {len(students)} students, {n_pres} present")

        await conn.commit()
    await engine.dispose()

asyncio.run(main())
```

---

*Last updated: Sep 17, 2026*
