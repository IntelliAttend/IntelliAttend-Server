# TODO — Multitenancy & Metadata

**Branch:** `feature/multitenancy-foundation`
**Scope:** local `intelliattend_dev` only. Production is untouched until the cut-over item below.
**Contract:** [`docs/architecture/MULTITENANCY.md`](docs/architecture/MULTITENANCY.md)
**Last updated:** 2026-11-28 (time/calendar kernel + ICOP domain completeness)

This is the working checklist for making IntelliAttend a real multitenant school OS.
It tracks the metadata gaps found in the 2026-11-08 audit of the production-copy database.

---

## P0 — Core Foundation: Academic / Admission / Fee (added 2026-12-02)

**The only three areas in scope until they are production-ready.** Everything else waits.
We fix roots, not symptoms. For every item the order is:
**model + migration → service → API → UI → test**. An item is not done until all five pass.

GitHub check 2026-12-02: no open feature issues in `IntelliAttend-Server` (only Dependabot
PRs), so direction comes from the code audit recorded here, not from stale docs.

### A — Academic core (the base for school AND college)

- [x] **A1 — One answer for the fiscal year.** `core/settings.py` registry defaults
  `fiscal_year_start_month=4`, `models/institution.py` defaults `7`. Two sources of truth.
  Fix: the institution row is authoritative; settings reads from it.
  Done when: changing the institution's start month changes numbering and fee year everywhere.
- [x] **A2 — Section is a stable cohort, not a one-year record.** `models/department.py`
  Section still has free-text `academic_year` + `semester` while docs say the term lives on
  the offering/timetable version. Fix: use `batch_id` + `term_id` links; remove the
  free-text where it does not belong. Done when: a section moves to a new year without
  rewriting its identity.
- [x] **A3 — Remove the dead `is_current` flag.** `academic_terms.is_current` was set once
  by migration 0048 and never refreshed; `core/timekernel/terms.py` deliberately ignores it.
  Fix: delete it or maintain it. No dead state. Done when: current term comes only from
  `starts_on`/`ends_on`.
- [x] **A4 — Normalize `academic_year` columns.** Several are `String(9)` but the real value
  is 7 chars (`2026-27`). Fix: model, migration, and validation agree on one shape.
- [x] **A5 — Never accept a made-up academic year.** Admission and fee take `academic_year`
  as a free string with no check. Fix: validate against `academic_terms` for the institution;
  fail closed. Done when: an unknown year returns a clear error, not silent bad data.
- [x] **A6 — Term management is missing completely.** No service, no route; terms were seeded
  once by a migration with `source='convention'`. Fix: service + API + UI to create a term
  and confirm real dates (`source='confirmed'`). Done when: a school sets its own terms in product.
- [x] **A7 — Make admission batches real.** `models/admission_batch.py` exists (migration
  0090) but has no service, no route, no seed. Fix: service + API + seed; link sections to
  batches. Done when: a batch can be created, listed, and chosen at admission.
- [x] **A8 — DECIDED: defer the offering/elective engine.** `course_offerings`, `student_groups`,
  2026-12-02 decision: defer - K-12 does not need electives yet;
  no half-built tables. Revisit when a higher-ed tenant actually needs
  student_choice enrollment. Section academic_year/semester remain the
  documented legacy source until then (A2).
- [x] **A9 — Campus must be a real entity (naming + structure root fix).** Four tables store
  `campus_id` as a bare string with two inconsistent widths (`String(20)` and `String(50)`),
  and there is no `campuses` table. Create `campuses(id, institution_id, code, name, ...)`;
  convert every bare `campus_id` into a real FK with one consistent type; backfill one row
  per distinct `(institution, campus)` already in data. This removes the "bare string" noise.
  Done when: no tenant table has a campus value that does not resolve to a campus row.
- [x] **A10 — Remove the duplicate hierarchy and the "org" name (approved 2026-12-02).**
  `models/org_structure.py` shadows campus/department/section with `OrgUnit(kind=...,
  resource_type, resource_id)` — a second, untyped tree that the authority engine reads
  instead of the real tables. "Org" is also SKOOL4U's word for tenant (`OrgId`), so the
  same word means two different levels. Rename `OrgUnit`→`ScopeNode`,
  `OrgAssignment`→`ScopeAssignment`, `org_preset_service`→`scope_preset_service`; replace
  `resource_type`/`resource_id` with typed FKs (`campus_id`, `department_id`, `program_id`,
  `section_id`). Update `core/tenancy/scoped.py` queries. Keep the top-down authority
  inheritance — it is good engineering and already tested. Do this now (early stage).
- [x] **A11 — Write the strict vocabulary and enforce it.** In `docs/architecture/CONTEXT.md`:
  Institution = tenant/customer/legal school-or-college (KEEP — never rename);
  Campus = physical site under an institution; Department = academic unit;
  Program = degree or grade; Batch = intake cohort; Section = stable division in a batch;
  ScopeNode = internal authority binding point, never school-facing;
  Organization = **only** when describing SKOOL4U artifacts, never in our code.
  Done when: no `org_` identifiers remain in our code, and docs use one word per concept.

### B — Admission (must be correct before fee)

- [x] **B1 — Put year and batch on the admission.** `Admission` has only `batch_year: int`;
  `AdmissionCreate` has no academic year. Add `academic_year` + `batch_id` to model and schema.
  Done when: an enquiry already knows its year and intake cohort.
- [x] **B2 — Stop taking the year from the caller at enrolment.** `AdmissionService._enrol_in`
  accepts `academic_year` as a free string from the API caller. Resolve it from the admission
  record / term resolver. Done when: enrolment uses the institution's real current term.
- [x] **B3 — Validate the section belongs to that year.** Nothing checks that the chosen
  section is in the same academic year as the enrolment. Reject mismatch before creating the
  student and enrolment.
- [x] **B4 — Make `fee_agreed` honest.** The workflow state says fee agreed, but the
  `FeeAgreement` row is created later at enrolment by the `admission.committed` subscriber.
  Either create the agreement at that step or rename the state. Done when: state matches reality.
- [x] **B5 — Choose the batch at enquiry.** Batch is never linked at admission, so the intake
  cohort is lost. Add batch selection to `AdmissionCreate`, store it, use it at enrolment.

### C — Fee (after admission)

- [x] **C1 — One active agreement per student PER YEAR (critical).** `FeeService.apply_structure`
  comment says "per academic year" but the query has no `academic_year` filter, so a student
  can never get a Year 2 fee. Fix: filter by year; supersede within a year.
  Done when: Year 1 = ₹50,000 and Year 2 = ₹55,000 both exist and are correct.
  **NOTE: C1 and C2 are one atomic fix — they are the same bug from two sides.**
- [x] **C2 — Make the ledger year-aware.** `FeeService.ledger()` sums ALL active agreements
  across ALL years with no year parameter. After C1 this would wrongly add Year 1 + Year 2.
  Fix: year-scoped ledger (default: current term). Done when: "what does this student owe
  THIS year?" has one correct answer.
- [x] **C3 — Add uniqueness constraints.** No unique on `fee_structures`
  `(institution, code, academic_year, programme)` or on active `fee_agreements`
  `(student, academic_year)`. The database must refuse duplicates.
- [x] **C4 — Allow editing a fee structure.** Only create exists; a school cannot revise a
  fee. Add PATCH with effective-date rules; old agreements keep their snapshot.
- [x] **C5 — Decide on instalments.** `fee_heads.recurrence` (`once`/`term`/`month`/`year`)
  is stored but never used. No instalments or due dates. Decision required: build now or
  declare flat annual only. No dead field.
- [x] **C6 — Store `campus_id` on `FeeReceipt`.** It is used for numbering but never saved,
  so campus-wise fee collection cannot be reported.
- [x] **C7 — Year rollover as a flow.** Every student is re-applied by hand. Add a
  "roll fees to next year" workflow + event reusing the same apply path, audited.
- [x] **C8 — Link fee year to `academic_terms`.** Fee `academic_year` is a free string like
  the rest; validate it via A5. Done when: a fee cannot attach to a non-existent year.

### Work order

1. A1 (DONE) → 2. A9–A11 (campus table + scope-node naming + vocabulary — do before B,
because admission stores a bare campus_id) → 3. A2–A8 (academic year/terms/batches + A8 decision)
→ 4. B1–B5 (admission) → 5. C1+C2 together (atomic) → 6. C3–C8 (constraints, editing, decisions).

**Naming decision 2026-12-02 (user approved):** keep "Institution" as the tenant name.
No rename. `Org*` → `Scope*` is a separate, deliberate correction of the authority tree.

---

## Done on this branch

- [x] Tenant boundary contract: isolation model, enforcement, failure semantics (`7e6b41ca`)
- [x] Route inventory: 288 operations, 45 unguarded (`7e6b41ca`)
- [x] Seven architecture diagrams embedded in the contract (`7309c9cf`)
- [x] D8 addressing/domains + §8 (`efdd7462`)
- [x] D9 naming standard, role split, RLS blocker, Appendix B (`803cf808`)
- [x] Local DB renamed `intelliattend_school` → `intelliattend_dev`
- [x] Roles: `intelliattend_owner` (DDL), `intelliattend_app` (DML, NOBYPASSRLS),
      `intelliattend_readonly`, `intelliattend_backup`
- [x] Tenant consolidation: `mrcet_001` absorbed into `mrcet`, 21 inert test tenants deleted,
      NULL-tenant rows assigned (`8fd9dc95`)
- [x] Tenant registry: `institutions.slug / timezone / isolation_mode`,
      `institution_domains` with `mrcet.intelliattend.app` + `mrcet.ac.in` (`c9243d6e`)
- [x] Academic metadata repair: enrollment year (634), student program/department links (5),
      session terms (12), course regulations (123), timetable grid links (152), room floors (3)
      (`c9243d6e`)
- [x] Entitlement choke point (`TenantContext`/`TenantRepository`, heuristics deleted, `tests/tenancy/` 28 green), committed local-only
- [x] Schema completion 0047 (28 tables tenant-pathed + FK + index, zero NULLs via `validate_tenant_scope.py`), committed local-only
- [x] Architecture context updated (`docs/architecture/CONTEXT.md`, §7 business needs + §9 open needs), committed local-only
- [x] Transport branch merged so `alembic upgrade head` has a single target (`0045_merge_heads`)
- [x] Phase 1 time model (`0048_academic_terms_calendar`): `academic_terms` seeded,
      `calendar_days` renamed from `institution_holidays` (+ kind/follows_day/scope),
      `term_id` linked on the four term-bearing tables, tenant-local clock in
      `app/core/time.py` replacing all 16 hardcoded `Asia/Kolkata` sites,
      `scripts/validate_time_model.py` gate, `tests/tenancy/test_time_model.py` 14 green

---

## P0 — Super admin platform (backend + frontend)

**Who:** `super_admin` only — platform operator. **Identity comes from `platform_admins`
(a separate table with NO `institution_id` column, NOT from `users`),** resolved by the
`platform_admin` Firebase custom claim. Runs context-free (`@platform_level`), every cross-tenant
action is audited (I5). A school row with role `super_admin` is NOT a platform identity.
**Where:** `/api/v1/platform/*` (manifest class `PLATFORM`) + `admin.intelliattend.app`
/ `AdminPanel` `/platform` feature. Not a school app: no attendance marking, no student screens,
no "proxy login" as a school user — only a time-boxed, read-only, audited support session.

### Backend (`backend/app/modules/platform/`)

- [x] **Platform router** (`/api/v1/platform`, `tags=["Platform"]`):
  - `GET /dashboard` — live tenants, module census, rows-per-tenant, attention flags
  - `GET /catalog` — module registry (code, requires, shipping/reserved, tenant count)
  - `GET /institutions` — directory (search, plan filter, status filter)
  - `GET /institutions/{id}` — detail (identity, modules, counts, terms)
  - `POST /institutions` — onboard (creates `institutions` + default domain + seed modules from plan)
  - `POST /institutions/{id}/modules` — activate/deactivate (no delete of data)
  - `POST /institutions/{id}/suspend|archive` — status flip → 403 `TENANT_SUSPENDED`
  - `GET /audit` — the ledger (actor, tenant, action, timestamp) — no delete
  - `POST /support-sessions` + `GET /support-sessions` — open/close read-only tenant sessions
  - `GET /capabilities` + `GET /templates` — capability registry + archetype presets
- [x] **Audit model + migration** — `platform_audit_events` (id, actor, tenant, action, detail, ts);
  every platform mutation writes one row via a `record_audit()` helper. No delete path exists.
- [x] **Capability registry** (`app/core/tenancy/capabilities.py`) — the code-side list:
  `attendance.mark`, `timetable.publish`, `fees.view/reconcile`, `exams.schedule`, … each with
  owning module + default deny. P7: routes/UI gate on capability, never on role name.
- [x] **Role templates as data** — three seed presets (`solo_operator`, `departmental`, `committee`)
  mapping capability → persona (principal / hod / faculty / registrar / accounts). Templates live in
  code + seed; the DB stores only per-user overrides (`user_capabilities`: grant/revoke).
- [x] **Tests** — platform requires `super_admin` (school admin gets 403); activate honors
  `requires` + `shipping`; suspend blocks the tenant; audit rows land on every mutation.

### Frontend (`IntelliAttend-AdminPanel/src/features/platform/`)

- [x] **Shell** (`/dashboard/infrastructure/platform`) — rail: Dashboard, Institutions,
  Institution detail, Onboarding wizard, Catalog, Audit, Support sessions, Health.
- [x] **Dashboard** — 4 KPI tiles (live tenants, modules shipping, suspended/archived, boards offline),
  attention list, recent platform activity feed.
- [x] **Institutions** — one table/row per tenant (address, plan, modules, users, status).
- [x] **Institution detail** (single page) — Modules (toggles with dependency display) /
  People (read-only) / Sessions (open support) / Audit (filtered to tenant).
- [x] **Onboarding wizard** — Step 1 identity (name, slug, timezone, plan) + instructions for
  structure/people import and the smoke test. Single-screen in this pass; stepper lands with Phase 5.
- [x] **Catalog** — shipping vs reserved, requires chain, tenants-live per module.
- [ ] **Audit + support sessions** — audit screen done; live session banner with countdown + "Close now" lands with the WS ticket.
- [x] **Routing/guard** — `/dashboard/infrastructure/platform/*` renders only for `role === super_admin`; every other role → 403.
  School console nav never links here.
- [x] **Data layer** — React Query hooks in `features/platform/api/` (dashboard, institutions,
  modules toggle, onboards, audit). One refresh per screen; mutations invalidate.

### Explicitly out

- Marking attendance / editing student rows / "proxy login" as the school user.
- Billing engine (today: `plan_code` + activation rows only).
- Drag-and-drop low-code builder (P6: typed keys + templates + per-user grant/revoke only).

**Acceptance:** a second platform admin can read the ledger and answer "who touched which tenant,
when"; a `principal`/`admin` calling any `/platform/*` route gets 403; deactivating a module hides
its routes and keeps its rows.

### Platform identity isolation — own credentials, no school relation (0050)

- [x] **Separate store** — `platform_admins` (migration `0050`); the table has NO `institution_id`
  column, structurally. School identities stay in `users`.
- [x] **Claim-based resolution** — Firebase custom claim `platform_admin: true` routes auth to
  `platform_admins` by `firebase_uid`; `/auth/status` returns `super_admin` without touching `users`.
- [x] **Creation is a CLI, never an API** — `scripts/create_platform_admin.py` (one-off, owner creds);
  refuses if the email exists in the school `users` table.
- [x] **Tests** — separation + suspended/missing fail-closed (`tests/tenancy/test_platform_identity.py`).

## P0 — Time & Calendar kernel (added 2026-11-25)

**Branch:** `feature/time-calendar-kernel` (off `school-dev`). Scope: local `intelliattend_dev`
first; production untouched. Source audit: 2026-11-25 codebase audit — the *schema* for time
(0048/0051) exists, but almost no runtime code reads it.

**The invariant:** instants are stored UTC; dates and class times are tenant-local
(`institutions.timezone`); weekdays are ISO 1=Mon..7=Sun; durations are integer minutes;
academic years are `YYYY-YY` with `I-Sem` / `II-Sem`. No fixed `+05:30`, no bare
`datetime.now()` / `date.today()` in business logic.

### A. Clock & units — one authority

- [x] Injectable `Clock` + canonical units in `app/core/timekernel/clock.py`: UTC instants,
      tenant-local dates/times, ISO 1–7 weekdays, integer minutes, IANA validation,
      `time_to_minutes()` that rejects bad values instead of returning midnight
- [ ] Validate `institutions.timezone` at write time (platform router still accepts any string)
- [x] Add lint/CI gate forbidding `datetime.now()`, `date.today()`, `datetime.utcnow()` and
      fixed UTC offsets in business modules; route all business clocks through the kernel
      (`scripts/audit_time_clocks.py`, CI job `time-clocks`, baseline now empty)
- [x] Replace the highest-risk clocks: `period_alert_service.py` (now per-tenant clocks +
      calendar-aware), `session.py` freshness, `session_engine.py` expiry sweeper,
      `core/session_id.py` (tenant-local date)
- [x] Replace the rest of the bare-clock call sites (`student.py`, `faculty.py`,
      `slot_definition_service.py`, `otp_service.py`, `accountable_device_service.py`).
      `datetime.now(UTC)` remains allowed — UTC instants are the storage rule.
      Audit: `python scripts/audit_time_clocks.py` reports 0 findings.
- [x] Standardise weekday numbering in `period_alert_service.py` (was 0=Mon against a 1–7
      column); `timetable_assignment_service.py:38` still uses 0=Mon
- [ ] Wire the typed `SessionPolicy` into all callers (30/30, 30/0, ±3, 10/90, 5/60,
      post-close 30/120/360, max age 180 still coexist)

### B. Academic session / year start — `TermResolver`

- [x] Resolve the active term from `starts_on` / `ends_on` + `source` precedence
      (`confirmed > observed > convention`); `is_current` is ignored. Unbounded terms fail closed
- [ ] Make every writer stamp `term_id` (sections, enrollments, sessions, faculty allocations);
      today **no writer does**, so `validate_time_model.py` fails after any new insert
- [ ] Normalise year/semester vocabulary (`2025-2026`, `Fall`, integer `1..8` → `YYYY-YY` +
      `I-Sem`/`II-Sem`); decide migration vs compatibility view
- [x] Term rollover at local midnight is resolved by dates (test freezes 18:30 UTC = 00:00 IST);
      the old `is_current` flag is no longer the authority
- [ ] Keep a session bound to its original term after rollover (requires the `term_id` writer)
- [ ] Get exact 2026-27 term start/end dates from MRCET → `source='confirmed'`

### C. Calendar — `CalendarResolver`

- [x] `effective_day(tenant, date, scope)` → `{kind, is_teaching_day, follows_weekday,
      timetable_date}`; consumed by alerts. Exports/board/session validation still to wire
- [x] Weekly holidays: Sundays are off by default via `time_patterns.working_days`; a
      `kind='working'` calendar day turns a Sunday into a teaching day
- [x] Inherit-with-override scope chain (section > program > department > campus > institution)
- [x] `follows_day` resolves to the referenced weekday's timetable; a substituted day is a
      **teaching day** (semantics chosen, confirm with MRCET)
- [x] Complete calendar API: `kind` / `scope` / `follows_day` in and out, PUT, bulk, overlap
      validation and authority stamping (migration `0084`, `calendar_admin_service.py`)
- [x] `attendance_export_service.generate_attendance_excel` now resolves teaching days through
      the kernel (Sunday off, working overrides, scoped holidays, `follows_day`)
- [ ] Delete the hardcoded holiday set in `scripts/import_historical_attendance.py`
- [ ] Seed the real 2026-27 holiday/exam calendar once MRCET supplies it (currently 0 rows)

### D. Period grids & working week — `TimePatternResolver`

- [x] `pattern_for(tenant, date, scope)` → working days + grid; `validate_working_days()` is now
      called. No DB CHECK on `working_days` yet
- [ ] Make `periods` / `period_grids` authoritative; keep `slot_definitions` as a compatibility
      mirror (dual-write) until every reader moves; admin slot edits currently cause drift
- [ ] Fix remaining ORM/migration drift: `NULLS NOT DISTINCT` and partial `WHERE is_default`
      indexes exist in 0048/0051 but not in the ORM models. Fixed so far: `academic_terms`
      year check (was length 9, must be 7) and the SQLite partial current-term index
- [ ] Add RLS policies for `academic_terms`, `calendar_days`, `period_grids`, `periods`,
      `time_patterns` (0037 predates them)
- [ ] Scope grids per department (CSE 8 periods vs MBA 6) and support two shifts

### E. Attendance session window

- [x] `SessionWindowResolver` in `timekernel/sessions.py` implements term ∧ teaching day ∧
      weekday ∧ grace window and **fails closed**. `_is_slot_current()` now fails closed too
- [ ] Route every session entry point (faculty, board, WS, expiry) through the resolver instead
      of the legacy raw-SQL `_is_slot_current`
- [ ] Add `date` to `attendance_sessions`, FK `slot_id`, and `term_id` writer; snapshot roster
- [x] Fix stale ACTIVE auto-close (`end_session(..., force=True)` in both stale paths)
- [x] Derive deterministic session IDs from the tenant-local date, not the UTC date

### F. Versioned timetable + projections (after A–E)

- [ ] `timetable_versions` + `timetable_entries` with `effective_from/to`; dual-write
      `timetable_slots`; publish v1
- [ ] Context API: `tenant/bootstrap`, `me/context`, `me/schedule`, `boards/{id}/context` —
      server resolves current/next period; payloads carry `tenant_id`, `term_id`,
      `timetable_version` + ETag
- [ ] Propagate `TIMETABLE_CHANGED` on publish/override/term change

### G. Gates & docs

- [x] `tests/time_kernel/`: 30 passing tests — injectable clock, local/UTC midnight, term
      precedence + rollover, Sunday weekly off, working override, `follows_day`, scoped
      override, exam day, pattern override, fail-closed windows, tenant-clocked alerts,
      session IDs. Existing fail-open regression test updated to require fail-closed
- [x] Full backend suite green on `feature/time-calendar-kernel` (integration/performance
      skipped by default)
- [ ] Extend `scripts/validate_time_model.py` to check writer invariants and calendar coverage;
      run it in CI
- [x] Refresh `docs/architecture/CONTEXT.md` (stale head `0048`, "all clocks fixed" claim;
      now verifies Alembic head dynamically and links the developer workflow)

### C2. Authority-driven calendar administration (added 2026-11-25)

The school authority — not code, not a script — decides what is a holiday. The admin
must be able to declare a holiday with: reason, one-day **or multi-day** duration,
**half-day** (first/second half + boundary time), scope (institution/campus/department/
program/section) and an optional `follows_day` substitution.

- [x] Extend `calendar_days` (migration `0084`, applied locally): `reason_code`, `notes`,
      `ends_on` (inclusive range), `is_half_day`, `half_day_part`, `half_day_boundary_time`,
      `declared_by`, `declared_at`, `source='authority'`; index `(tenant, date, ends_on)`
- [x] `CalendarResolver` resolves rows covering a date range, not only an exact date,
      and exposes half-day teaching windows; `SessionWindowResolver` denies a class that
      falls outside the allowed half (`outside_half_day`)
- [x] Authority-scoped API: admin/principal for any scope; HOD only for their department.
      Full CRUD with `PUT`, validation, overlap detection and tenant stamping from the
      authenticated context (`declared_by` / `declared_at`)
- [x] Admin panel UI (`IntelliAttend-AdminPanel` branch `feature/calendar-authority-admin`):
      calendar manager with reason, date range, full/half day + boundary, scope,
      substitution day, list/edit/delete in Settings → Academic Calendar
- [x] Legacy `/holidays` clients keep working (`id`/`date`/`name` still present; extra fields
      are additive)
- [x] Tests: range resolution, half-day window gating, authority scope rejection,
      overlapping declarations, tenant isolation, invalid declarations (50 kernel tests;
      full backend suite green; admin panel `tsc -b` clean)

### Known issues still to resolve (from the 2026-11-25 audit)

- [ ] No writer stamps `term_id` on sections/enrollments/sessions/faculty_allocations —
      `validate_time_model.py` fails after any new insert
- [ ] `timetable_assignment_service.py` still uses 0=Mon weekdays and hardcoded +05:30
- [ ] Session entry points (faculty / board / WebSocket) still use legacy
      `_is_slot_current()` instead of `SessionWindowResolver`
- [ ] `slot_definitions` remains the timetable authority; `period_grids`/`periods`/
      `time_patterns` have no readers and admin slot edits cause mirror drift
- [ ] No `timetable_versions` / `timetable_entries`, so a mid-term change cannot be
      resolved by effective date; no `tenant/bootstrap` / `me/context` / `me/schedule` /
      `boards/{id}/context` projections
- [ ] No RLS policies on `academic_terms`, `calendar_days`, `period_grids`, `periods`,
      `time_patterns`
- [ ] `institutions.timezone` accepts any string; validate as IANA at write time
- [ ] Real 2026-27 term dates + holiday calendar still needed from MRCET
      (`academic_terms.source='convention'` is a labelled default, not school data)

### C3. Core Calendar Engine (added 2026-11-25)

The calendar is now a day-state engine, not only a holiday screen. One canonical
declaration table with a category registry; exams, academic plans and events
share the same timeline.

- [x] Category registry (`app/core/timekernel/registry.py`): `holiday`, `working`,
      `exam`, `academic_plan`, `event` with teaching impact, module owner,
      authority roles and typed Pydantic payloads (extra keys rejected)
- [x] Migration `0085_calendar_declarations`: canonical tenant-scoped table
      (`category_code`, range, scope, half-day, follows_day, status/version,
      authority, typed `payload`); legacy `calendar_days` rows backfilled
- [x] `CalendarEngine.resolve_day()` → `DayProfile`: one teaching state plus all
      declarations; impact precedence `restore > restrict > suppress > informational`;
      exam suppresses regular teaching; plans are informational; multi-category
      coexistence supported. Old `CalendarResolver` delegates for compatibility
- [x] Exam category: exam name, series, session, syllabus, seating window;
      authority = `principal` / `exam_cell`. **Admin has full view access** but
      is view-only for exam edits (UI lock + backend 403)
- [x] Admin service/API: `category_code` + typed payload validation, per-category
      authority, overlap check within the same category, tenant scoping
- [x] Admin panel: declaration type step with five categories, dynamic exam/plan/
      event fields, category chips and view-only lock in the list
- [x] Tests: 63 kernel tests (exam suppression, coexistence, plan informational,
      working override, authority matrix, payload validation); full backend suite
      green; Ruff and `tsc -b` clean; migration applied locally (`0085` head)
- [x] End-to-end verified: principal-created exam declaration returns 201 with
      full typed payload and is visible via the list endpoint
- [x] Calendar UI: month grid with ‹ › arrows in the header, duplicate caption hidden,
      Sunday shown as the weekly holiday and Mon–Sat as working days; category filter
      chips; clean declaration table with category/authority/version columns
- [x] In-card day panel: clicking a day slides the calendar left and opens day properties
      (state, weekday, teaching window, working week, declarations) with category quick
      actions in the card itself; `GET /api/v2/admin/holidays/day?day=...` backs it
- [x] Multi-select mode: header Select/Done button; selecting days then Declare Holidays
      opens the 3-step wizard; GET day endpoint verified 200 on local dev
- [x] Day tasks/events (migration `0086`): tenant-scoped `calendar_day_tasks` with generic
      `task_type` (task/event/reminder/follow_up) and `status`; admin-only authoring,
      tenant-scoped API, included in the day profile; inline task editor in the day panel
- [x] Terminology: generic "calendar day declaration" / "day task" names throughout new
      code so future categories do not inherit holiday-specific wording
- [x] Month-grid legend and markers: red date = holiday/weekly off, green ring = today,
      filled green = selected, coloured dot = declaration category, teal dot = day task;
      `/day-tasks/markers` supplies task counts for the displayed month

### C4. Big-tech calendar principles (Apple / Google) — added 2026-11-25

Everything is an **item on a calendar**; a day's meaning is a projection. Adopt the
industry patterns instead of screen-specific rules:

- [x] `calendar_sources` table (migration `0087`): tenant-scoped source with `code`,
      `label`, `colour`, `module`, `authority_roles`, `visible_by_default`, `is_active`;
      seed the standard sources (holiday, working, exam, academic plan, event, day tasks)
- [x] Source colour/visibility admin API; toggling hides items but never deletes them
      (Google Calendar checkbox model)
- [x] Unified day agenda: declarations + day tasks in one chronological list with
      source chips, replacing two separate sections
- [x] Month-grid source filters (checkbox list) — filter markers and agenda by source
- [x] "Today" jump button in the calendar header, plus current-day highlight
- [x] Multi-day declarations render as a continuous range band across month cells
- [x] Source binding in the declaration wizard: choosing a category also selects its
      source; future sources are configuration, not new UI code
- [x] Preserve existing invariants: fail-closed engine, tenant scope, generic terminology

### C5. Inclusion Campus Operating Platform (ICOP) — deep audit (added 2026-11-25)

The calendar is the shared source of truth for the whole ecosystem: server, admin
panel, Web, faculty/student/parent apps, SmartBoard, BusUnit, Watchman, schedules,
timetables, attendance, exams and analytics. Every client must ask the server for
resolved day/schedule context; no client may compute its own truth.

- [x] Inventory **every** time/date/calendar/schedule/session/exam touchpoint in every
      repository with exact paths and severity (four parallel repo audits complete)
- [x] Classify each touchpoint: server-authoritative, client-computed, hardcoded,
      stale-cache risk, or missing integration
- [ ] Map client → server API contract (time, day profile, schedule, board context,
      exam sessions, notifications, transport schedules)
- [ ] Define the robust core engine contract that any application can consume
- [ ] Identify exam-day behaviour for SmartBoard: board asks server for context on
      26/27/28 Nov and must render the exam/session/slot the server resolved
- [ ] Prioritise integrations by risk and produce an implementation sequence

**Slice 1 — exam-day architecture (in progress)**
- [x] First-class `exam_sessions` table/model/service/API (migration `0088`): dated,
      timed, room-bound exam facts replace free-text payload as the exam authority
- [x] Admin authority = admin / principal / exam_cell; tenant-scoped CRUD; versioning
- [x] Day profile includes `exam_sessions` and exam items in the unified agenda
- [x] Scenario tests: board resolution by room+date+time, tenant isolation, status,
      authority, day-profile integration
- [ ] Build `boards/{id}/context` endpoint resolving day profile + exam session
- [ ] SmartBoard exam screen and full-date refresh (stop computing current slot)
- [ ] Propagate exam projection to Faculty mobile and AdminPanel
- [ ] Scenario suite: 26/27/28 Nov, holiday, follows_day, half-day, version rollover

**Slice 1b — tenant-configurable scheduled actions (state B)**
- [x] `calendar_actions` table/model/API (migration `0089`) with time / calendar_event /
      threshold triggers, typed payload registry and module gating
- [x] Result release at 00:00 / 12:00, SmartBoard exam context, inventory reorder,
      audit task and notifications expressible as tenant configuration
- [x] Idempotent dispatch gate: once per tenant/action/local date
- [x] Scenario tests: precise triggers, disabled actions, module gating, tenant isolation,
      payload validation, authority
- [x] Architecture document `docs/architecture/ICOP_TIMELINE.md`
- [x] Admin UI visibility: Exam Sessions page (date-scoped CRUD) and Scheduled Actions page
      (registry-driven forms, due-action panel), both in the main navigation
- [x] Day-profile agenda renders exam-session details (series/session/syllabus/room) and
      links exam items to the Exam Sessions page

**Slice 1c — unified planning core (start)**
- [x] Backend planning module `app/modules/planning` + `app/services/planning/grid_service.py`
      mirrors the timetable blueprint layer using canonical `period_grids`/`periods`
- [x] Tenant-scoped grid/period CRUD API with admin authority and scenario tests
- [x] Admin UI "Planning Grids" page: grid list + period table, minimal cells, dialogs,
      added to main navigation
- [ ] Weekly planning matrix (day × period) like the Timetable screen
- [ ] Date-specific planning overrides (like `timetable_overrides`)
- [ ] Published planning versions with `effective_from`
- [ ] Unified resolver that replaces `CalendarEngine` + `TimetableService` read paths

### C6. Domain completeness & institution adaptivity (added 2026-11-28)

Source audit: official MRCET artifacts in `untitled folder` — 15 unique PDFs,
1 unique section timetable workbook, 2 unique support spreadsheets and 16 unique
WhatsApp images. They show a real academic operating matrix: academic year,
semester, regulation (R18/R20/R22/R24/R25), admitted batch (2019–2024),
program/branch, section A–E, FN/AN exam windows, fee slabs, substitute subjects,
holidays, mid/regular/supplementary/honors exams and separate jury/student data.

**Decision:** a K-12 school, a BA degree college and a B.Tech college are not
separate products. They are configurations of one engine. The archetype selects
defaults for curriculum, enrollment policy, progression and attendance scope;
it never selects a code path.

Migration note: the ICOP migrations originally used `0054`–`0062`, which collided
with the notification-receipts/workflow line from the second computer. They are
now `0084`–`0091`, chained from incoming `0083_groups_and_api_tokens`. The
combined graph has one head, `0091_authority_documents`.

- [ ] Define canonical academic context key:
      `tenant_id + term_id + program_id + regulation_id + batch_id + section_id + group_id`;
      every timeline item, exam session, timetable entry, attendance session,
      projection and report carries it
- [x] Add `admission_batches` (2019, 2020, 2021, 2022, 2023, 2024 …) as a real
      entity; link sections and exam eligibility to it (migration `0090`)
- [x] Add `term_scheme` (`annual` / `semester`) to `academic_terms`; stop deriving
      semester from a student's batch year (backlog = current-term offering)
- [x] Add first-class `exam_series`: term, regulation, program, exam kind
      (`mid` / `regular` / `supplementary` / `honors`), eligible batches, exam
      window, fee window, hall-ticket rule, result release time, status, version,
      source notice (migration `0090`, service + admin API)
- [x] Link `exam_sessions` to `exam_series_id`, real `section_id`, room and
      FN/AN session window; `course_offering_id` lands with Phase 4 offerings
- [x] Add `authority_documents`: official notice file hash, source, declared date,
      published version, `supersedes` link; corrections create a new version
      (migration `0091`, service + admin API)
- [x] Add pre-publish clash detection for exam sessions: room and section/time
      overlaps block validation and publication; failed checks leave the notice
      in `received` state (no silent overwrites)
- [ ] Model exam fee windows and late-fee slabs as typed `calendar_actions` tied
      to an exam series and eligible batches; do not hardcode MRCET dates
- [ ] Model substitute-subject notices as dated overrides linked to a published
      timetable/exam version, with faculty/room/slot and an audit trail
- [ ] Treat jury panels, event teams and student Aadhaar/email/mobile lists as
      module-owned data; never put PII into timeline projections or board payloads
- [ ] Add `institution_profiles` / typed `institution_settings` for archetype,
      curriculum model, enrollment policy, progression rule, attendance scope and
      student-device policy; platform defaults + tenant override, no per-tenant code

### C6b. Report & clock correctness

- [x] Add `ReportContextResolver` returning one contract:
      `tenant_id`, `timezone`, `term_id`, `academic_year`, `semester`,
      `local_date_range`, `utc_range`, `version_ids`, `server_now`, `as_of`
- [ ] Route every report (attendance, HOD, principal, faculty, result/marks and
      exports) through `ReportContextResolver`; delete local today/week/term
      calculations from report code
- [ ] Reports must state the exact term and version they used; two reports for the
      same tenant/date must agree
- [x] Unify server clock contract: `/api/v1/time` and `/board/time` now return
      `server_time`, `epoch_ms`, `timestamp_ms`, `server_time_ms`, `timezone`
      and `server_now` from one helper; the Faculty/Student app field mismatch
      is fixed on the server side (client cutover still pending below)
- [ ] Every client derives `now = device_ms + server_offset_ms`; resync on boot,
      app resume, local day boundary and T-3; fail closed if drift > 3s or offset
      is unknown
- [x] Build `GET /api/v1/boards/{board_id}/context` with server-resolved
      day state, `now.period`, `next`, active exam session, term, clock payload
      and ETag; SmartBoard renders only this payload
- [ ] Cut SmartBoard, Faculty, Student and Parent apps over to the context API;
      stop board/day computation from weekday-only caches
- [x] Add scenario suite: 26/27/28 Nov exams, holiday, `follows_day`, half-day,
      00:00/12:00 result release, version rollover and two tenants/timezones
      (`tests/time_kernel/test_icop_scenarios.py`). K-12/BA/B.Tech archetype
      projections remain pending on `institution_profiles`/settings.

**Acceptance:** a report, a board and a student projection generated for the same
tenant/date/time must agree on term, day state, exam session, timetable version
and server time. If any client cannot prove it has fresh server context, it shows
no truth rather than a guessed one.

**Audit findings (P0 — ecosystem truth broken/absent)**
- `time_sync_service.dart` in Faculty/Student apps reads `timestamp`/`server_time_ms`;
  server `/api/v1/time` returns `server_time`/`epoch_ms` → sync never succeeds; both apps
  run on device clocks.
- Faculty mobile repository fabricates attendance history (July→June, Mon–Sat, random
  P/A) and presents it as server data (`students_repository.dart:419-579`).
- No public day/context API: `GET /api/v2/admin/holidays/day` is admin-gated; SmartBoard,
  faculty/student/parent cannot call it. `me/context`, `me/schedule`,
  `boards/{id}/context`, `tenant/bootstrap` are documented but unbuilt.
- SmartBoard has no exam screen and no dated context call; it computes "current period"
  from a weekly weekday-only cache. Day-change detection keys on `weekday`, so 19 Nov and
  26 Nov (both Thursday) are indistinguishable. On 26/27/28 Nov it will show the regular
  Thursday/Friday/Saturday grid, not the exam.
- Exam truth is a free-text payload (`exam_name`, `series`, `session`, seating window)
  with no dated exam-session/seating entity; a full exam module exists only on an unmerged
  branch (`34299654`). Decide one authority before shipping.
- AdminPanel Faculty Dashboard, Start-Session, Reports and Student Attendance Calendar
  compute today/current/working-day/exam on the client; five copies of hardcoded
  09:30–15:50 period grid; Sunday-off/09:30 cutoff duplicated in Reports/FacultyReports
  and absent in HOD reports.
- Parent app is a transport prototype: no attendance/timetable/exam integration, no API
  calls, hardcoded +05:30.
- Web portals are static demos with hardcoded schedules that contradict product claims.
- BusUnit firmware is a skeleton; Watchman app has no source on any branch.

**Audit findings (P1 — high risk)**
- Kernel `SessionWindowResolver` and `TermResolver` have zero production callers;
  `_is_slot_current()` remains the live authority and still fails open when slot times
  are missing.
- ISO 1–7 vs 0=Mon weekday contracts conflict in `timetable_assignment_service.py`,
  `schedule_service.py`, media push, reports, mobile engines and server schema — one
  timetable value interpreted two ways.
- UTC/IST literals remain in dashboards, HOD/Principal services, media push, WhatsApp,
  timetable fallbacks and hydration schemas; a non-IST tenant would be wrong.
- Scope chain (section/program/department/campus) is never passed to `CalendarEngine`.
- `calendar_days` legacy table/validator still exists beside `calendar_declarations`.
- `institutions.timezone` is written without IANA validation; `SessionPolicy` is unwired.
- Stale validators/docs still assert the old time model; notification `scheduled_at`
  is stored but never dispatched.

**Correct today (keep and extend)**
- Tenant-local clock/units, UTC instants, ISO weekdays; fail-closed calendar engine;
  per-tenant calendar declaration CRUD/sources/day tasks; day profile + unified agenda;
  period alerts and attendance export using the kernel; session IDs on local date;
  report date→UTC range helper; board clock sync via `/board/time`.

### H. Ordered execution

1. A (clock/units) + C (calendar) + B (term resolver) — pure kernel + unit tests
2. Wire kernel into session validation, expiry, alerts and exports
3. D (grid cutover) + E (session schema) with a local migration
4. F (versions + context API)
5. Confirm real dates/holidays with MRCET; flip `source` → `confirmed`; production cut-over is a
   separate, approved step

---

## P0 — Institution operating model

Design contract: [`docs/architecture/INSTITUTION_MODEL.md`](docs/architecture/INSTITUTION_MODEL.md).
An institution is a configuration graph (identity → structure → time → delivery → policy), not a
row. Clients receive resolved, role-scoped projections of that graph.

- [ ] Confirm the seven MRCET assumptions (`INSTITUTION_MODEL.md` §12): campuses, shifts,
      departmental grids, lab/elective usage, timetable ownership, section stability, term dates
- [x] **Phase 1 — time (done, `0048_academic_terms_calendar`):** `academic_terms` +
      `calendar_days` (kind, `follows_day`, scope — renamed from `institution_holidays`);
      `term_id` linked on `sections` / `enrollments` / `attendance_sessions` /
      `faculty_allocations` (15 / 10,865 / 3,732 / 149 rows, zero unlinked); 2026-27 I-Sem
      seeded with `source='convention'` (Jul 1–Dec 31, flagged unconfirmed);
      all 16 hardcoded `Asia/Kolkata` call sites now go through `app/core/time.py`
      (tenant context timezone → `settings.TIMEZONE` fallback). Validate with
      `scripts/validate_time_model.py`.
- [ ] Confirm the real 2026-27 term dates with MRCET, then flip
      `academic_terms.source` → `confirmed` (dates are a labelled default, not school data)
- [ ] **Phase 2 — grids:** `period_grids` + `periods` scoped to institution/campus/department;
      backfill from `slot_definitions`; keep compatibility reads
- [ ] **Phase 3 — versions:** `timetable_versions` + `timetable_entries`; dual-write
      `timetable_slots`; publish version 1; add `timetable_version` to `attendance_sessions`
- [ ] **Phase 4 — delivery:** `course_offerings`, `offering_faculty`, `student_groups` and
      group membership; point enrollments and entries at offerings
- [ ] **Phase 5 — context API:** `tenant/bootstrap`, `me/context`, `me/schedule`,
      `boards/{id}/context`; every payload carries `tenant_id`, `term_id`, `timetable_version`
- [ ] **Phase 6 — policy:** typed `institution_settings` (schema + default + override) and the
      capability registry; modules read from `institution_modules`
- [ ] Add the onboarding archetypes (`k12_school`, `engineering_college`, `university`,
      `coaching_center`) as seed presets, plus tenant clone and config export/import
- [ ] Add the "first day" smoke test: resolve a faculty, student and board projection for a new
      tenant and refuse to mark it ready if any is empty

### Academic archetypes — one engine, one switch

`INSTITUTION_MODEL.md` §8. School and college differ only in **curriculum + enrollment policy +
progression rule**; the timetable and attendance engines are shared.

- [ ] Add `curriculum_items` — `regulation_id`, `term_no`, `course_code`, `category`
      (core/elective/lab), `credits`, `weekly_hours`, `enrollment_policy`
      (`cohort_auto` / `student_choice` / `prerequisite` / `opt_in`), `prerequisites`
- [ ] Add `course_offerings` — `(term_id, course_code, section_id | pool_id, coordinator_id,
      capacity, kind)`; timetable entries, enrollments and attendance sessions all reference it
- [ ] Add `progression_rules` + `student_term_progress` — `annual_grade` for K-12,
      `credit_based` (credits registered/earned, CGPA, backlogs, promoted/detained) for higher ed
- [ ] Elective registration service — selection window, capacity + waitlist, prerequisite check,
      **timetable-clash rejection**, rollback on failure
- [ ] Make `attendance_scope` (`daily` / `period` / `session`) and `roster_source`
      (`section` / `offering`) explicit; snapshot the roster into the session at start
- [ ] Remove the "batch year decides the semester" assumption: a semester-5 backlog registers as a
      current-term offering and appears in the same projection
- [ ] Add `scripts/validate_tenant.py` — runs the 12 invariants (`INSTITUTION_MODEL.md` §8.10)
- [ ] Add the `k12_demo` + `btech_demo` acceptance suite (`§8.11`) to CI; a tenant is not ready
      until its archetype passes

## P0 — Tenant scope of existing tables (I1)

### 1. Tenant-scope the core academic chain

DONE (0047, expand-contract): 28 tables carry `institution_id` + FK +
index, backfilled from the parent chain, zero NULLs on the consolidated
DB (`scripts/validate_tenant_scope.py`). Columns stay nullable until the
0049 NOT NULL follow-up — device-context writers (bus auto-provision, board
heartbeats) must stamp first. `configs` / `feature_flags` are global
single-row tables pending the tenant-settings move (§3); `attendance_summary_staging`
does not exist as a table.

- [x] `programs` — add `institution_id`, backfill from `departments`
- [x] `sections` — add `institution_id`, backfill via `programs → departments`
- [x] `enrollments` — add `institution_id`, backfill via `student → section`
- [x] `student_profiles` — add `institution_id`, backfill via `users`
- [x] `faculty_profiles` + `faculty_pins` — add `institution_id`, backfill via `users`
- [x] `attendance_records` — add `institution_id`, backfill via `attendance_sessions`
- [x] `attendance_summary` — add `institution_id`
- [x] `timetable_slots` + `timetable_overrides` — add `institution_id`
- [x] `board_profiles` / `board_heartbeats` / `board_drift_logs` / `board_update_logs` — add `institution_id`
- [x] `devices` + `stored_notifications` — add `institution_id`; `configs` / `feature_flags` pending settings move
- [x] `bus_devices`, `bus_trips`, `bus_boardings`, `bus_positions`, `bus_tap_events` — add `institution_id`
- [x] `media_push_sessions`, `subject_syllabi`, `syllabus_units`, `lab_experiments`, `subject_textbooks`, `course_outcomes`, `topic_completions` — add `institution_id`
- [ ] 0049 follow-up: creation-site audit → `NOT NULL` + composite indexes on hot paths

**Acceptance (0047):** every row has a non-NULL `institution_id` (validated);
no cross-tenant FK path; a query for tenant A cannot return tenant B rows even without RLS.

### 2. Entitlements as data

- [x] Create `institution_modules` (activation only; disable does not delete data)
- [x] Module and plan registry in `app.core.tenancy.entitlements`
      (Campus Core / Smart Campus / Campus Enterprise; examinations and watchman reserved)
- [x] Reject activation when `requires` is missing or the module is not shipping
- [x] Seed `mrcet` with the surfaces the monolith already exposes. This is a record of
      current behaviour, not a signed commercial plan
- [ ] Attach `assert_module` at `include_router` once the request carries a module set.
      Attaching it now would 403 the API, because nothing fills that set yet

### 3. Tenant-scoped settings

- [ ] Move branding/contact/address/logo out of the single global `configs.settings` row
- [ ] Add tenant settings (timezone, locale, attendance radius, session timeout, thresholds)
- [ ] Make `feature_flags` per tenant; keep platform defaults as fallback
- [ ] Delete `institutions.domain` once all callers read `institution_domains`

### 4. Academic calendar and terms

DONE (0048, expand-contract): `academic_terms` created and seeded from the
observed vocabulary (`2026-27 / I-Sem`, `source='convention'`), `term_id`
added + linked on all four tables, `institution_holidays` renamed to
`calendar_days` with `kind` / `follows_day` / scope columns.
`scripts/validate_time_model.py` gates it.

- [x] Create `academic_terms (institution_id, academic_year, semester, starts_on, ends_on)`
- [x] Link `sections`, `enrollments`, `attendance_sessions`, `faculty_allocations` to a term ID
- [x] Normalise `faculty_allocations.semester` (integer `1`) into the term vocabulary
      (mapped `1 → I-Sem`, `2 → II-Sem` during the link; the column type still differs —
      decide in Phase 4 whether the column becomes text or the term is the only vocabulary)
- [ ] Confirm real term dates → `academic_terms.source = 'confirmed'`
- [ ] Add `sections.year_of_study` instead of relying on the section-name digit
- [ ] Seed `calendar_days` from the real 2026-27 MRCET calendar (kind `holiday`)

---

## P1 — RLS and runtime role

> Done on 2026-11-11 and **proven against a real PostgreSQL 16.2**. The policy
> body, `FORCE`, the `ENABLE`, the runtime role and its grants are all in
> migration `0066_rls_tenant_policies`, and `scripts/rehearse_rls_cutover.py`
> applies it and proves the isolation from the runtime role's side. What
> remains is the **production** cutover, which is a deliberate act.

- [x] Rewrite migration `0037` policies: replace boolean gates on unset
      `app.current_user_role` with real `institution_id = current_setting('app.current_institution_id')`
      — done in `0066_rls_tenant_policies`
- [x] Enable row-level security on every tenant table — `ALTER TABLE … ENABLE
      ROW LEVEL SECURITY`. This step is the one `CREATE POLICY` does **not** do,
      and its absence made the whole policy decorative.
- [x] Enable `FORCE ROW LEVEL SECURITY` on every tenant table — so the table
      owner is subject to it too
- [x] Switch the API runtime role from `intelliattend_owner` to `intelliattend_app`
      — the role is created by the migration, with `NOBYPASSRLS`, and the grants
      are part of the migration too
- [x] Test: app role sees exactly MRCET rows; cannot `CREATE` / `ALTER`; cross-tenant read → 0 rows
      — `tests/tenancy/test_tenant_leak.py`, run against a real PostgreSQL
- [x] Add an RLS regression test to the suite — and to CI, against a real
      `postgres:16` service (`rls-cutover` job)
- [ ] **Run the rehearsal against the production database** in a maintenance
      window, then point the application at the runtime role. This is the last
      step of the cutover, and the only one that cannot be rehearsed.

**Note on the order:** `0066` must be applied **before** the application stops
connecting as the owner. Until then the old `role_scoped_access` login gate is
live, and the application deliberately leaves `app.current_user_role` unset so
that gate stays closed — see `backend/app/core/tenant_session.py`.

---

## P1 — Production cut-over

Do not start without a deploy window and approval.

Completed 2026-11-29 (data correction in the existing production DB):
- [x] Fresh backup before writes: `/root/db-backups/pre_tenant_consolidation_20261129_073855.sql.gz`
- [x] Tenant consolidation: `mrcet_001` → `mrcet`; 21 inert test tenants deleted; one institution row remains.
- [x] All tenant-owned rows moved to `mrcet`; cross-tenant user/session records = 0.
- [x] Hydration/version caches cleared.
- [x] Academic metadata repair executed: enrollment years, program/department links, session terms, course regulations, timetable grid links and room floors all corrected.
- [x] `attendance_core` and other modules are enabled for `mrcet`; the faculty dashboard root cause (`MODULE_NOT_ENABLED` for `mrcet_001`) is removed.
- [x] Production Alembic upgraded `0065_discipline_messaging` → `0091_authority_documents` (backup: `/root/db-backups/pre_alembic_upgrade_20261129_083108.sql.gz`); this added `users.permission_revoked_at`, which `/auth/status` required.
- [x] Production container patched for tenant-context bootstrap in `/auth/status`, WebSocket Firebase auth and `authorize()`; verified `auth_status=active`, `role=faculty`, WS connection with the user's token, and `GET /api/v2/admin/students` returning 200 with real rows. The code fix is committed on `fix/production-tenant-consolidation` (`da4f2adf`, `fe7ea5f7`) and is not in `school-main` yet.

Still pending for the formal cut-over:
- [ ] Database/role rename as documented below, if that step is still required.
- [ ] Full production promotion of the ICOP kernel through `school-main`.

- [ ] Stop the API container
- [ ] Rename production DB `intelliattend_school` → `intelliattend_prod`
- [ ] Drop the stray empty `intelliattend` database
- [ ] Rename production role `intelliattend` → `intelliattend_owner`
- [ ] Create `intelliattend_app` / `readonly` / `backup` with the same grants as local
- [ ] Update `.env` / compose to the new DB and role names
- [ ] Run `backend/scripts/consolidate_tenant.py --execute --allow-non-dev` in the window
- [ ] Run `backend/scripts/repair_academic_metadata.py --execute --allow-non-dev`
- [ ] `alembic upgrade head` as owner; verify one institution and 1,045 live students
- [ ] Restart and check `/api/v1/health/db` + a board heartbeat

---

## P2 — Identity and naming cleanups

- [ ] Migrate `institutions.id` from `mrcet` to an opaque immutable ID (ULID/UUID) with a
      mapping table; keep `slug` for DNS and `name` for display
- [ ] Delete `SERVER_PUBLIC_URL`; keep only `PUBLIC_BASE_URL`
- [ ] Delete `spatial-auth-backend` / `titan-*` names; use `intelliattend-api` only
- [ ] Replace the `Caddyfile` single-vhost with wildcard TLS + tenant-domain lookup
- [ ] Remove `mrcet_001` fallbacks in `admin_config.py` and stale seeds in
      `seed_r22_curriculum.py`
- [ ] Delete the owner-only runtime connection string from local `.env` after Phase 3

---

## Needs real source data (cannot be invented)

- [ ] 2026-27 MRCET holiday calendar → `calendar_days` (currently 0 rows; table renamed in 0048)
- [ ] Coordinates for 11 of 20 rooms (all rooms have capacity 60, but sections run 64–72)
- [ ] DOB, gender, personal email and parent details for 708 of 1,045 live students
- [ ] Correct capacity / section size decision (capacity 60 vs 72 students in 4A)
- [ ] Real reason for 10 timetable slots that do not match the period grid
- [ ] `notification_preferences` and `whatsapp_group_mappings` defaults (currently 0 rows)
- [ ] Decide whether `attendance_audit`, `attendance_decisions`, `audit_logs` and
      `security_events` should be populated, or are intentionally unused

---

## P0 — Tenant isolation hardening (found 2026-11-11, code audit)

**Why this is P0.** The architecture is right, but the enforcement is not
finished. An audit of `backend/app` (see `backend/scripts/audit_tenant_isolation.py`)
found **760 reads that bypass the tenant filter**, and the row-level-security
backstop is both **wrong** and **not armed**. Today the application layer is
the only boundary.

**Measured baseline (2026-11-11, `school-dev`, before this pass):**

| Measure | Count |
|---|---|
| Tenant-owned models carrying `institution_id` | 106 / 106 (correct) |
| Unscoped `select()` on a tenant-owned model | **696** |
| Primary-key fetch (`session.get(Model, pk)`) bypassing every filter | **50** |
| Raw SQL naming a tenant-owned table | **14** |

**After this pass (2026-11-13):**

| Measure | Count | Note |
|---|---|---|
| Unscoped `select()` on a tenant-owned model | **0** | was 696. Every read is `scope_select(...)`. |
| Primary-key fetch bypassing every filter | **0** | was 50. The platform console's 4 deliberate cross-tenant reads are exempt by name. |
| Raw SQL naming a tenant-owned table | **0** | was 14. Four were genuinely unscoped and are fixed. |
| RLS policy in force | **none** (listener commented out at `main.py:73`) | replaced by migration `0066`; still needs to be armed |
| RLS policy body | **a login gate, not a tenant filter** | replaced by a real tenant filter |

The application layer no longer depends on the backstop. It is a second
line of defence rather than the only one.

Two kinds of path run before a campus is known, and both are now *named*
rather than accidental:

* **device authentication** — a board proves itself with a globally unique
  id and the campus is read *from* the row it fetches. Those queries use
  `scope_select(..., allow_no_campus=True)`: they filter by campus whenever
  a campus IS on the stack, and pass through only when there is none.
* **request-path services** — the services behind `authorize()` now require
  a campus, so the tests that call them directly set one, which is what the
  request does.

The audit itself was wrong in two ways, and both are fixed: it compared the
selected *columns* against the `scope_select` arguments (so
`scope_select(select(User.id, User.name), User)` was still reported), and
it reported raw SQL fragments individually (so one scoped statement with
three fragments was three findings). It now finds scoped selects
structurally and looks at the whole statement.

### The dangerous part

Migration `0037` creates this policy on 31 tables:

```sql
CREATE POLICY role_scoped_access ON <table> FOR ALL
USING (current_setting('app.current_user_role', true) != '')
```

That reads *"if you are logged in, you may see every row."* It is **not**
tenant isolation. It is not armed today, so it is inert — but if anyone
arms it, it **permits** cross-tenant reads rather than blocking them. A trap
for the next person. It must be replaced, not merely enabled.

### The work

- [x] **Audit script** — `backend/scripts/audit_tenant_isolation.py` finds unscoped
      reads, PK fetches and raw SQL on tenant tables. Now recognises a fetch that is
      already wrapped in `guard_fetch_or_none`, and refuses to silently skip a file
      it cannot parse (a file it cannot read is a file it cannot vouch for).
- [x] **Set the tenant variable on every transaction, not one path.**
      `get_session()` set `SET LOCAL app.current_institution_id`, but the other
      **696** sites build their own session through `get_session_factory()` and
      never set it. Moved into an `after_begin` session hook
      (`app/core/tenant_session.py`) so it cannot be forgotten, whatever path the
      code takes. Sets `app.current_institution_id`, `app.current_user_role` and
      `app.current_platform`.
- [x] **Replace the RLS policy** (migration `0066_rls_tenant_policies`) with a real
      tenant filter `USING (platform OR institution_id = current_setting('app.current_institution_id', true))`,
      `FORCE`d, so the table owner is subject to it too. `current_setting(..., true)`
      returns NULL when unset, and `NULL = x` is not true — so **unset means invisible**.
      The tables are discovered dynamically (every table carrying `institution_id`),
      so a new tenant-owned table is covered without editing the migration.
- [x] **Runtime role is not the owner.** The API must run as `intelliattend_app`
      (`NOBYPASSRLS`, not the owner). The owner bypasses RLS by definition, so an
      owner connection makes the whole backstop decorative.
- [x] **Leak test** — a deliberate cross-tenant read must return **zero rows**, not an
      error. Proves the backstop actually blocks. The probe table is `departments`
      (it carries `institution_id` and has one FK); `institutions` is the tenant
      registry and carries no policy, so a test against it would prove nothing.
- [x] **Guard the 50 primary-key fetches.** `guard_fetch_or_none` already exists and
      is exactly the right tool; it was simply not used. A PK fetch bypasses every
      filter, so it is an IDOR surface whenever a caller can supply an id.
      `guard_fetch_or_none` was also made safe for the two legitimate pass-throughs:
      *no tenant on the stack* (the caller is deriving the tenant **from** this row —
      device authentication) and *a platform-level context* (the platform console
      reads across tenants on purpose, and every such read is audited).
- [x] **Fix the cross-tenant joins.** `api/v1/board.py:961` builds the classroom
      roster by joining `User → Enrollment → StudentProfile` filtered only on
      `course_code` and `section_id`, with **no tenant filter**. Two tenants
      using `course_code="C1"` and `section_id="sec-a"` — likely with K-12
      naming — and one campus's board renders another campus's student names and
      roll numbers. Now filtered on `institution_id` on all three joined tables.
- [x] **Namespace the remaining Redis keys.** `timetable_cache_service.py:238`
      deleted an *un-namespaced* section key while the write was namespaced, so
      the delete missed. A second audit (`scripts/audit_redis_tenant_keys.py`)
      found the rest: `timetable:master`, `distinct:faculty_ids`,
      `distinct:section_ids`, `distinct:classroom_ids`, `timetable:{faculty_id}`,
      and the section-state key `session:state:{section_id}` — all of which embed
      a **campus-local** id, not a globally unique one.
- [x] **Namespace the session runtime state.** `session:{id}` is keyed by a globally
      unique id, but the id is **caller-supplied** on several routes — an IDOR
      surface. The hash now carries the owning `institution_id` and a read whose
      owner does not match the caller's campus reads as absent.
- [x] **Namespace the active-session set and the websocket section room.** The
      `active_sessions:ids` set was **global**: a scan for "the faculty's active
      session" walked every campus's sessions. The websocket section room was
      named after a section code (`section:CSE-3A`), which is only unique inside
      a campus — two campuses with the same code shared a room, so a timetable
      broadcast reached the other campus's students.
- [x] **Reset the tenant context after each request.** It was set by `authorize()`
      and never cleared, so it survived for the life of the task. Safe under
      ASGI's per-request task model, but a background task spawned inside a
      request inherits that tenant's context. Now cleared by middleware after
      every request.
- [x] **Bind the tenant on a websocket.** A websocket authenticates in its body
      rather than through a FastAPI dependency, so nothing established a tenant
      context for it — and every namespaced key resolves its campus from that
      context. `bind_tenant_context()` now does it at connect time.
- [x] **CI gate** — `scripts/audit_tenant_isolation.py --check-baseline` runs in CI
      and fails the build when a **new** finding appears. It compares against
      `scripts/tenant_isolation_baseline.json`, so the hundreds of legacy sites do
      not block every commit while a new leak still does. Re-baseline deliberately
      with `--write-baseline`.

### Still open after this pass

- [ ] **Arm the RLS backstop.** The policy is written (`0066_rls_tenant_policies`)
      but the listener is still commented out at `main.py:73`. Arming it is a
      deliberate act with a deliberate DB role change, so it needs the local dev
      database and a rehearsal - it cannot be done blind. The rehearsal script
      now exists; see `backend/docs/architecture/RLS_CUTOVER.md`.
- [x] Migrate the remaining unscoped `select()` calls to `scope_select` -
      **done, 696 -> 0**. Applied by `scripts/apply_scope_select.py`, which
      rewrites the exact source segment of each call and refuses to write a
      file that does not re-parse.
- [x] Migrate the remaining raw SQL (14 sites) to a scoped form - **done**.
      Four were genuinely unscoped: `timetable_cache_service` loaded *every*
      campus's timetable into every campus's cache, and the roster count read
      by section and course code, which are only unique inside a campus.
- [ ] Decide the fate of `institution_modules`, `institution_clients` and
      `role_capabilities`: they are tenant-scoped but read by the platform
      layer, so their isolation needs its own rule. They are exempt from the
      audit by name, with the reason recorded.
- [ ] Run the leak test against a real PostgreSQL. It needs `DATABASE_URL` pointing
      at a migrated database; it skips otherwise. **Done locally and in CI** -
      the `rls-cutover` job runs it against a `postgres:16` service, and the
      *whole* suite now runs there too.
- [ ] Add `scripts/audit_redis_tenant_keys.py` to CI. It currently reports but does
      not gate: the remaining 36 findings are keys built from globally unique ids
      (a board id, a session id) and are safe by construction, but the rule should
      be enforced rather than assumed.
- [ ] Second-campus dry run: run `scripts/onboarding_gate.py` against a real
      second tenant, then onboard it.
- [ ] The old global Redis keys (`active_sessions:ids`, `session:state:*`) expire
      on their own within the session TTL, but the namespaced replacements are
      written from now on. A deployment note should mention it.

### The rehearsal — `scripts/rehearse_rls_cutover.py`

One command that proves the cutover is safe, instead of a checklist:

```bash
python scripts/rehearse_rls_cutover.py \
  --dsn postgresql://postgres:postgres@localhost:5432/intelliattend_dev \
  --bootstrap-dev-schema --run-tests
```

It refuses a database that does not look like a development one (unless
`--allow-non-dev`), applies the migration, gives the runtime role its
attributes and its grants, and then **reads as the runtime role** — because
a superuser, and the table owner unless FORCE is set, bypasses row-level
security by definition. A probe run as the owner proves nothing.

It runs in CI (`rls-cutover` job, against a real `postgres:16` service) and
locally against any PostgreSQL.

**It has already earned its place.** Running it for the first time found
three defects that would have shipped:

| Defect | Consequence |
|---|---|
| `CREATE POLICY` does not switch row-level security on — only `ALTER TABLE … ENABLE ROW LEVEL SECURITY` does | the policy was **decorative**: every row of every campus still visible. The whole backstop was a no-op. |
| The runtime role was never granted privileges | the app would see nothing at all — "safe" only because broken |
| The leak test ran as the owner | it passed no matter what the policy said |

Two more were found by running the schema against a real database:

| Defect | Consequence |
|---|---|
| `report_definitions.code` was not unique, yet three tables carry a foreign key to it | a fresh database could not be created at all, and migration `0063` could not be applied to an empty one |
| The revision id `0065_discipline_messaging_integrations` was 38 characters | `alembic_version.version_num` is `varchar(32)` — the migration could never be stamped or applied. Renamed to `0065_discipline_messaging`. |

So the isolation is now **proven**, not asserted: 11 tests against a real
PostgreSQL 16.2, and a rehearsal that fails loudly if it is not true.


---

## Open decisions (`MULTITENANCY.md` §10)

- [ ] Board-only provisioning flow
- [ ] Admin-only attendance capture
- [ ] Commercial model / per-module pricing
- [ ] Design partner / tenant #2
- [ ] Transport timing
- [ ] Does `mrcet` stay pooled or become `dedicated`?
- [ ] Vanity domains sold individually or bundled

---

## Guardrails

- Never push directly to `school-main`; work goes `feature/*` → PR → `school-dev` → PR → `school-main`.
- Never call `delete_board(..., purge_firebase=True)` for cleanup — it bricks the device.
- Run Alembic against the local dev DB first; production is a deliberate manual step.
- These 6 commits are local and unpushed; confirm before opening a PR.
