# Architecture context — read this first

**Scope:** architecture baseline for the multitenancy/time work (not a branch status).
**Status:** model notes below are a snapshot from 2026-11-09 and need re-verification against current `school-dev`; workflow rules now live in [`../DEVELOPER_WORKFLOW.md`](../DEVELOPER_WORKFLOW.md). **Last updated:** 2026-11-28 (docs only)
**Scope:** design and local changes only. Production is untouched until the cut-over in
[`MULTITENANCY.md`](./MULTITENANCY.md) Appendix B.5.

This is the entry point for anyone — human or agent — changing IntelliAttend. It summarises the
platform model, the rules that must not be broken, the vocabulary, and where the detailed
contracts live. Read this file, then the two contracts below, before touching models or routes.

---

## 1. What we are building

IntelliAttend is becoming a **multitenant school operating system**:

- one deployable, one pooled PostgreSQL database, shared schema
- every tenant row carries `institution_id`
- a tenant is a **K-12 school or a higher-education institution** (the MRCET pilot is an
  engineering college)
- schools buy **modules**, not deployments; configuration, not forks
- eight client surfaces: Faculty, Student, Parent, Admin, SmartBoard, BusUnit, Watchman, Web

Long-lived branches: `school-dev` (development) and `school-main` (production). Work goes
`feature/*` → PR → `school-dev` → validate → PR → `school-main`. Never push directly to
`school-main`.

---

## 2. The model in one page

An institution is **not a row**. The row is its identity. The institution is the aggregate root of
a configuration graph in five layers:

```
5  POLICY      modules · capabilities · typed settings · branding
4  DELIVERY    course offerings · faculty allocations · lab groups · rooms · boards
3  TIME        academic terms · calendar · period grids · timetable versions · overrides
2  STRUCTURE   campuses · departments · programs · regulations · batches · sections
1  IDENTITY    id · slug · domains · timezone · locale · status
```

Three concerns stay separate:

```
ISOLATION "whose data?"   institution_id
ENTITLEMENT "what bought?" module_code
VARIATION "how they run?"  typed config, resolved down a scope chain
```

**Inherit with override:** platform default → institution → campus → department → program →
section/group. The most specific value wins. That is how CSE can run 8 periods and MBA 6, or one
department can work Saturdays, without a code branch.

**School vs college is one engine, one switch.** Both use the same entities:

```
program → regulation → curriculum_item   (term, course, credits, enrollment_policy)
batch → section → student_group
academic_term
course_offering   (term + course + section/pool + coordinator + capacity + kind)
enrollment        (student ↔ offering)
```

- K-12: every `curriculum_item` is `cohort_auto` (the whole section is enrolled).
- B.Tech: core items are `cohort_auto`, electives are `student_choice` (capacity, prerequisites,
  timetable-clash checks).
- K-12 progresses by `annual_grade`; higher ed by `credit_based` with backlogs and lateral entry.
- K-12 attendance is daily/period on the section roster; higher ed is per session on the offering
  roster with a 75% threshold.

**Server-side resolution:** clients never join timetable tables. They call `tenant/bootstrap`,
`me/context`, `me/schedule`, `boards/{id}/context`. The server resolves term → calendar day →
time pattern → published timetable version → entries → overrides, then projects by role. Every
payload carries `tenant_id`, `term_id` and `timetable_version` so stale data can be discarded.

---

## 3. Non-negotiable rules

1. **No per-tenant code branches.** No `if institution_id == ...`, no per-school settings files.
2. **No client-side truth.** Clients render resolved projections; they do not compute timetables
   or attendance.
3. **Every change is a version.** A published timetable, a policy and a term are immutable;
   changes create a new version with `effective_from`.
4. **Time is tenant-local.** Use `institutions.timezone` through `app/core/time.py`
   (`current_timezone()` → `now()` / `today()`); the 16 formerly hardcoded `Asia/Kolkata`
   call sites are fixed. Never inline a timezone again.
5. **Cross-tenant reads return zero rows.** Missing tenant context fails closed; never fall back
   to a default institution.
6. **No free-form settings.** Every key has a schema, a default and a validator.
7. **Capabilities, not role names.** Gate on `attendance.mark`, not `role == "faculty"`.
8. **Never `delete_board(..., purge_firebase=True)` for cleanup** — it bricks the device
   (`AGENTS.md`).
9. **Run migrations on the local dev DB first.** Production is a deliberate manual step.
10. **The DB is `intelliattend_<env>`; roles are `owner / app / readonly / backup`.** The API must
    not run as the owner (see RLS blocker).

---

## 4. Vocabulary

| Term | Meaning |
|---|---|
| **Institution / tenant** | The customer. Owns all data; identified by an opaque id and a DNS slug |
| **Campus** | A physical site; owns rooms, local calendar |
| **Department** | Academic unit (AIML, CSE, ECE) |
| **Program** | Degree or grade (B.Tech CSE-AIML; Class 8) |
| **Regulation** | Curriculum version (R22, R24; board syllabus year) |
| **Curriculum item** | A course in a regulation/term with category, credits and enrollment policy |
| **Batch** | Admission/grade cohort (2023 batch; Class 5 2026) |
| **Section** | Stable division within a batch (A/B/C); not a term |
| **Student group** | Lab/tutorial batch inside a section |
| **Academic term** | 2026-27 I-Sem; Term 1; a date range |
| **Period grid** | A named daily time grid (8-period, 6-period, lab block) |
| **Period** | One row in a grid: number, label, start/end, kind |
| **Time pattern** | Working week + default grid, scoped (campus/department/program) |
| **Course offering** | A course actually taught in a term to a section/pool |
| **Enrollment** | Student ↔ offering; the source of a student's timetable |
| **Timetable version** | Published, immutable schedule for a term with an effective range |
| **Timetable entry** | One scheduled period: version, day, period, offering, section/group, faculty, room |
| **Calendar day** | A date's kind (holiday/working/exam/event) and optional `follows_day` |
| **Module** | A purchasable product surface (`attendance_core`, `smartboard`, `transport`) |
| **Capability** | A fine-grained permission exposed in context (`attendance.mark`) |

### 4.1 Strict vocabulary (approved 2026-12-02)

One word per concept. Never use a word from SKOOL4U's vocabulary for one of
ours. The tenant remains **Institution** — this name is settled and must not
be renamed.

| Term | Means | Never |
|---|---|---|
| **Institution** | The tenant/customer: the legal school or college. `institutions.id`, `institution_id` everywhere, RLS discriminator. | Call it organization, org, or tenant_id in code |
| **Campus** | A physical site owned by an institution. A real `campuses` row; every `campus_id` is a FK. | Store it as a bare string |
| **Department** | An academic unit within an institution (CSE, Commerce). | Model it twice as a generic tree node |
| **Program** | A degree or grade (B.Tech CSE, Class 8). | Encode it in a role title string |
| **Batch** | An intake cohort (`admission_batches`). | Assume the year in a roll number decides the semester |
| **Section** | A stable division within a batch (A/B/C). | Treat it as a one-year record (`academic_year` on a section is legacy) |
| **ScopeNode** | An internal authority binding point linking to a real campus/department/program/section via typed FK. Never a school-facing entity. | Call it OrgUnit, or give it an untyped `resource_type`/`resource_id` pair |
| **Organization / Org** | Only when describing SKOOL4U artifacts (`OrgId`, `orgnization_IPAddress`). | Use it in our tables, classes, columns or docs for our own concepts |

The authority tree was renamed `OrgUnit` → `ScopeNode` and `OrgAssignment` →
`ScopeAssignment` (migration `0094_scope_nodes`) precisely because "Org" meant
tenant on their side and node on ours. Do not reintroduce it.

---

## 5. Contracts

| Document | What it decides |
|---|---|
| [`MULTITENANCY.md`](./MULTITENANCY.md) | Isolation, entitlements, identity, RLS, addressing, naming, cut-over |
| [`INSTITUTION_MODEL.md`](./INSTITUTION_MODEL.md) | What an institution is; structure, time, delivery, policy, context API, school-vs-college, invariants |
| [`MULTITENANCY_ROUTE_INVENTORY.md`](./MULTITENANCY_ROUTE_INVENTORY.md) | 288 operations and which are unguarded |
| [`../../TODO.md`](../../TODO.md) | Ordered work, owners, acceptance gates |
| [`../technical/timetable-normalization.md`](../technical/timetable-normalization.md) | Historical slot-grid note (Mongo-era wording; superseded by the model doc) |

---

## 6. Current state (2026-11-09)

Done on this branch:

- tenant contract, route inventory, D8 addressing, D9 naming
- local DB `intelliattend_dev`, four roles, tenant consolidation to one `mrcet`
- `institutions.slug / timezone / isolation_mode`, `institution_domains`
- deterministic academic metadata repair
- transport branch merged so `alembic upgrade head` has one target
- commercial catalog in code: three plans, twelve modules, two reserved
  (`app.core.tenancy.entitlements`). `institution_modules` stores activation only.
- **Enforcement choke point (committed):** `TenantContext` + `TenantRepository`
  + route manifest live in `app/core/tenancy/`. Both auth paths
  (`authorization.authorize()`, `api/deps.get_authenticated_user()`) resolve and
  fail closed (D7). Heuristics deleted: email-domain guess, roll-number fallback,
  `DEFAULT_INSTITUTION`, `mrcet_001` fallback. `tests/tenancy/` proves it (28 tests).
- **Schema completion (committed):** migration `0047` adds `institution_id` + FK +
  index to 28 tables (core academic chain, `bus_*` ×5, `media_push_sessions`,
  syllabus ×6, board ×4). Backfill verified: **zero NULLs** on the local DB
  (`scripts/validate_tenant_scope.py`). Columns are nullable by design until 0049.
- **Time model (committed):** migration `0048` creates `academic_terms` + renames
  `institution_holidays` → `calendar_days` (kind / `follows_day` / scope), links
  `term_id` onto the four term-bearing tables (zero unlinked), and seeds
  2026-27 I-Sem with `source='convention'`. All "now"/"today" call sites go through
  `app/core/time.py` — tenant timezone, then `settings.TIMEZONE`. Gate:
  `scripts/validate_time_model.py`.
  **Correction (2026-11-25):** the schema landed but runtime consumers largely did not —
  `academic_terms` / `calendar_days` / `period_grids` were read by migrations and validators
  only. The execution kernel now lives in `app/core/timekernel/` (tenant clock, term,
  calendar, pattern and session-window resolvers); period alerts, session freshness/expiry,
  session IDs and attendance exports consume it. Remaining work is in `TODO.md` under
  "Time & Calendar kernel".

Still open, in order:

1. confirm the MRCET assumptions (`INSTITUTION_MODEL.md` §12) — shape decisions
   that must land before Phase 2–4 tables are modelled; then confirm the real
   term dates (`academic_terms.source` → `confirmed`)
2. **0049 NOT NULL sweep** — after bus auto-provision / board heartbeats stamp
   their tenant through device-context paths; plus composite indexes on hot paths
3. period grids scoped by department (Phase 2)
4. versioned timetable + offerings + groups (Phases 3–4)
5. context API + client contract (Phase 5): `tenant/bootstrap`, `me/context`,
   `me/schedule`, `boards/{id}/context`
6. wire `require_module` at `include_router` (I6) + capabilities + typed settings (Phase 6)
7. RLS backstop (I1 Phase 3) — rewrite `0037` policies, FORCE, switch to `intelliattend_app`
8. production cut-over

---

## 7. Business needs this foundation must serve

The architecture exists to make these decisions once, cleanly, so every
future tenant and add-on is configuration — never a fork:

- **Three sellable tiers, defined once:** Campus Core (`attendance_core` +
  `admin_console`), Smart Campus (+ `smartboard` + `media_push`), Campus
  Enterprise (every shipping module). A plan expands into module codes once, at
  activation; routers never branch on plan names. À la carte is allowed when
  `requires` is satisfied — e.g. `transport` stands alone for a fleet-only sale.
- **SmartBoard is a dependency, not a product:** a board cannot render without
  sections, a period grid, and faculty allocations. `smartboard` therefore
  `requires attendance_core`. Schools without boards get Campus Core; the same
  Core gets boards with one module activation.
- **Examinations is a reserved slot** (`examinations`, requires Core). The
  exam calendar, seating, and exam-day screen have no routes yet, so the module
  is recorded as *deferred* — never sold as live. It ships into the reserved
  slot without touching core.
- **Watchman / perimeter (`campus_perimeter`)** is the next reserved slot:
  a Watchman client, placement, and crowd control, gated the same way. No
  routes yet; the slot, dependency (`attendance_core`), and plan membership
  are already in the catalog.
- **Transport is independent** (`requires` nothing): bus pairing, trips,
  boardings, positions — valid for a customer with no academic graph. Its
  `bus_*` tables now carry `institution_id` (0047), so a second school can be
  onboarded without a schema change.
- **Timetable shape is variation, not a module.** Period count, Saturday
  working, exam-week grids, and per-department grids are typed settings
  resolved down the scope chain (institution → campus → department →
  program → section). Selling "timetable customization" would fork the engine.
- **One engine for school and college.** K-12 is a curriculum where every item
  is `cohort_auto`; higher-ed adds `student_choice` electives, credit-based
  progression, and per-offering attendance. Same tables, same resolver, same
  projections — only configuration differs.
- **No data loss on entitlement change.** Disabling a module hides its routes;
  it never deletes its tables. Turning it back on restores the same rows.
  Tenant decommission is a separate, explicit operation.

---

## 8. How to work here

```bash
# local stack
brew services start postgresql@16 redis
cd backend && ../.venv/bin/python -m alembic upgrade head
cd backend && ../.venv/bin/python -m uvicorn main:app --port 8014

# checks
cd backend && ../.venv/bin/python -m scripts.repair_academic_metadata        # dry run
cd backend && ../.venv/bin/python -m scripts.inventory_routes                # route inventory
cd backend && ../.venv/bin/python -m scripts.validate_tenant_scope          # NULL / cross-tenant gate
cd backend && ../.venv/bin/python -m scripts.validate_time_model          # terms / calendar gate
cd backend && ../.venv/bin/python -m pytest tests/tenancy -q                # choke point + catalog + manifest
```

- Local DB: `intelliattend_dev` (`intelliattend_owner` / `intelliattend_owner_dev`).
- Snapshots: `~/Dev/IntelliAttend-local-db/*.dump`.
- Alembic: always local first; verify the current head with
  `.venv/bin/python -m alembic heads` (the ICOP line renumbers revisions, so a
  hardcoded number is always stale). An empty DB needs
  `python backend/scripts/bootstrap_empty_db.py` first.
- New tenant table? It must carry `institution_id` from day one; then stamp it
  at the creation site (`stamp_if_context` for request paths, explicit tenant
  for device paths). New route? It is `TENANT` by default — confirm in the manifest.
- Untracked user files (`backend/app/core/exceptions.py`, `backend/app/middleware.py`,
  `docs/API_contract.md`, `docs/runbooks/`) are not ours; leave them alone.

---

## 9. Open needs & decisions

These are blocking or shaping items, not trivia. Track them here so they
survive context changes:

- **MRCET assumptions (need from the customer):** campuses, shifts,
  departmental grids, lab/elective usage, timetable ownership, section
  stability, 2026-27 term + holiday calendar (see `INSTITUTION_MODEL.md` §12).
  Answers 1–6 shape the Phase 1–3 tables; answer 7 unblocks calendar-aware
  attendance.
- **0049 NOT NULL:** requires device-context stamping to exist first —
  bus auto-provision needs a paired `institution_id`, board heartbeats already
  derive it from the board user row. Do not flip rentable `NOT NULL` before then.
- **RLS (Phase 3):** rewrite `0037` boolean gates → tenant filters + `SET LOCAL`,
  prove with a deliberate leak test, *then* switch the runtime to
  `intelliattend_app`. Hazard 17 in `MULTITENANCY.md` explains why the order
  matters. RLS is the net; the application layer is the boundary.
- **Claims issuance:** `tenant_id` custom claims must be issued for every
  Firebase user, at which point claim-absent stops being advisory. Today it
  logs a warning and binds to the user row.
- **Tenant settings (TODO §3):** `configs` / `feature_flags` are still global
  single-row tables. Move branding/contact/thresholds into typed
  `institution_settings` before a second tenant — never a per-school env var.
- **Tenant #2:** onboard only when the exit checks pass — cross-tenant suite
  green, every scoped row tenant-covered, RLS leak test blocked, context API
  resolving a fresh tenant's faculty/student/board. That is the industry-standard
  gate; there is no shortcut through it.
- **Pre-existing failures (do not chase):**
  `tests/test_registration_flow_simulation.py` — migrations use the Postgres-only
  `~` operator (`slug` check) which fails on SQLite at table creation. Fails on
  the clean baseline too; unrelated to tenancy work.
