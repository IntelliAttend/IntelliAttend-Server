# ICOP Timeline Engine

**Status:** active design · **Branch:** `feature/time-calendar-kernel` · **Updated:** 2026-11-28

The Inclusion Campus Operating Platform (ICOP) has one authoritative answer to:

> What is true for this tenant, on this date, at this time, for this role/room/section?

Only the server answers that question. Clients render a versioned projection.

## Layers

```
1  Time primitives      UTC instants · tenant-local dates/times · ISO weekdays · minutes
2  Timeline items       declarations · day tasks · exam sessions · scheduled actions
                        source · scope · range · window · version · authority
3  Resolution engine    CalendarEngine.resolve_day() → DayProfile
                        due actions · exam session resolution · schedule versions
4  Context API          tenant/bootstrap · me/context · me/schedule
                        boards/{id}/context · calendar/day · exams/me
5  Clients              AdminPanel · Web · Faculty/Student/Parent · SmartBoard
                        BusUnit · Watchman — render only, never compute truth
```

## Decisions

| # | Decision |
|---|---|
| D1 | Server is the sole authority for date, day state, schedule and exam session. |
| D2 | Day state is derived from timeline items; no mutable `is_current`/`is_holiday` flag. |
| D3 | Published items are immutable; changes create a new version with `effective_from`. |
| D4 | Exam sessions are first-class dated/timed/room-bound items, not free-text payloads. |
| D5 | Scope chain (institution → campus → department → program → section) resolves on the server. |
| D6 | Every projection carries `tenant_id`, `term_id`, `timetable_version`, `ETag`. |
| D7 | Fail closed: no context or stale version means no session, no exam display, no attendance. |
| D8 | Scheduled work is tenant configuration with module gating — never a per-tenant code branch. |
| D9 | Clock: server bootstrap + monotonic drift; refetch on boot, resume, day boundary and T-3. |
| D10 | Institution archetype is configuration (curriculum/enrollment/progression/attendance policy), never a code branch. |
| D11 | Reports consume `ReportContextResolver`; no report computes time, term or version locally. |
| D12 | Clients use server offset for time and fail closed on drift > 3s or unknown offset. |
| D13 | ExamSeries, admission batch and authority-document version are first-class domain entities. |
| D14 | PII stays in module-owned tables; timeline projections carry only role-required facts. |

## Timeline item categories

| Source | Module | Teaching effect |
|---|---|---|
| `holiday` | `attendance_core` | suppress |
| `working` | `attendance_core` | restore |
| `exam` | `examinations` | suppress regular teaching, publish exam session |
| `academic_plan` | `admin_console` | informational |
| `event` | `admin_console` | suppress |
| `day_tasks` | `admin_console` | informational |
| `exam_sessions` | `examinations` | timed exam facts for board/mobile |

## Scheduled actions

A tenant configures **what should happen**; the engine decides **when**.

```
trigger_type = time | calendar_event | threshold
action_type  = notification.send | smartboard.exam_context | result.release
             | inventory.reorder | audit.create | calendar.announce
```

Examples now expressible without new code:

- Release results at **00:00** or **12:00** on 16 Dec (`result.release`, time trigger).
- Push an exam screen to a board when the exam source is active (`smartboard.exam_context`).
- Raise a purchase order when kitchen stock drops below a threshold (`inventory.reorder`).
- Create an audit task on a declared day (`audit.create`).
- Notify parents at an exact local time (`notification.send`).

Module gating uses the tenant's activated modules from `institution_modules`. A tenant
that does not sell SmartBoard or complex scheduling simply never activates those
modules; no conditional code is written for them.

## Scenario gates

1. Exam day 26/27/28 Nov renders the server-resolved exam session on board/mobile/admin.
2. Holiday suppresses sessions, alerts and ordinary timetable rendering.
3. `follows_day` uses the referenced weekday's timetable.
4. Half-day blocks the wrong half.
5. Version publish increments and clients refetch.
6. Term rollover at local midnight keeps correct term/session ID.
7. Department override wins over institution default.
8. Non-IST tenant resolves correct local date.
9. Missing/stale context fails closed.
10. Result release at 00:00 and 12:00 dispatches once per local date.

## Extension rule

New capability = registry entry + typed payload + handler. Never add a tenant branch,
a client-computed day rule, or a hardcoded date/time.
