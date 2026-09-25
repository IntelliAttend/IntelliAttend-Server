-- ═══════════════════════════════════════════════════════════════════════════
-- DIAGNOSTIC: Lab board roster leakage — bogus ABSENT records
-- ═══════════════════════════════════════════════════════════════════════════
-- READ-ONLY script.  Run against the IntelliAttend PostgreSQL database.
--
-- Background
-- ----------
-- The SmartBoard client loaded the room-wide union roster (~600 students
-- from every section scheduled in the lab) but submitted attendance for a
-- session that belongs to exactly ONE section (~70 students).
-- Every non-session student was marked ABSENT, creating fake absence
-- records in `attendance_records`.  This script identifies and quantifies
-- the damage so you can decide whether to delete / flag them.
--
-- Tables involved (key columns only):
--   attendance_sessions  — id (UUID PK), section_id, course_code, slot_id,
--                          room_id, started_at
--   attendance_records   — session_id (FK), student_id (FK), status
--   enrollments          — student_id (FK), course_code, section_id
--   sections             — id (PK), name
-- ─────────────────────────────────────────────────────────────────────────

-- ═══════════════════════════════════════════════════════════════════════════
-- 1.  Per-session affected row count
-- ═══════════════════════════════════════════════════════════════════════════
-- Shows every session where at least one ABSENT student is enrolled in a
-- DIFFERENT section from the session's own section.  The "bogus_absents"
-- column is the number of contamination records for that session.

WITH session_section AS (
    SELECT
        asess.id                                        AS session_id,
        asess.section_id                                AS session_section_id,
        s.name                                           AS session_section_name,
        asess.course_code                                AS course_code,
        asess.slot_id                                    AS slot_id,
        asess.room_id                                    AS room_id,
        asess.started_at                                 AS started_at
    FROM attendance_sessions asess
    LEFT JOIN sections s ON s.id = asess.section_id
),
-- Students enrolled in the session's actual section for this course
session_enrollees AS (
    SELECT DISTINCT e.student_id
    FROM enrollments e
    JOIN session_section ss
        ON e.section_id  = ss.session_section_id
       AND e.course_code = ss.course_code
),
-- All ABSENT records for each session, annotated with the student's
-- actual enrolled section (NULL if not enrolled in any section for the course)
absent_with_section AS (
    SELECT
        ar.session_id,
        ar.student_id,
        e.section_id   AS student_section_id,
        e.course_code   AS student_course_code
    FROM attendance_records ar
    LEFT JOIN enrollments e
        ON e.student_id   = ar.student_id
       AND e.course_code  = (SELECT course_code FROM session_section ss WHERE ss.session_id = ar.session_id)
    WHERE ar.status = 'absent'
)
SELECT
    ss.session_id,
    ss.session_section_name                              AS session_section,
    ss.course_code,
    ss.slot_id,
    (SELECT COUNT(*) FROM attendance_records ar2
     WHERE ar2.session_id = ss.session_id
       AND ar2.status = 'absent')                       AS total_absents,
    COUNT(*) FILTER (
        WHERE aws.student_section_id IS DISTINCT FROM ss.session_section_id
    )                                                    AS bogus_absents,
    ss.started_at
FROM session_section ss
JOIN absent_with_section aws ON aws.session_id = ss.session_id
GROUP BY ss.session_id, ss.session_section_name, ss.course_code,
         ss.slot_id, ss.started_at
HAVING COUNT(*) FILTER (
    WHERE aws.student_section_id IS DISTINCT FROM ss.session_section_id
) > 0
ORDER BY bogus_absents DESC, ss.started_at DESC;

-- ═══════════════════════════════════════════════════════════════════════════
-- 2.  Affected student IDs for a specific session (replace UUID)
-- ═══════════════════════════════════════════════════════════════════════════
-- List every student marked ABSENT in a session who is NOT enrolled in
-- that session's section.  Replace <SESSION_ID> with the actual UUID.

/*
SELECT
    ar.student_id,
    u.id                                                     AS user_id,
    sp.roll_number                                           AS roll_number,
    e.section_id                                             AS student_section,
    sec.name                                                 AS student_section_name,
    ar.status                                                AS recorded_status
FROM attendance_records ar
JOIN attendance_sessions asess ON asess.id = ar.session_id
LEFT JOIN enrollments e
    ON e.student_id   = ar.student_id
   AND e.course_code  = asess.course_code
LEFT JOIN sections sec ON sec.id = e.section_id
LEFT JOIN users u      ON u.id   = ar.student_id
LEFT JOIN student_profiles sp ON sp.user_id = ar.student_id
WHERE ar.session_id = '<SESSION_ID>'
  AND ar.status = 'absent'
  AND e.section_id IS DISTINCT FROM asess.section_id
ORDER BY sp.roll_number;
*/

-- ═══════════════════════════════════════════════════════════════════════════
-- 3.  Aggregate impact across all affected sessions
-- ═══════════════════════════════════════════════════════════════════════════
-- Single-row summary: total bogus absence records across the entire DB.

WITH session_section AS (
    SELECT
        asess.id          AS session_id,
        asess.section_id  AS session_section_id,
        asess.course_code AS course_code
    FROM attendance_sessions asess
),
absent_with_section AS (
    SELECT
        ar.session_id,
        ar.student_id,
        e.section_id AS student_section_id
    FROM attendance_records ar
    JOIN session_section ss ON ss.session_id = ar.session_id
    LEFT JOIN enrollments e
        ON e.student_id   = ar.student_id
       AND e.course_code  = ss.course_code
    WHERE ar.status = 'absent'
)
SELECT
    COUNT(*)                                                     AS total_bogus_absents,
    COUNT(DISTINCT session_id)                                   AS affected_sessions,
    COUNT(DISTINCT student_id)                                   AS affected_students
FROM absent_with_section aws
WHERE aws.student_section_id IS DISTINCT FROM (
    SELECT session_section_id
    FROM session_section ss
    WHERE ss.session_id = aws.session_id
);

-- ═══════════════════════════════════════════════════════════════════════════
-- 4.  Clean-up template (DO NOT run without review)
-- ═══════════════════════════════════════════════════════════════════════════
-- Uncomment and wrap in a transaction to delete bogus absent records.
-- Always backup the database BEFORE running any DELETE.

/*
BEGIN;

-- Dry run first — preview rows to be deleted:
-- SELECT count(*) FROM attendance_records ar
-- JOIN attendance_sessions asess ON asess.id = ar.session_id
-- LEFT JOIN enrollments e
--     ON e.student_id  = ar.student_id
--    AND e.course_code = asess.course_code
-- WHERE ar.status = 'absent'
--   AND e.section_id IS DISTINCT FROM asess.section_id;

DELETE FROM attendance_records ar
USING attendance_sessions asess
LEFT JOIN enrollments e
    ON e.student_id  = ar.student_id
   AND e.course_code = asess.course_code
WHERE ar.session_id = asess.id
  AND ar.status = 'absent'
  AND e.section_id IS DISTINCT FROM asess.section_id;

COMMIT;
*/
