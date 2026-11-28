# The institution operating model

Status: **draft for review** · Branch: `feature/multitenancy-foundation` · Owner: platform
Related: [`MULTITENANCY.md`](./MULTITENANCY.md), [`../technical/timetable-normalization.md`](../technical/timetable-normalization.md), [`TODO.md`](../../TODO.md)

This document answers one question: **what is an institution, and how does every client get a
personalized, correct slice of it without a per-school fork?**

`MULTITENANCY.md` answers *whose data is it* and *what did they buy*. This document answers
*how does the institution describe the way it runs*, and *how is that description resolved for a
faculty phone, a student phone, a SmartBoard and the admin site at 09:15 on a Tuesday*.

---

## 1. Definition

An institution is **not a row in a table**. The row is its identity. The institution is the
**aggregate root of a configuration graph**:

- **who it is** — name, slug, domains, branding, locale, timezone, status
- **how it is organised** — campuses, departments, programs, regulations, batches, sections
- **how it uses time** — academic terms, period grids, working weeks, calendar, timetable versions
- **what it teaches** — courses, term offerings, faculty allocations, lab/tutorial groups
- **where it teaches** — rooms, labs, boards, devices
- **what it bought** — modules and capabilities
- **how it wants to operate** — typed policies with platform defaults and tenant overrides

The platform owns the **engine**. The institution owns the **configuration**. If a new requirement
can only be met by editing Python or adding a column for one school, the model has failed.

---

## 2. Principles

| # | Principle | Consequence |
|---|---|---|
| P1 | **Configuration, not code** | A new school is a new configuration graph, never a branch |
| P2 | **Inherit with override** | Each setting resolves down a scope chain; the most specific wins |
| P3 | **Time is first-class** | Terms, grids, calendar and versions are data, not `datetime.now()` calls |
| P4 | **Resolve on the server, project per role** | Clients ask "what is my context?"; they never join timetable tables |
| P5 | **Version everything that changes** | A timetable, a policy and a term are immutable versions with effective dates |
| P6 | **Typed settings, not free-form JSON** | Every settings key has a schema, a default and a validator |
| P7 | **Capabilities, not role names** | Routes and UI gate on `attendance.mark`, not `if role == "faculty"` |
| P8 | **One core, modules at the edge** | Module tables and routes live behind `institution_modules` |

---

## 3. The five layers

```
+-----------------------------------------------------------------------+
| 5  POLICY        modules · capabilities · typed settings · branding   |
+-----------------------------------------------------------------------+
| 4  DELIVERY      offerings · allocations · groups · rooms · boards    |
+-----------------------------------------------------------------------+
| 3  TIME          terms · calendar · grids · versions · overrides      |
+-----------------------------------------------------------------------+
| 2  STRUCTURE     campuses · departments · programs · batches · sections|
+-----------------------------------------------------------------------+
| 1  IDENTITY      id · slug · domains · timezone · locale · status     |
+-----------------------------------------------------------------------+
```

### Layer 1 — Identity (done)

`institutions` (`id`, `slug`, `name`, `code`, `timezone`, `isolation_mode`, `status`) and
`institution_domains`. The timezone is the authority for "today", "now" and every schedule
projection.

**Current gap:** 16 call sites still hardcode `Asia/Kolkata`. `institutions.timezone` exists but is
not read. Fixing this is a prerequisite for a second school in another timezone.

### Layer 2 — Structure

```
institution
├── campus                     (physical site: main, city, north)
│   └── room / lab / board
├── department                 (AIML, CSE, ECE ...)
│   └── program                (B.Tech CSE (AI & ML), MBA ...)
│       ├── regulation         (R22, R24 — the curriculum version)
│       └── batch              (admission cohort: 2023, 2024 ...)
│           └── section        (division: A, B, C ...)
│               └── student_group   (lab batch / tutorial group)
└── academic_term              (2026-27 I-Sem, 2026-27 II-Sem)
```

The important correction: a **section is a stable cohort division**, not a term. `CSE-AIML-A`
stays `A` for four years. The term is a property of the offering and the timetable version, not of
the section. Today `sections` carries `academic_year` and `semester`, which conflates cohort and
term and makes "next semester" a data rewrite instead of a new term row.

### Layer 3 — Time

This is the hardest layer and the one that decides whether departmental autonomy is real.

```
                 ┌──────────────────────────────────────────────┐
   date ────────▶│ calendar_day: holiday | working | exam | event│
                 │              follows_day: Monday?             │
                 └──────────────────────┬───────────────────────┘
                                        ▼
                 ┌──────────────────────────────────────────────┐
                 │ academic_term: 2026-27 / I-Sem                │
                 └──────────────────────┬───────────────────────┘
                                        ▼
                 ┌──────────────────────────────────────────────┐
                 │ time_pattern: working week + period grid      │
                 │ resolved by scope (department > program > ...)│
                 └──────────────────────┬───────────────────────┘
                                        ▼
                 ┌──────────────────────────────────────────────┐
                 │ timetable_version: published, effective range │
                 └──────────────────────┬───────────────────────┘
                                        ▼
                 ┌──────────────────────────────────────────────┐
                 │ timetable_entries: day, period, offering,     │
                 │ section/group, faculty, room                  │
                 └──────────────────────┬───────────────────────┘
                                        ▼
                 ┌──────────────────────────────────────────────┐
                 │ date overrides: substitution, room change     │
                 └──────────────────────┬───────────────────────┘
                                        ▼
                    role-scoped projection (faculty / student / board)
```

Tables:

| Table | Purpose |
|---|---|
| `academic_terms` | `institution_id`, `code`, `name`, `starts_on`, `ends_on`, `is_current` |
| `calendar_days` | replaces `institution_holidays`; `date`, `kind`, `name`, optional `follows_day`, scope |
| `time_patterns` | named working week + default grid, scoped to institution/campus/department/program |
| `period_grids` | a named daily grid (CSE 8 periods, MBA 6 periods, lab block) |
| `periods` | `grid_id`, `period_number`, `label`, `start_time`, `end_time`, `kind` (class/break/lab) |
| `timetable_versions` | `term_id`, `version_no`, `status` (draft/published/superseded), `effective_from/to` |
| `timetable_entries` | `version_id`, `day_of_week`, `period_id`, `offering_id`, `section_id`, `group_id`, `faculty_id`, `room_id` |
| `timetable_overrides` | keep: date-specific faculty/room substitution |

The current `slot_definitions` is institution-wide. It becomes `periods` under a `period_grids`
row. The current `timetable_slots` is unversioned and term-less; it becomes `timetable_entries`
under a published `timetable_versions` row. The old tables stay as compatibility views during
the migration.

### Layer 4 — Delivery

- `course_offerings` — the real class instance: `term_id`, `course_code`, `section_id`,
  `coordinator_id`, `kind` (lecture/lab/tutorial), capacity. Timetable entries point here, not at
  a bare `course_code`.
- `offering_faculty` — many faculty per offering; supports team teaching and substitutions.
- `student_groups` + `student_group_members` — lab batches and tutorial groups. The DB already
  has a `timetable_slots.lab_group_id` migration, but the column was never applied (stamp-ahead
  history) and the model does not declare it. It must become a real group reference.
- `enrollments` — point at `offering_id`; keep `course_code`/`section_id` as derived columns
  during migration.
- `rooms` / `boards` — a board is bound to a room; a room belongs to a campus. The board inherits
  whichever entry is scheduled for that room at that period.

### Layer 5 — Policy

- `institution_modules` — entitlement rows (Phase 5).
- **Capabilities** — a code-side registry (`attendance.mark`, `timetable.publish`,
  `board.display`, `report.export`) exposed in the context payload and enforced server-side.
- `institution_settings` — typed key/value with `schema_version`; platform default + tenant
  override. Branding, locale, attendance radius, session timeout, thresholds, notification
  templates all live here. **No free-form blob without a schema.**
- `branding` — logo, colours, display name per client surface (web, mobile, board).

---

## 4. Inherit with override

Every configurable thing resolves down a scope chain. The resolver walks from the most specific
scope upward and returns the first value that is set.

```
platform default
   └── institution
        └── campus
             └── department
                  └── program
                       └── section / group
```

Examples:

| Setting | Institution | Department | Result |
|---|---|---|---|
| Period grid | 8-period default | MBA: 6-period grid | MBA uses 6; everyone else 8 |
| Working week | Mon–Fri | CSE: Mon–Sat | CSE has Saturday; MBA does not |
| Attendance radius | 50 m | Lab block: 80 m | Labs tolerate drift |
| Notification template | English | Telugu-medium section: Telugu | Per-section language |
| Holiday | Diwali | Campus north: local holiday | Calendar day scoped |

This is how "the institution decides what it needs" without a fork: the institution sets a sane
default, a department overrides the one thing that differs, and the resolver does the rest.

---

## 5. The context protocol

Every client asks the same question in a different shape: **"what is true for me, here, now?"**
The answer is resolved server-side.

### 5.1 Pre-login bootstrap (by hostname, no token)

`GET /api/v1/tenant/bootstrap` → public tenant facts only:

```json
{
  "tenant": {"id": "01H...", "slug": "mrcet", "name": "Malla Reddy College ..."},
  "timezone": "Asia/Kolkata",
  "locale": "en-IN",
  "auth": {"methods": ["firebase"], "school_code_required": true},
  "branding": {"logo_url": "...", "primary_color": "#..."},
  "modules_public": ["attendance_core", "smartboard"]
}
```

The hostname selects a tenant for **branding and login only**. Authorization still comes from the
token (D8).

### 5.2 Post-login context (the endpoint every app calls once)

`GET /api/v1/me/context`:

```json
{
  "tenant": {"id": "01H...", "slug": "mrcet", "timezone": "Asia/Kolkata"},
  "user": {"id": "u_...", "name": "...", "roles": ["faculty"]},
  "term": {"id": "term_2026_1", "academic_year": "2026-27", "semester": "I-Sem"},
  "modules": ["attendance_core", "smartboard", "admin_console"],
  "capabilities": ["attendance.mark", "timetable.view"],
  "schedule_version": 7,
  "server_time": "2026-11-08T09:15:00+05:30"
}
```

`modules` and `capabilities` are authoritative: the client hides what is absent, and the server
returns `403 MODULE_NOT_ENABLED` / `403 FORBIDDEN` if it is called anyway.

### 5.3 Resolved schedule

`GET /api/v1/me/schedule?from=2026-11-08&to=2026-11-14` returns **resolved entries**, not raw
tables. Each entry already has the effective period times, the substitution applied, and the
version it came from:

```json
{
  "tenant_id": "01H...",
  "term_id": "term_2026_1",
  "timetable_version": 7,
  "entries": [
    {
      "date": "2026-11-10",
      "period": {"number": 3, "label": "P3", "start": "11:00", "end": "11:50"},
      "course": {"code": "R22A0521", "name": "..."},
      "section": {"id": "...", "name": "CSE_AIML_3A"},
      "room": {"id": "room_4114", "number": "4114"},
      "faculty": {"id": "u_...", "name": "..."},
      "kind": "lecture",
      "source": "published",
      "override": null
    }
  ]
}
```

Every response carries `tenant_id`, `term_id` and `timetable_version`. A client that receives a
newer version discards everything older. An `ETag` on the schedule makes polling cheap.

### 5.4 Board context

`GET /api/v1/boards/{board_id}/context` — no user identity, only the board's binding:

```json
{
  "tenant_id": "01H...",
  "board": {"id": "IASB-4208", "room_id": "room_4114"},
  "now": {"period": 3, "starts": "11:00", "ends": "11:50", "remaining_seconds": 1240},
  "current": {"section": "...", "course": "...", "faculty": "...", "roster_count": 70},
  "next": {"period": 4, "starts": "11:55"},
  "schedule_version": 7,
  "active_session": null,
  "branding": {"logo_url": "..."}
}
```

The board never computes the timetable. It renders what the server resolved for its room.

### 5.5 Change propagation

When a timetable is published, a period is overridden, or a term changes, the server emits:

```json
{"tenant_id": "01H...", "type": "TIMETABLE_CHANGED", "term_id": "...",
 "timetable_version": 8, "effective_from": "2026-11-11", "emitted_at": "..."}
```

on the tenant channel and the board channels. Clients refetch; they never patch locally.

---

## 6. Per-client projection

The same underlying graph, five different projections:

| Client | Identity | Asks for | Gets |
|---|---|---|---|
| Faculty app | user + role | `me/schedule`, `me/context` | my periods, substitutions, next class, roster, session state |
| Student app | user + section + group | `me/schedule` | section timetable + electives + only my lab group; changes |
| Parent app | user + child | `children/{id}/schedule` | child's section timetable, read-only |
| SmartBoard | board id (device binding) | `boards/{id}/context` | room, current/next period, section, roster, active session, branding |
| Admin site | user + scope | `admin/timetable/versions` | full graph, draft/publish/diff, policy editors |
| BusUnit | device id | `transport/trips` | routes and trips — never the academic timetable |

The critical rule: **personalization is a server-side projection of the same graph**, not a
client-side filter over a full dump. A student phone never receives another section's timetable; a
board never receives another room's roster.

---

## 7. Hard cases this model must absorb

| Case | Mechanism |
|---|---|
| CSE runs 8 periods, MBA runs 6 | `period_grids` scoped to department; `time_patterns` selects the grid |
| Saturday working only for one department | `time_patterns.working_days` scoped to department |
| "Tuesday follows Monday's timetable" | `calendar_days.follows_day = Monday` |
| Exam week with a different grid | `calendar_days.kind = exam` + a dedicated `timetable_version` |
| Diwali holiday only on the north campus | `calendar_days` scoped to campus |
| Lab batch A and B alternate weeks | `student_groups` + `timetable_entries.group_id` |
| Elective shared by three sections | `course_offerings` + cross-section `enrollments`; student projection is the union |
| Faculty teaches in two departments | `offering_faculty`; schedule projection is by faculty, not department |
| Timetable changes mid-term | a new published `timetable_version` with `effective_from`; old sessions keep the old version |
| Two shifts (morning/evening) | `time_patterns` per shift; sections belong to a shift |
| New college with a different structure | archetype preset + configuration, no code |
| One school needs a unique report | a module-owned table/route behind an entitlement |

---

## 8. Academic archetypes: school and college are the same engine

A K-12 school and a B.Tech college differ in **how a student is grouped, how the curriculum is
chosen, and how progress is measured**. They do not need different engines.

### 8.1 The difference that matters

| Dimension | K-12 school | Higher education (B.Tech) |
|---|---|---|
| Home grouping | class/grade section (8A) | program + admission batch + division (AIML 2023 A) |
| Curriculum | fixed per grade/board | regulation (R22/R24) + study plan, core/elective/lab |
| Course choice | none; stream choice in 11–12 | electives, minors, honours, backlogs; CBCS |
| Term | term/quarter, annual | semester (odd/even), 8 semesters over 4 years |
| Progression | annual grade promotion | credit-based; detention, backlog, lateral entry |
| Timetable | one timetable per section | per-offering; student timetable is a union, free periods are valid |
| Attendance | daily or period, section roster | per session, offering roster, 75% per course |
| Teacher | class teacher + subject teachers | course faculty + mentor/advisor |
| Student device | usually none; parent app | student app |

The mistake to avoid: modelling "school" and "college" as two products. The correct move is to
model **curriculum + enrollment policy + progression rule**, and let the same timetable and
attendance engines read the result.

### 8.2 The unified entities

```
program                 B.Tech CSE (AI & ML)      | Class 8 (CBSE)
 └── regulation          R22 / R24                 | Syllabus 2026
      └── curriculum_item (term_no, course, category, credits, weekly_hours,
                           enrollment_policy, prerequisites)
batch                   2023 admission cohort     | 2026 grade cohort
 └── section             A / B / C                 | 8A / 8B
      └── student_group   lab batch / tutorial     | activity group (optional)
academic_term           2026-27 I-Sem             | Term 1 / Term 2
course_offering         (term, course, section or open pool, coordinator, capacity, kind)
enrollment              student ↔ offering        | auto for every section offering
```

`course_offering` is the missing table in the current schema. A timetable entry, an attendance
session and an enrollment must all point at the same offering; that is what makes electives,
team teaching, lab groups and substitute faculty consistent.

### 8.3 Enrollment policy: the one switch

Every `curriculum_item` (and every offering) declares how students join it:

| Policy | Meaning | Used by |
|---|---|---|
| `cohort_auto` | every student in the section/batch is enrolled automatically | K-12 subjects; B.Tech core |
| `student_choice` | student selects from a pool during a window; capacity + eligibility rules | B.Tech electives; 11–12 streams |
| `prerequisite` | enrollment allowed only if prerequisite courses are passed | higher ed |
| `opt_in` | optional add-on (honours, minor, certificate) | higher ed |

K-12 is not a special case: it is a curriculum where **every item is `cohort_auto`**. Higher ed is
a curriculum with **core `cohort_auto` items and `student_choice` items**. The registration
service, the timetable projection and the attendance roster are identical code paths.

### 8.4 Progression

- **K-12** uses `progression_rule = annual_grade`: at the end of the year the section moves to the
  next grade. Promotion can be blocked, but the rule is one step per year.
- **Higher ed** uses `progression_rule = credit_based`: the student advances by earning credits,
  not by time. A student in semester 5 may still be clearing a semester 3 backlog. Lateral entry
  starts at semester 3.

`student_term_progress` records `term_id`, `credits_registered`, `credits_earned`, `cgpa`,
`backlogs`, `status` (promoted / detained / readmitted / graduated). The schedule projection
reads the student's current registrations, never the nominal batch year alone.

### 8.5 Attendance semantics

| | K-12 | Higher ed |
|---|---|---|
| Scope | daily attendance and/or period attendance | per course session |
| Roster source | section | offering enrollment |
| Threshold | school policy, often 75% | 75% per course, condonation rules |
| Snapshot | section roster at the start of the day/period | offering roster at session start |

Make `attendance_scope` and `roster_source` explicit on the offering/policy. At session start,
**snapshot the roster** into the session so a later elective change cannot rewrite history.

### 8.6 Timetable semantics

- K-12: the section's offerings fill the week. One section timetable, one class teacher, one
  roster.
- Higher ed: core offerings are section-based; electives are pooled across sections. The student's
  timetable is the **union of their registered offerings**, and free periods are valid. Elective
  registration must reject a choice that clashes with a core period.

Timetable entries therefore reference `offering_id`, not `section_id` alone. The section remains
on the entry as a projection hint and for K-12 compatibility.

### 8.7 Worked example: MRCET B.Tech

- Batch 2023, B.Tech CSE (AI & ML), regulation R22, currently semester I-Sem 2026-27.
- Sections 4A–4E are the home divisions for core courses.
- Labs split each section into groups A/B; the lab offering has two entries, one per group.
- An elective pool is offered to all four sections; a student in 4A may sit with 4C.
- The student's timetable = 4A core + chosen electives + lab group. The projection is computed,
  not stored per student.
- Attendance is per offering session; percentage is per course; 75% triggers the shortage report.
- A backlog in a semester 3 course is registered as an offering in the current term; it appears in
  the same projection.

### 8.8 Worked example: a K-12 school

- Class 8, section A, fixed subjects for the year.
- Every curriculum item is `cohort_auto`; the section is enrolled in all offerings in one step.
- The timetable is the section's weekly grid; the class teacher sees the whole roster.
- Attendance is daily and per period; parents receive absence notifications.
- There is no course choice, no credits, no CGPA; progression is annual.
- `student_app` is not entitled; only the parent app and the board are.

The same tables, the same resolver, the same projection endpoints. Only the configuration differs.

### 8.9 Migration: what changes

| Current | Becomes |
|---|---|
| `sections.academic_year` / `semester` | `academic_terms` + `course_offerings`; section is a stable cohort |
| `enrollments(course_code, section_id, year, semester)` | `enrollments(offering_id)`; course/section derived |
| `timetable_slots(course_code, section_id, ...)` | `timetable_entries(offering_id, section_id, group_id, version_id)` |
| `attendance_sessions(section_id, course_code)` | `attendance_sessions(offering_id)` + roster snapshot |
| no curriculum plan | `curriculum_items` per regulation and term |
| no progression | `student_term_progress` + `progression_rules` |
| no lab groups | `student_groups` + `student_group_members` |

Compatibility: keep `course_code`/`section_id` on enrollments and sessions as derived columns
until every reader is migrated. Do not drop them in the same release that adds offerings.

### 8.10 Invariants ("no more issues")

These are release gates, not aspirations:

1. Every student has exactly one active home section within a program/batch.
2. Every enrollment references an offering whose term is the active term; closed terms are
   immutable.
3. A student cannot hold two enrollments for the same course in the same term.
4. Elective registration rejects capacity overflow, unmet prerequisites and timetable clashes.
5. No faculty and no room is double-booked in the same period for the same institution.
6. A session roster is a snapshot; attendance records reference only snapshot students.
7. Attendance percentage is computed per offering and threshold policy is applied consistently.
8. A published timetable version is immutable; changes create a new version with `effective_from`.
9. No session is scheduled on a holiday unless the calendar day explicitly allows it.
10. A `calendar_day.follows_day` resolves to the referenced day's timetable, not the weekday's.
11. Cross-tenant reads return zero rows; cross-tenant writes are rejected.
12. A K-12 section has a complete curriculum for the term; a higher-ed student's credit load is
    within the program's min/max unless flagged.

### 8.11 Acceptance tests

Add `backend/scripts/validate_tenant.py` (invariant checks) and a CI test that seeds two
tenants: `k12_demo` and `btech_demo`. The test must pass:

- bootstrap by hostname returns only public branding and modules
- `/me/context` returns the right term, roles and capabilities
- a student's schedule is the union of core + elective, with the lab group filtered
- a faculty schedule includes substitutions and team-teaching offerings
- a board context resolves the room's current and next period
- registering an elective with a clash is rejected
- publishing a new timetable version increments the version and is visible to clients
- a holiday and a "follows Monday" day resolve correctly
- a backlog course appears for a semester-5 student
- a cross-tenant request returns 404/403, never data

The tenant is not "ready" until this suite passes for its archetype.

---

## 9. Where does a new requirement go?

Use this table before writing a migration:

| Requirement | Put it in | Not in |
|---|---|---|
| A different period grid | `period_grids` + `periods` (scoped) | a new column, a fork |
| A different working week | `time_patterns` | hardcoded weekday checks |
| A holiday, exam or event | `calendar_days` | a Python `HOLIDAYS` set |
| A curriculum revision | `regulations` + `curriculum_items` + `course_offerings` | editing `courses` in place |
| K-12 vs B.Tech course choice | `curriculum_items.enrollment_policy` | a per-archetype code path |
| An elective / minor / honours pool | `course_offerings` + `student_choice` | a core column |
| A backlog or lateral entry | `student_term_progress` + a current-term offering | assuming the batch year decides the semester |
| A lab/tutorial split | `student_groups` | a section-name convention |
| A feature the school bought | `institution_modules` | an env var |
| A number (radius, timeout, threshold) | typed `institution_settings` | `os.environ` or a constant |
| Branding, wording, language | `institution_settings` + `branding` | a client build |
| A new domain | `institution_domains` | `institutions.domain` |
| A field only one school needs | module table or a typed settings key | a core column |
| A new role-like permission | capability registry | `if role == ...` |

**Rule of thumb:** if the requirement is about *identity or structure*, it is a core table. If it
is about *policy*, it is typed settings. If it is about *time*, it is a versioned row. If it is
about *one module*, it stays inside that module.

---

## 10. Onboarding and templates

New tenants should not need an engineer. The onboarding wizard:

1. **Archetype** — `k12_school`, `engineering_college`, `university`, `coaching_center`.
   An archetype is a **seed preset** (default hierarchy, grids, policies), not a code path.
2. **Identity** — name, slug, domains, timezone, locale, branding.
3. **Structure** — campuses, departments, programs, regulations, batches, sections.
4. **Time** — academic terms, working weeks, period grids, calendar.
5. **People** — admin/faculty/student import with dry-run validation.
6. **Timetable** — import or build, validate conflicts, publish version 1.
7. **Modules** — enable what they bought; the wizard refuses unmet `requires`.
8. **Smoke test** — a synthetic "first day" that resolves a faculty, student and board
   projection; if any is empty, the tenant is not ready.

Two accelerators:

- **Clone** — copy the configuration graph (not the data) from an existing tenant, then edit.
- **Export/import** — a tenant's configuration as a signed bundle for support and staging.

### 10.1 What is implemented

The **state machine** and the **readiness gate** are implemented.

- `app/core/tenant_lifecycle.py` — the seven states and every declared move
  between them. A move that is not declared raises; it is never a silent
  no-op. Every move out of service carries a reason.

  ```
  provisioning -> configuring -> validating -> active
  active       -> suspended | exiting
  suspended    -> active | exiting
  exiting      -> archived | suspended
  archived     -> provisioning   (reinstatement: a return to the START)
  ```

- `app/services/tenant_readiness.py` — steps 1–8 above as eight
  questions the database can answer. Each returns a detail and a remedy,
  not just a boolean, and a check that cannot run counts as **failed**.

- `app/services/tenant_lifecycle_service.py` — the moves, the audit
  trail, and the exit process: export, then observe the retention
  promise, then archive. A school cannot be archived over an open support
  session.

- `app/modules/platform/lifecycle.py` — seven platform routes. The
  transition route is the only way a tenant's status changes anywhere in
  the product.

Two consequences worth stating plainly:

- **A tenant is not live until the gate passes.** `create_institution`
  creates it in `provisioning`, not `active`.
- **A pre-live tenant may sign in.** The school is still building itself
  and must be able to log in and configure. The three off states —
  `suspended`, `exiting`, `archived` — deny sign-in.

Still to build: the **wizard itself** — bulk import with dry-run
validation (steps 5 and 6), the clone accelerator, and the signed
configuration bundle.

---

## 11. Migration path from today

The current schema is a good skeleton: `departments`, `programs`, `sections`, `courses`,
`rooms`, `slot_definitions`, `timetable_slots`, `timetable_overrides`, `enrollments`,
`calendar_days` (formerly `institution_holidays`). The work is to separate term, grid and
version, and to resolve reads.

| Phase | Work | Risk |
|---|---|---|
| 0 | Institution registry, domains, roles (done) | low |
| 1 | `academic_terms` + `calendar_days`; backfill 2026-27; read timezone from `institutions` (**done, `0048`**) | low |
| 2 | `period_grids` + `periods`; backfill from `slot_definitions`; scope to department | medium |
| 3 | `timetable_versions` + `timetable_entries`; dual-write `timetable_slots`; publish v1 | high |
| 4 | `course_offerings`, `offering_faculty`, `student_groups`; move enrollments | medium |
| 5 | Context API + schedule projections; apps switch to it | medium |
| 6 | `institution_modules` + capabilities; `institution_settings` | medium |
| 7 | Tenant-scope the 42 tables + RLS (I1) | high |

Compatibility: `slot_definitions` and `timetable_slots` stay as views or dual-written tables
until every reader is on the new model. `attendance_sessions` keeps `slot_id` as the link to the
period; add `timetable_version` so an old session is never re-interpreted with a new grid.

---

## 12. Assumptions to confirm with MRCET

These change the shape of Phase 1–3, not the principles:

1. **One campus or several?** `rooms.campus_id` exists as a bare string; no campus table.
2. **One shift or morning/evening?** Determines whether `shifts` is a first-class table.
3. **Do departments use different period grids today?** If yes, Phase 2 is urgent; if no, the
   default grid can stay institution-wide longer.
4. **Are lab batches and electives in use?** 15 AIML sections suggest lab groups; the table is
   absent.
5. **Who owns the timetable — central cell or departments?** Determines who can publish.
6. **Are sections stable cohorts or re-formed each term?** The current `sections.academic_year`
   suggests re-formed; the naming (`3A`, `4A`) suggests stable.
7. **What are the exact 2026-27 term dates and holiday calendar?**

---

## 13. Non-goals

- Per-school database schemas or per-school deployments. `isolation_mode = dedicated` is an
  escape hatch for a legal requirement, not the default.
- A generic form builder for arbitrary fields. New *typed* settings are cheap; arbitrary EAV is
  not.
- Client-side timetable computation. The server is the only resolver.
- Letting a module reach across another module's tables. Modules compose through the context API
  and shared core tables, not by joining each other's internals.
