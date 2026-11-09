# TODO — Multitenancy & Metadata

**Branch:** `feature/multitenancy-foundation`
**Scope:** local `intelliattend_dev` only. Production is untouched until the cut-over item below.
**Contract:** [`docs/architecture/MULTITENANCY.md`](docs/architecture/MULTITENANCY.md)
**Last updated:** 2026-11-09

This is the working checklist for making IntelliAttend a real multitenant school OS.
It tracks the metadata gaps found in the 2026-11-08 audit of the production-copy database.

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

- [ ] Rewrite migration `0037` policies: replace boolean gates on unset
      `app.current_user_role` with real `institution_id = current_setting('app.institution_id')`
- [ ] Enable `FORCE ROW LEVEL SECURITY` on every tenant table
- [ ] Switch the API runtime role from `intelliattend_owner` to `intelliattend_app`
- [ ] Test: app role sees exactly MRCET rows; cannot `CREATE` / `ALTER`; cross-tenant read → 0 rows
- [ ] Add an RLS regression test to CI

**Blocker:** with `intelliattend_app` today, 29 tables return 0 rows because the 0037 policies
gate on an unset setting. Owner access hides this. Hazard 17.

---

## P1 — Production cut-over

Do not start without a deploy window and approval.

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
