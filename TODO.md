# TODO — Multitenancy & Metadata

**Branch:** `feature/multitenancy-foundation`
**Scope:** local `intelliattend_dev` only. Production is untouched until the cut-over item below.
**Contract:** [`docs/architecture/MULTITENANCY.md`](docs/architecture/MULTITENANCY.md)
**Last updated:** 2026-11-11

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
