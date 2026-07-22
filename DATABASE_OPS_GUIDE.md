# IntelliAttend Production Database Operations Guide

**Server**: 68.183.83.100 (DigitalOcean)  
**Database**: intelliattend_school  
**Access**: SSH → psql on server

---

## How to Connect

### Step 1: SSH into Server
```bash
ssh root@68.183.83.100
```

### Step 2: Connect to PostgreSQL
```bash
sudo -u postgres psql -d intelliattend_school
```

### Step 3: Run Queries
Copy and paste the SQL queries below.

---

## Database Overview

| Property | Value |
|----------|-------|
| Total Size | 35 MB |
| Total Tables | 55 |
| Tables with Data | 44 |
| Empty Tables | 11 |

---

## Current Data Summary

### Core Tables (IMPORTANT - DO NOT DELETE)

| Table | Rows | Description |
|-------|------|-------------|
| users | 1,632 | All user accounts |
| student_profiles | 1,487 | Student details + section assignments |
| sections | 5 | CSE-AIML A-E classes |
| timetable_slots | 180 | Class schedule |
| board_profiles | 4 | SmartBoard registrations |
| rooms | 22 | Classroom definitions |
| courses | 105 | Course catalog |
| enrollments | 2,835 | Student-course enrollments |
| departments | 9 | Department definitions |
| programs | 9 | Academic programs |

### Notification Data (LARGE - Can be cleaned)

| Table | Rows | Size | Last Updated |
|-------|------|------|--------------|
| stored_notifications | 29,758 | 10 MB | 2026-07-17 |
| notification_deliveries | 28,874 | 7.4 MB | 2026-07-11 |
| notification_audience_members | 1,468 | 344 KB | - |
| notifications | 84 | - | - |
| notification_metrics | 84 | - | - |

### System Data

| Table | Rows | Description |
|-------|------|-------------|
| board_heartbeats | 5,327 | SmartBoard heartbeat logs |
| audit_logs | 4,769 | System audit trail |
| faculty_period_alerts | 456 | Faculty alerts |
| attendance_summary | 345 | Attendance summaries |
| enrollment_import_queue | 345 | Import queue |

### Empty Tables (Can be dropped)

```sql
-- These tables have 0 rows and can be safely dropped
attendance_audit
attendance_decisions
attendance_records
attendance_sessions
board_drift_logs
faculty_allocations
keystore_keys
notification_preferences
security_events
session_attendees
used_nonces
```

---

## Useful Queries

### Check Table Sizes
```sql
SELECT schemaname, relname as table_name, n_live_tup as rows,
       pg_size_pretty(pg_total_relation_size(schemaname || '.' || relname)) as size
FROM pg_stat_user_tables
ORDER BY pg_total_relation_size(schemaname || '.' || relname) DESC;
```

### Check Recent Activity
```sql
-- Recent notifications
SELECT COUNT(*), MAX(created_at) as latest FROM stored_notifications;

-- Recent heartbeats
SELECT COUNT(*), MAX(last_heartbeat_at) as latest FROM board_heartbeats;

-- Recent users
SELECT COUNT(*), MAX(created_at) as latest FROM users;
```

### Check Section Assignments
```sql
SELECT section_id, COUNT(*) as students
FROM student_profiles
WHERE section_id IS NOT NULL AND section_id != ''
GROUP BY section_id
ORDER BY section_id;
```

### Check Board Assignments
```sql
SELECT bp.device_name, bp.room_id, r.room_number, r.building
FROM board_profiles bp
LEFT JOIN rooms r ON bp.room_id = r.id;
```

### Check Timetable
```sql
SELECT ts.section_id, ts.course_code, ts.room_id,
       ts.day_of_week, ts.start_time, ts.end_time
FROM timetable_slots ts
ORDER BY ts.day_of_week, ts.start_time;
```

---

## Backup & Restore

### Create Backup
```bash
# On server
pg_dump -U intelliattend -d intelliattend_school | gzip > /tmp/backup_$(date +%Y%m%d).sql.gz
```

### Restore Backup
```bash
# On server
gunzip -c /tmp/backup_YYYYMMDD.sql.gz | psql -U intelliattend -d intelliattend_school
```

### Download Backup to Local
```bash
# From local machine
scp root@68.183.83.100:/tmp/backup_YYYYMMDD.sql.gz ./
```

---

## Safety Rules

1. **ALWAYS create a backup before making changes**
2. **NEVER drop tables with data without confirmation**
3. **Test queries on a copy first if unsure**
4. **Keep the backups directory clean (7-day retention)**
5. **Document any schema changes**

---

## Contact

For questions about the database, contact the development team.
