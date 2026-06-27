# IntelliAttend Workflow Contract TODO

Status: active stabilization checklist

This file is the working contract for the core classroom attendance workflow. It should be treated as the source of truth while older protocol documents are reconciled.

## Canonical IDs

- Student ID: roll number, for example `23N31A6645`.
- Faculty ID: institutional faculty ID, for example `FAC03`, or official email if the database has not migrated yet. Do not mix both in one flow.
- Section ID: one stable section key, for example `cse_45`.
- Classroom ID: one stable room key, for example `room_4114`.
- Slot ID: one timetable slot key shared by student, faculty, and SmartBoard.
- Firebase UID: authentication identifier only. Do not use it as the business ID in schedule, session, or attendance documents.

## Core Flow

1. Faculty app starts a session through `POST /api/v1/session/create`.
2. Backend validates faculty, slot, classroom, device, and schedule.
3. Backend creates `sessions/{session_id}` and `ActiveSessions/{session_id}`.
4. Backend returns a short-lived OTP to the faculty app.
5. Faculty enters OTP on the SmartBoard.
6. SmartBoard calls `POST /api/v1/board/session/initiate` with `X-Board-MAC`.
7. Backend verifies OTP and SmartBoard hardware binding.
8. Backend returns `session_id`, `session_secret`, context IDs, and board access token.
9. SmartBoard displays QR tokens using the Golden QR Contract.
10. Student app scans QR, extracts `session_id`, collects biometric/GPS/device data, and calls `POST /api/v1/attendance/submit`.
11. Backend validates QR, student-section membership, device binding, location trust, replay/duplicate checks.
12. Backend writes canonical attendance to `student_attendance`.
13. Backend writes live projection to `ActiveSessions/{session_id}/attendees/{student_id}`.
14. Student, faculty, and SmartBoard UI update only from approved live/projection data.

## Golden QR Contract

- Format: `IATT::<base64_payload>::<hmac_signature>`
- Payload text before base64: `session_id|timestamp_ms`
- Base64 variant: standard Base64 with padding.
- Signing key: per-session `session_secret`.
- Signature: full HMAC-SHA256 hex digest.
- Validity: current backend tolerance is `TOKEN_VALIDITY_SECONDS + GRACE_PERIOD_SECONDS`.

## Client-Safe PostgreSQL Projection Plan

Backend-only canonical collections:

- `sessions`
- `student_attendance`
- `pending_offline_scans`
- `security_audit_log`

Client-readable projection collections:

- `student_views/{student_id}`
- `faculty_views/{faculty_id}`
- `smartboard_views/{classroom_id}`
- `ActiveSessions/{session_id}`
- `ActiveSessions/{session_id}/attendees/{student_id}`

Only the backend should write projection documents. Clients should not independently calculate the “truth” from raw timetable/session collections.

## Stabilization TODO

- [x] Align SmartBoard and backend QR signature format.
- [x] Align student attendance endpoint to `/api/v1/attendance/submit`.
- [x] Send `session_id`, timestamp, GPS accuracy, offline flag, and biometric flag in student attendance payload.
- [x] Write both `student_id` and `studentId` in live attendee projection during transition.
- [x] Add SmartBoard-compatible `/api/v1/board/session/terminate` bridge.
- [ ] Migrate all student app reads from raw collections to `student_views`.
- [ ] Migrate all faculty app reads from raw collections to `faculty_views`.
- [ ] Migrate SmartBoard schedule reads to `smartboard_views`.
- [ ] Rewrite Firestore rules to block canonical collections and allow only scoped projection reads.
- [ ] Deprecate conflicting older protocol docs after this contract is implemented.
- [ ] Add one end-to-end test fixture for `FAC03`, `23N31A6645`, `cse_45`, one room, one slot, and one active session.
