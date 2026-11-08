# Architecture context — read this first

**Branch:** `feature/multitenancy-foundation`
**Status:** draft for review · **Last updated:** 2026-11-08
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
4. **Time is tenant-local.** Use `institutions.timezone`; the 16 hardcoded `Asia/Kolkata` call
   sites are a known bug.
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

## 6. Current state (2026-11-08)

Done on this branch:

- tenant contract, route inventory, D8 addressing, D9 naming
- local DB `intelliattend_dev`, four roles, tenant consolidation to one `mrcet`
- `institutions.slug / timezone / isolation_mode`, `institution_domains`
- deterministic academic metadata repair
- transport branch merged so `alembic upgrade head` has one target
- commercial catalog in code: three plans, twelve modules, two of them reserved
  (`app.core.tenancy.entitlements`). `institution_modules` stores activation only.
  Routes are not gated yet — the request context that would enforce it does not exist

Open, in order:

1. confirm the MRCET assumptions (`INSTITUTION_MODEL.md` §12)
2. terms + calendar + tenant timezone (Phase 1)
3. period grids scoped by department (Phase 2)
4. versioned timetable + offerings + groups (Phases 3–4)
5. context API + client contract (Phase 5)
6. wire `require_module` once request context exists; capabilities and typed settings (Phase 6)
7. tenant-scope the 42 tables + RLS (I1)
8. production cut-over

---

## 7. How to work here

```bash
# local stack
brew services start postgresql@16 redis
cd backend && ../.venv/bin/python -m alembic upgrade head
cd backend && ../.venv/bin/python -m uvicorn main:app --port 8014

# checks
cd backend && ../.venv/bin/python -m scripts.repair_academic_metadata        # dry run
cd backend && ../.venv/bin/python -m scripts.inventory_routes                # route inventory
```

- Local DB: `intelliattend_dev` (`intelliattend_owner` / `intelliattend_owner_dev`).
- Snapshots: `~/Dev/IntelliAttend-local-db/*.dump`.
- Alembic: always local first; one head (`0045_merge_heads`).
- Untracked user files (`backend/app/core/exceptions.py`, `backend/app/middleware.py`,
  `docs/API_contract.md`, `docs/runbooks/`) are not ours; leave them alone.
