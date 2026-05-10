# PII Handling & Data Retention Policy

This document defines how IntelliAttend classifies, handles, and retains Personally Identifiable Information (PII).

## 1. Data Classification

| Data Element | Classification | Storage |
|--------------|----------------|---------|
| Student Name | PII - Restricted | Firestore (students) |
| Roll Number  | PII - Restricted | Firestore (students/users) |
| Email Address| PII - Sensitive | Firestore (students/users) |
| Phone Number | PII - Sensitive | Firestore (students) |
| Device FID   | PII - Sensitive | Firestore (students/device_change_requests) |
| GPS Coords   | PII - Sensitive | Firestore (student_attendance) |
| Attendance   | PII - Restricted | Firestore (student_attendance) |

## 2. Retention Rules

*   **Academic Year Data:** All attendance and registration data is retained for the duration of the current academic year.
*   **Auto-Purge:** At the end of each academic cycle (e.g., June 30th), data for graduated students or completed courses is archived and eventually purged from the primary database.
*   **Audit Logs:** Application logs in Cloud Logging are configured with a **90-day TTL**. Logs older than 90 days are automatically deleted unless explicitly exported for compliance.

## 3. Handling & Security

*   **Encryption at Rest:** All data in Firestore and Redis is encrypted at rest using Google-managed encryption keys.
*   **Encryption in Transit:** All API traffic is forced over HTTPS (TLS 1.2+).
*   **Access Control:** Access to production data is restricted to authorized service accounts and administrators using IAM (Identity and Access Management). No developer has permanent read access to the production `users` or `student_attendance` collections.

## 4. Deletion Requests (Right to be Forgotten)

Users can request account deletion via the college administration. Upon approval:
1.  The user's record in `users` and `students`/`faculties` is deleted.
2.  All associated `fcm_tokens` and `device_fid` are cleared.
3.  Attendance records are anonymized (student_id replaced with "DELETED_USER") but kept for institutional statistics.
