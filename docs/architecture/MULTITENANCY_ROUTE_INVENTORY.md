# Multitenancy route inventory

> **Generated file — do not edit by hand.**
> Regenerate with `python scripts/inventory_routes.py --out ../docs/architecture/MULTITENANCY_ROUTE_INVENTORY.md` (from `backend/`).
> Generated: 2026-11-08

This is the working checklist for the tenant-boundary audit described in
[`MULTITENANCY.md`](./MULTITENANCY.md). Every route must end up classified as
one of: **tenant-scoped**, **platform-level**, **public**, or **device-authenticated**
with the decision recorded in `backend/app/core/tenancy/route_manifest.py`.

## Summary

- Total operations: **288**
- Modules: **11** (+ unclassified: 0)

| Guard | Count | Meaning |
|---|---|---|
| `authorize` | 243 | Uses `app.core.authorization.authorize()` — tenant context available |
| `custom` | 12 | Has a dependency, but not `authorize()` — needs manual review |
| `none` | 33 | No dependency at all — public or unaudited, needs manual review |

## Operations by module

| Module | Ops | Scope |
|---|---|---|
| `admin_console` | 117 | Admin/principal/HOD reporting and management surface |
| `attendance_core` | 49 | Sessions, timetable, marking, sections, faculty, students |
| `smartboard` | 38 | Board profiles, config, hydration, updates, WS, telemetry |
| `notifications` | 18 | Notification fan-out, preferences, WhatsApp mappings |
| `system` | 17 | Health, docs, operational endpoints |
| `student` | 15 | Student self-service and registration |
| `resources` | 11 | Faculty/student resource library |
| `auth` | 10 | Token, registration, identity |
| `syllabus` | 7 | Curriculum, units, topic completion |
| `transport` | 5 | Bus devices, trips, boardings, positions |
| `public` | 1 | Unauthenticated public assets |

## Routes needing an explicit tenancy decision

Routes below are not guarded by `authorize()`. Each one must be declared `public`, `device`, `ticket`, or `platform` in the route manifest before Phase 2 is considered complete.

| Method | Path | Module | Guard | Tags |
|---|---|---|---|---|
| `GET` | `/api/v1/session/time` | `attendance_core` | `none` | — |
| `POST` | `/api/v1/auth/check-account` | `auth` | `none` | — |
| `POST` | `/api/v1/auth/logout` | `auth` | `custom` | — |
| `POST` | `/api/v1/auth/register/complete` | `auth` | `custom` | — |
| `POST` | `/api/v1/auth/register/send-otp` | `auth` | `custom` | — |
| `POST` | `/api/v1/auth/register/verify-otp` | `auth` | `custom` | — |
| `GET` | `/api/v1/auth/sessions` | `auth` | `custom` | — |
| `DELETE` | `/api/v1/auth/sessions/{session_jti}` | `auth` | `custom` | — |
| `POST` | `/api/v1/auth/status` | `auth` | `none` | — |
| `POST` | `/api/v1/auth/verify-session` | `auth` | `none` | — |
| `GET` | `/api/v1/public/promo/{institution_id}/{filename}` | `public` | `none` | Public: Promo Poster |
| `GET` | `/api/v1/board/check-update` | `smartboard` | `none` | — |
| `POST` | `/api/v1/board/ci-upload` | `smartboard` | `none` | — |
| `GET` | `/api/v1/board/download-update/{filename}` | `smartboard` | `none` | — |
| `GET` | `/api/v1/board/download/latest` | `smartboard` | `none` | — |
| `GET` | `/api/v1/board/release/latest` | `smartboard` | `none` | — |
| `GET` | `/api/v1/board/versions` | `smartboard` | `none` | — |
| `POST` | `/api/v1/device/register/complete` | `smartboard` | `custom` | — |
| `POST` | `/api/v1/device/register/login` | `smartboard` | `custom` | — |
| `WS` | `/api/v1/websocket/board/{board_id}` | `smartboard` | `none` | — |
| `WS` | `/api/v1/websocket/section/{section_id}` | `smartboard` | `none` | — |
| `WS` | `/api/v1/websocket/session/{session_id}` | `smartboard` | `none` | — |
| `GET` | `/api/v1/student/enrollment/challenge` | `student` | `none` | Student Self-Service |
| `GET` | `/` | `system` | `none` | Root |
| `GET` | `/api/v1/health` | `system` | `none` | Monitoring |
| `GET` | `/api/v1/health/db` | `system` | `none` | Health |
| `GET` | `/api/v1/health/diag` | `system` | `none` | Health |
| `GET` | `/api/v1/time` | `system` | `none` | System |
| `POST` | `/api/v2/system/version-check` | `system` | `none` | System |
| `GET` | `/docs` | `system` | `none` | — |
| `GET` | `/docs/oauth2-redirect` | `system` | `none` | — |
| `GET` | `/health` | `system` | `none` | — |
| `GET` | `/health/auth` | `system` | `none` | — |
| `GET` | `/health/deploy` | `system` | `none` | — |
| `GET` | `/health/live` | `system` | `none` | — |
| `GET` | `/health/ready` | `system` | `none` | — |
| `GET` | `/openapi.json` | `system` | `none` | — |
| `GET` | `/redoc` | `system` | `none` | — |
| `WS` | `/ws` | `system` | `none` | — |
| `GET` | `/ws/status` | `system` | `none` | — |
| `POST` | `/api/v1/transport/device/login` | `transport` | `none` | — |
| `POST` | `/api/v1/transport/device/position` | `transport` | `custom` | — |
| `POST` | `/api/v1/transport/device/tap` | `transport` | `custom` | — |
| `GET` | `/api/v1/transport/device/tap-events` | `transport` | `custom` | — |
| `GET` | `/api/v1/transport/device/track` | `transport` | `custom` | — |

## `admin_console`

| Method | Path | Guard | Tags |
|---|---|---|---|
| `POST` | `/api/v1/admin/board/{board_id}/deregister` | `authorize` | — |
| `GET` | `/api/v1/admin/boards/versions` | `authorize` | — |
| `POST` | `/api/v1/admin/config/flags` | `authorize` | — |
| `POST` | `/api/v1/admin/config/force-update` | `authorize` | — |
| `DELETE` | `/api/v1/admin/config/promo-poster` | `authorize` | — |
| `GET` | `/api/v1/admin/config/promo-poster` | `authorize` | — |
| `POST` | `/api/v1/admin/config/promo-poster` | `authorize` | — |
| `GET` | `/api/v1/admin/slot-definitions` | `authorize` | — |
| `POST` | `/api/v1/admin/slot-definitions` | `authorize` | — |
| `PUT` | `/api/v1/admin/slot-definitions` | `authorize` | — |
| `DELETE` | `/api/v1/admin/slot-definitions/{period_number}` | `authorize` | — |
| `GET` | `/api/v1/hod/allocations` | `authorize` | HOD |
| `GET` | `/api/v1/hod/dashboard/attendance-trends` | `authorize` | HOD |
| `GET` | `/api/v1/hod/dashboard/stats` | `authorize` | HOD |
| `GET` | `/api/v1/hod/faculty` | `authorize` | HOD |
| `GET` | `/api/v1/hod/profile` | `authorize` | HOD |
| `GET` | `/api/v1/hod/sessions` | `authorize` | HOD |
| `GET` | `/api/v1/hod/sessions/active` | `authorize` | HOD |
| `GET` | `/api/v1/hod/students` | `authorize` | HOD |
| `GET` | `/api/v1/hod/timetable` | `authorize` | HOD |
| `GET` | `/api/v1/principal/dashboard/attendance-trends` | `authorize` | Principal |
| `GET` | `/api/v1/principal/dashboard/stats` | `authorize` | Principal |
| `GET` | `/api/v1/principal/departments` | `authorize` | Principal |
| `GET` | `/api/v1/principal/faculty` | `authorize` | Principal |
| `GET` | `/api/v1/principal/profile` | `authorize` | Principal |
| `GET` | `/api/v1/principal/security/events` | `authorize` | Principal |
| `GET` | `/api/v1/principal/sessions` | `authorize` | Principal |
| `GET` | `/api/v1/principal/sessions/active` | `authorize` | Principal |
| `GET` | `/api/v1/principal/students` | `authorize` | Principal |
| `GET` | `/api/v2/admin/allocations` | `authorize` | Admin: Allocations |
| `POST` | `/api/v2/admin/allocations` | `authorize` | Admin: Allocations |
| `POST` | `/api/v2/admin/allocations/bulk` | `authorize` | Admin: Allocations |
| `DELETE` | `/api/v2/admin/allocations/{allocation_id}` | `authorize` | Admin: Allocations |
| `GET` | `/api/v2/admin/allocations/{allocation_id}` | `authorize` | Admin: Allocations |
| `PUT` | `/api/v2/admin/allocations/{allocation_id}` | `authorize` | Admin: Allocations |
| `GET` | `/api/v2/admin/dashboard/attendance-trends` | `authorize` | Admin: Dashboard |
| `GET` | `/api/v2/admin/dashboard/stats` | `authorize` | Admin: Dashboard |
| `GET` | `/api/v2/admin/departments` | `authorize` | Admin: Departments |
| `POST` | `/api/v2/admin/departments` | `authorize` | Admin: Departments |
| `DELETE` | `/api/v2/admin/departments/{dept_id}` | `authorize` | Admin: Departments |
| `PUT` | `/api/v2/admin/departments/{dept_id}` | `authorize` | Admin: Departments |
| `GET` | `/api/v2/admin/enrollments` | `authorize` | Admin: Enrollments |
| `POST` | `/api/v2/admin/enrollments` | `authorize` | Admin: Enrollments |
| `DELETE` | `/api/v2/admin/enrollments/{enrollment_id}` | `authorize` | Admin: Enrollments |
| `PUT` | `/api/v2/admin/enrollments/{enrollment_id}` | `authorize` | Admin: Enrollments |
| `GET` | `/api/v2/admin/faculties` | `authorize` | Admin: Faculties |
| `POST` | `/api/v2/admin/faculties` | `authorize` | Admin: Faculties |
| `DELETE` | `/api/v2/admin/faculties/{faculty_id}` | `authorize` | Admin: Faculties |
| `GET` | `/api/v2/admin/faculties/{faculty_id}` | `authorize` | Admin: Faculties |
| `PUT` | `/api/v2/admin/faculties/{faculty_id}` | `authorize` | Admin: Faculties |
| `GET` | `/api/v2/admin/holidays` | `authorize` | Admin: Holidays |
| `POST` | `/api/v2/admin/holidays` | `authorize` | Admin: Holidays |
| `POST` | `/api/v2/admin/holidays/bulk` | `authorize` | Admin: Holidays |
| `DELETE` | `/api/v2/admin/holidays/{holiday_id}` | `authorize` | Admin: Holidays |
| `GET` | `/api/v2/admin/leaves` | `authorize` | Admin: Leaves |
| `PATCH` | `/api/v2/admin/leaves/{request_id}/review` | `authorize` | Admin: Leaves |
| `GET` | `/api/v2/admin/media-push/active` | `authorize` | Admin: Media Push |
| `POST` | `/api/v2/admin/media-push/push` | `authorize` | Admin: Media Push |
| `POST` | `/api/v2/admin/media-push/schedule` | `authorize` | Admin: Media Push |
| `GET` | `/api/v2/admin/media-push/schedules` | `authorize` | Admin: Media Push |
| `DELETE` | `/api/v2/admin/media-push/schedules/{session_id}` | `authorize` | Admin: Media Push |
| `PATCH` | `/api/v2/admin/media-push/schedules/{session_id}` | `authorize` | Admin: Media Push |
| `POST` | `/api/v2/admin/media-push/upload` | `authorize` | Admin: Media Push |
| `DELETE` | `/api/v2/admin/media-push/{session_id}` | `authorize` | Admin: Media Push |
| `POST` | `/api/v2/admin/media-push/{session_id}/clear` | `authorize` | Admin: Media Push |
| `POST` | `/api/v2/admin/notifications/user/{user_id}` | `authorize` | Admin: User Notifications |
| `GET` | `/api/v2/admin/reports/attendance-export` | `authorize` | Admin: Reports |
| `GET` | `/api/v2/admin/reports/daily-summary` | `authorize` | Admin: Reports |
| `GET` | `/api/v2/admin/reports/sections` | `authorize` | Admin: Reports |
| `GET` | `/api/v2/admin/reports/student-details` | `authorize` | Admin: Reports |
| `GET` | `/api/v2/admin/rooms` | `authorize` | Admin: Rooms |
| `POST` | `/api/v2/admin/rooms` | `authorize` | Admin: Rooms |
| `DELETE` | `/api/v2/admin/rooms/{room_id}` | `authorize` | Admin: Rooms |
| `GET` | `/api/v2/admin/rooms/{room_id}` | `authorize` | Admin: Rooms |
| `PUT` | `/api/v2/admin/rooms/{room_id}` | `authorize` | Admin: Rooms |
| `PUT` | `/api/v2/admin/rooms/{room_id}/gps` | `authorize` | Admin: Rooms |
| `GET` | `/api/v2/admin/sections` | `authorize` | Admin: Sections |
| `POST` | `/api/v2/admin/sections` | `authorize` | Admin: Sections |
| `DELETE` | `/api/v2/admin/sections/{section_id}` | `authorize` | Admin: Sections |
| `GET` | `/api/v2/admin/sections/{section_id}` | `authorize` | Admin: Sections |
| `PUT` | `/api/v2/admin/sections/{section_id}` | `authorize` | Admin: Sections |
| `GET` | `/api/v2/admin/sessions` | `authorize` | Admin: Sessions |
| `GET` | `/api/v2/admin/sessions/active` | `authorize` | Admin: Sessions |
| `GET` | `/api/v2/admin/sessions/{session_id}` | `authorize` | Admin: Sessions |
| `PUT` | `/api/v2/admin/sessions/{session_id}/attendance` | `authorize` | Admin: Sessions |
| `GET` | `/api/v2/admin/settings` | `authorize` | Admin: Settings |
| `PUT` | `/api/v2/admin/settings` | `authorize` | Admin: Settings |
| `GET` | `/api/v2/admin/smartboards` | `authorize` | Admin: SmartBoards |
| `POST` | `/api/v2/admin/smartboards/notify` | `authorize` | Admin: SmartBoards |
| `POST` | `/api/v2/admin/smartboards/provision` | `authorize` | Admin: SmartBoards |
| `POST` | `/api/v2/admin/smartboards/push-update-all` | `authorize` | Admin: SmartBoards |
| `DELETE` | `/api/v2/admin/smartboards/{board_id}` | `authorize` | Admin: SmartBoards |
| `GET` | `/api/v2/admin/smartboards/{board_id}` | `authorize` | Admin: SmartBoards |
| `POST` | `/api/v2/admin/smartboards/{board_id}/command` | `authorize` | Admin: SmartBoards |
| `POST` | `/api/v2/admin/smartboards/{board_id}/deregister` | `authorize` | Admin: SmartBoards |
| `POST` | `/api/v2/admin/smartboards/{board_id}/reset` | `authorize` | Admin: SmartBoards |
| `POST` | `/api/v2/admin/smartboards/{board_id}/reset-password` | `authorize` | Admin: SmartBoards |
| `PUT` | `/api/v2/admin/smartboards/{board_id}/room` | `authorize` | Admin: SmartBoards |
| `PATCH` | `/api/v2/admin/smartboards/{board_id}/status` | `authorize` | Admin: SmartBoards |
| `POST` | `/api/v2/admin/smartboards/{board_id}/trigger-update` | `authorize` | Admin: SmartBoards |
| `GET` | `/api/v2/admin/smartboards/{board_id}/update-history` | `authorize` | Admin: SmartBoards |
| `GET` | `/api/v2/admin/students` | `authorize` | Admin: Students |
| `POST` | `/api/v2/admin/students` | `authorize` | Admin: Students |
| `DELETE` | `/api/v2/admin/students/{student_id}` | `authorize` | Admin: Students |
| `GET` | `/api/v2/admin/students/{student_id}` | `authorize` | Admin: Students |
| `PUT` | `/api/v2/admin/students/{student_id}` | `authorize` | Admin: Students |
| `POST` | `/api/v2/admin/students/{student_id}/reset-device` | `authorize` | Admin: Students |
| `POST` | `/api/v2/admin/students/{user_id}/toggle-status` | `authorize` | Admin: Students |
| `GET` | `/api/v2/admin/subjects` | `authorize` | Admin: Subjects |
| `DELETE` | `/api/v2/admin/subjects/{code}` | `authorize` | Admin: Subjects |
| `GET` | `/api/v2/admin/subjects/{code}` | `authorize` | Admin: Subjects |
| `PUT` | `/api/v2/admin/subjects/{code}` | `authorize` | Admin: Subjects |
| `GET` | `/api/v2/admin/timetable-slots` | `authorize` | Admin: Timetable |
| `POST` | `/api/v2/admin/timetable-slots` | `authorize` | Admin: Timetable |
| `DELETE` | `/api/v2/admin/timetable-slots/{slot_id}` | `authorize` | Admin: Timetable |
| `PUT` | `/api/v2/admin/timetable-slots/{slot_id}` | `authorize` | Admin: Timetable |
| `POST` | `/api/v2/admin/timetable-slots/{slot_id}/override` | `authorize` | Admin: Timetable |

## `attendance_core`

| Method | Path | Guard | Tags |
|---|---|---|---|
| `GET` | `/api/v1/faculty/attendance-summary/{session_id}` | `authorize` | — |
| `POST` | `/api/v1/faculty/attendance/correction` | `authorize` | — |
| `POST` | `/api/v1/faculty/attendance/mark` | `authorize` | — |
| `POST` | `/api/v1/faculty/attendance/notify-students` | `authorize` | — |
| `GET` | `/api/v1/faculty/cohorts` | `authorize` | — |
| `GET` | `/api/v1/faculty/college-resources` | `authorize` | — |
| `POST` | `/api/v1/faculty/leaves` | `authorize` | Faculty: Leaves |
| `GET` | `/api/v1/faculty/leaves/mine` | `authorize` | Faculty: Leaves |
| `POST` | `/api/v1/faculty/leaves/{request_id}/cancel` | `authorize` | Faculty: Leaves |
| `GET` | `/api/v1/faculty/live_status/{session_id}` | `authorize` | — |
| `GET` | `/api/v1/faculty/my-allocations` | `authorize` | — |
| `GET` | `/api/v1/faculty/pin` | `authorize` | — |
| `POST` | `/api/v1/faculty/pin/regenerate` | `authorize` | — |
| `POST` | `/api/v1/faculty/refresh_otp` | `authorize` | — |
| `POST` | `/api/v1/faculty/register-device` | `authorize` | — |
| `GET` | `/api/v1/faculty/reports/course/{course_code}` | `authorize` | Faculty: Reports |
| `GET` | `/api/v1/faculty/reports/daily-summary` | `authorize` | Faculty: Reports |
| `GET` | `/api/v1/faculty/reports/overview` | `authorize` | Faculty: Reports |
| `GET` | `/api/v1/faculty/reports/sections` | `authorize` | Faculty: Reports |
| `GET` | `/api/v1/faculty/reports/sessions` | `authorize` | Faculty: Reports |
| `GET` | `/api/v1/faculty/reports/streak` | `authorize` | Faculty: Reports |
| `GET` | `/api/v1/faculty/reports/student-details` | `authorize` | Faculty: Reports |
| `GET` | `/api/v1/faculty/reports/students/at-risk` | `authorize` | Faculty: Reports |
| `GET` | `/api/v1/faculty/reports/students/top` | `authorize` | Faculty: Reports |
| `GET` | `/api/v1/faculty/resources` | `authorize` | — |
| `POST` | `/api/v1/faculty/resources/upload` | `authorize` | — |
| `DELETE` | `/api/v1/faculty/resources/{resource_id}` | `authorize` | — |
| `GET` | `/api/v1/faculty/resources/{resource_id}/presigned-url` | `authorize` | — |
| `POST` | `/api/v1/faculty/resources/{resource_id}/push-to-section` | `authorize` | — |
| `POST` | `/api/v1/faculty/resources/{resource_id}/push-to-session` | `authorize` | — |
| `POST` | `/api/v1/faculty/resources/{resource_id}/push-to-smartboard` | `authorize` | — |
| `GET` | `/api/v1/faculty/schedule` | `authorize` | — |
| `GET` | `/api/v1/faculty/sessions/history` | `authorize` | — |
| `POST` | `/api/v1/faculty/start_session` | `authorize` | — |
| `GET` | `/api/v1/faculty/sync` | `authorize` | — |
| `GET` | `/api/v1/faculty/timetable` | `authorize` | — |
| `GET` | `/api/v1/schedule/faculty/{faculty_id}/schedule` | `authorize` | — |
| `GET` | `/api/v1/schedule/faculty/{faculty_id}/schedule/current` | `authorize` | — |
| `GET` | `/api/v1/session/active` | `authorize` | — |
| `GET` | `/api/v1/session/active/{room_id}` | `authorize` | — |
| `GET` | `/api/v1/session/current-state` | `authorize` | — |
| `POST` | `/api/v1/session/sync/vault` | `authorize` | — |
| `POST` | `/api/v1/session/terminate` | `authorize` | — |
| `GET` | `/api/v1/session/time` | `none` | — |
| `GET` | `/api/v1/session/{session_id}` | `authorize` | — |
| `POST` | `/api/v1/session/{session_id}/end` | `authorize` | — |
| `POST` | `/api/v1/session/{session_id}/rescue-seed` | `authorize` | — |
| `PATCH` | `/api/v1/session/{session_id}/status` | `authorize` | — |
| `POST` | `/api/v1/start-session` | `authorize` | — |

## `auth`

| Method | Path | Guard | Tags |
|---|---|---|---|
| `POST` | `/api/v1/auth/check-account` | `none` | — |
| `POST` | `/api/v1/auth/logout` | `custom` | — |
| `GET` | `/api/v1/auth/permissions` | `authorize` | — |
| `POST` | `/api/v1/auth/register/complete` | `custom` | — |
| `POST` | `/api/v1/auth/register/send-otp` | `custom` | — |
| `POST` | `/api/v1/auth/register/verify-otp` | `custom` | — |
| `GET` | `/api/v1/auth/sessions` | `custom` | — |
| `DELETE` | `/api/v1/auth/sessions/{session_jti}` | `custom` | — |
| `POST` | `/api/v1/auth/status` | `none` | — |
| `POST` | `/api/v1/auth/verify-session` | `none` | — |

## `notifications`

| Method | Path | Guard | Tags |
|---|---|---|---|
| `GET` | `/api/v1/notifications` | `authorize` | — |
| `POST` | `/api/v1/notifications` | `authorize` | — |
| `GET` | `/api/v1/notifications/preferences` | `authorize` | — |
| `PATCH` | `/api/v1/notifications/preferences` | `authorize` | — |
| `GET` | `/api/v1/notifications/{notification_id}` | `authorize` | — |
| `GET` | `/api/v1/notifications/{notification_id}/metrics` | `authorize` | — |
| `PATCH` | `/api/v1/notifications/{notification_id}/status` | `authorize` | — |
| `GET` | `/api/v1/user/notifications` | `authorize` | — |
| `PATCH` | `/api/v1/user/notifications/{notification_id}/acknowledge` | `authorize` | — |
| `PATCH` | `/api/v1/user/notifications/{notification_id}/dismiss` | `authorize` | — |
| `PATCH` | `/api/v1/user/notifications/{notification_id}/read` | `authorize` | — |
| `GET` | `/api/v1/whatsapp/groups` | `authorize` | — |
| `POST` | `/api/v1/whatsapp/groups` | `authorize` | — |
| `DELETE` | `/api/v1/whatsapp/groups/{mapping_id}` | `authorize` | — |
| `PUT` | `/api/v1/whatsapp/groups/{mapping_id}` | `authorize` | — |
| `POST` | `/api/v1/whatsapp/send-faculty-pin/{faculty_id}` | `authorize` | — |
| `POST` | `/api/v1/whatsapp/send-report` | `authorize` | — |
| `GET` | `/api/v1/whatsapp/status` | `authorize` | — |

## `public`

| Method | Path | Guard | Tags |
|---|---|---|---|
| `GET` | `/api/v1/public/promo/{institution_id}/{filename}` | `none` | Public: Promo Poster |

## `resources`

| Method | Path | Guard | Tags |
|---|---|---|---|
| `GET` | `/api/v1/resources/admin/all` | `authorize` | Faculty: Resources |
| `GET` | `/api/v1/resources/college-resources` | `authorize` | Faculty: Resources |
| `GET` | `/api/v1/resources/my-resources` | `authorize` | Faculty: Resources |
| `POST` | `/api/v1/resources/upload` | `authorize` | Faculty: Resources |
| `DELETE` | `/api/v1/resources/{resource_id}` | `authorize` | Faculty: Resources |
| `DELETE` | `/api/v1/resources/{resource_id}/hard-delete` | `authorize` | Faculty: Resources |
| `GET` | `/api/v1/resources/{resource_id}/presigned-url` | `authorize` | Faculty: Resources |
| `POST` | `/api/v1/resources/{resource_id}/push-to-section` | `authorize` | Faculty: Resources |
| `POST` | `/api/v1/resources/{resource_id}/push-to-session` | `authorize` | Faculty: Resources |
| `POST` | `/api/v1/resources/{resource_id}/push-to-smartboard` | `authorize` | Faculty: Resources |
| `POST` | `/api/v1/resources/{resource_id}/restore` | `authorize` | Faculty: Resources |

## `smartboard`

| Method | Path | Guard | Tags |
|---|---|---|---|
| `GET` | `/api/v1/board/active-session` | `authorize` | — |
| `GET` | `/api/v1/board/check-update` | `none` | — |
| `POST` | `/api/v1/board/ci-upload` | `none` | — |
| `GET` | `/api/v1/board/config` | `authorize` | — |
| `GET` | `/api/v1/board/download-update/{filename}` | `none` | — |
| `GET` | `/api/v1/board/download/latest` | `none` | — |
| `POST` | `/api/v1/board/heartbeat` | `authorize` | — |
| `GET` | `/api/v1/board/hydrate` | `authorize` | — |
| `GET` | `/api/v1/board/hydration-package` | `authorize` | — |
| `GET` | `/api/v1/board/hydration-version` | `authorize` | — |
| `GET` | `/api/v1/board/notifications` | `authorize` | — |
| `POST` | `/api/v1/board/notifications` | `authorize` | — |
| `POST` | `/api/v1/board/notifications/batch` | `authorize` | — |
| `GET` | `/api/v1/board/preflight` | `authorize` | — |
| `GET` | `/api/v1/board/ready` | `authorize` | — |
| `GET` | `/api/v1/board/release/latest` | `none` | — |
| `POST` | `/api/v1/board/session/attendance/offline-sync` | `authorize` | — |
| `POST` | `/api/v1/board/session/attendance/submit` | `authorize` | — |
| `POST` | `/api/v1/board/session/attendance/tap` | `authorize` | — |
| `POST` | `/api/v1/board/session/initiate` | `authorize` | — |
| `GET` | `/api/v1/board/session/resources` | `authorize` | — |
| `POST` | `/api/v1/board/session/terminate` | `authorize` | — |
| `GET` | `/api/v1/board/session/{session_id}/present-students` | `authorize` | — |
| `POST` | `/api/v1/board/sync/vault` | `authorize` | — |
| `POST` | `/api/v1/board/telemetry` | `authorize` | — |
| `POST` | `/api/v1/board/time` | `authorize` | — |
| `POST` | `/api/v1/board/update-status` | `authorize` | — |
| `POST` | `/api/v1/board/upload-update` | `authorize` | — |
| `GET` | `/api/v1/board/versions` | `none` | — |
| `POST` | `/api/v1/board/websocket/ticket` | `authorize` | — |
| `POST` | `/api/v1/device/heartbeat` | `authorize` | — |
| `POST` | `/api/v1/device/register-token` | `authorize` | — |
| `POST` | `/api/v1/device/register/complete` | `custom` | — |
| `POST` | `/api/v1/device/register/login` | `custom` | — |
| `WS` | `/api/v1/websocket/board/{board_id}` | `none` | — |
| `WS` | `/api/v1/websocket/section/{section_id}` | `none` | — |
| `WS` | `/api/v1/websocket/session/{session_id}` | `none` | — |
| `POST` | `/api/v1/websocket/ticket` | `authorize` | — |

## `student`

| Method | Path | Guard | Tags |
|---|---|---|---|
| `GET` | `/api/v1/student/attendance` | `authorize` | Student Self-Service |
| `GET` | `/api/v1/student/attendance/detail` | `authorize` | Student Self-Service |
| `GET` | `/api/v1/student/device/compromised` | `authorize` | Student Self-Service |
| `POST` | `/api/v1/student/device/compromised` | `authorize` | Student Self-Service |
| `POST` | `/api/v1/student/enrollment` | `authorize` | Student Self-Service |
| `GET` | `/api/v1/student/enrollment/challenge` | `none` | Student Self-Service |
| `GET` | `/api/v1/student/hydrate` | `authorize` | Student Self-Service |
| `POST` | `/api/v1/student/leaves` | `authorize` | Student: Leaves |
| `GET` | `/api/v1/student/leaves/mine` | `authorize` | Student: Leaves |
| `POST` | `/api/v1/student/leaves/{request_id}/cancel` | `authorize` | Student: Leaves |
| `GET` | `/api/v1/student/nonce` | `authorize` | Student Self-Service |
| `GET` | `/api/v1/student/profile` | `authorize` | Student Self-Service |
| `GET` | `/api/v1/student/resources` | `authorize` | Student: Resources |
| `GET` | `/api/v1/student/resources/{resource_id}/presigned-url` | `authorize` | Student: Resources |
| `GET` | `/api/v1/student/timetable` | `authorize` | Student Self-Service |

## `syllabus`

| Method | Path | Guard | Tags |
|---|---|---|---|
| `GET` | `/api/v2/syllabus/regulations` | `authorize` | Syllabus & Curriculum |
| `GET` | `/api/v2/syllabus/semester/{num}` | `authorize` | Syllabus & Curriculum |
| `GET` | `/api/v2/syllabus/student-semester-subjects` | `authorize` | Syllabus & Curriculum |
| `GET` | `/api/v2/syllabus/subjects/{code}` | `authorize` | Syllabus & Curriculum |
| `GET` | `/api/v2/syllabus/subjects/{code}/completion` | `authorize` | Syllabus & Curriculum |
| `POST` | `/api/v2/syllabus/subjects/{code}/completion` | `authorize` | Syllabus & Curriculum |
| `GET` | `/api/v2/syllabus/subjects/{code}/progress` | `authorize` | Syllabus & Curriculum |

## `system`

| Method | Path | Guard | Tags |
|---|---|---|---|
| `GET` | `/` | `none` | Root |
| `GET` | `/api/v1/health` | `none` | Monitoring |
| `GET` | `/api/v1/health/db` | `none` | Health |
| `GET` | `/api/v1/health/diag` | `none` | Health |
| `GET` | `/api/v1/time` | `none` | System |
| `POST` | `/api/v2/system/version-check` | `none` | System |
| `GET` | `/docs` | `none` | — |
| `GET` | `/docs/oauth2-redirect` | `none` | — |
| `GET` | `/health` | `none` | — |
| `GET` | `/health/auth` | `none` | — |
| `GET` | `/health/deploy` | `none` | — |
| `GET` | `/health/live` | `none` | — |
| `GET` | `/health/ready` | `none` | — |
| `GET` | `/openapi.json` | `none` | — |
| `GET` | `/redoc` | `none` | — |
| `WS` | `/ws` | `none` | — |
| `GET` | `/ws/status` | `none` | — |

## `transport`

| Method | Path | Guard | Tags |
|---|---|---|---|
| `POST` | `/api/v1/transport/device/login` | `none` | — |
| `POST` | `/api/v1/transport/device/position` | `custom` | — |
| `POST` | `/api/v1/transport/device/tap` | `custom` | — |
| `GET` | `/api/v1/transport/device/tap-events` | `custom` | — |
| `GET` | `/api/v1/transport/device/track` | `custom` | — |
