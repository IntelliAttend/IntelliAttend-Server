# Dynamic Multi-Tenant Operating Model — Architecture RFC

> **Status:** Proposed / for review. **Scope:** architecture and decision record only — no runtime behaviour changes in this PR. The UI-only Recents + collapsible sidebar change is delivered separately.
>
> **Problem:** IntelliAttend serves institutions from ~44 staff / ~339 students (small K‑12) to 200–300 staff across multiple departments, campuses and modules (Transport, Kitchen, Accounts, Store, Student Expenses, Exams, Fees, Academics). The current implementation has every building block (modules, capabilities, axes, archetypes, workflow engine) but composes them with hardcoded code paths and single-key identities. This document defines the target operating model so adding a department, module, dashboard, or workflow is **metadata, not code**.

---

## 1. Audit of decisions taken so far — and why each must be revisited

| # | Decision taken | Failure mode at scale | Target decision |
|---|---|---|---|
| 1 | `users.id = "<roll>@<domain>"` — identity derived from one business key | Changing a roll number breaks every FK (`attendance_sessions`, `enrollments`, `student_profiles`, fee agreements); same roll in different years/sections collides | Opaque immutable internal ID as the only FK target; roll/admission/email are separate registrable keys |
| 2 | Single `admission_no` series; admission no and roll no conflated in Students grid | No per-year/section namespace; roll repeats legitimately across sections | Namespaced keys: `admission_no` unique per `(institution, academic_year)`; `roll_no` unique per `(institution, academic_year, section)` |
| 3 | `institution_id` as only tenancy/scope key | A HOD or Transport manager in a 300-staff institution can query other departments | Institution = hard RLS boundary; campus/department/section = assignment-driven scope enforced by one central policy |
| 4 | Fixed `axes` enum in `me/router.py` (`academic`, `infra`, `faculty`, `hod`, `accounts`, `stores`, …) | New department admin requires code changes | Axes generated from `user_assignments` (`user × institution × department × module × role × scope`) |
| 5 | Static `group` captions in `DashboardLayout.tsx`; proposed fixed 10-section list | Adding a module or department = UI code change | Sections/dashboards come entirely from server metadata; frontend renders generically |
| 6 | `activate_plan()` → flat `institution_modules` on/off | Cannot express *who* administers a module or *which* sub-features are active | `institution_module_config`: `owner_mode` (`central` \| `dedicated`), `owner_role`, `features`, `workflow_key`, `dashboard_key` |
| 7 | One primary admin per institution (`tenant_handovers`) | Large institutions need department-scoped, module-scoped and multi-role staff | Multiple assignments per user, with a context switcher |
| 8 | Workflow code-bound (`WORKFLOW_CODE` in `admission_service.py`) | Every institution follows the same approval steps | `workflow_key` per institution per process; approver roles resolved from assignments |
| 9 | Hardcoded `"1st Year"` / `"Department"` / `"Wing"` labels in UI | College vs K‑12 vs coaching need different vocabulary | Archetype label dictionary returned by `/me/context` |
| 10 | All 21 shipping modules enabled on the demo tenant | Small schools must not see un-bought modules | Module enablement is the first gate in nav, dashboard and API resolvers |
| 11 | Institutional email derived from roll, unique on `(institution_id, email)` | Roll repeats across years; email collision | Email is a generated key registered in the identifier table, unique per institution, regenerable without moving FKs |
| 12 | Ad hoc `request_scope` / `resource_ids` in handlers | Inconsistent scoping across 130+ endpoints is a data-leak risk | One `can(user, action, scope)` / `scope_select` policy used by both `/me/context` and every API handler |

---

## 2. Composite identity model

**Principle:** business numbers identify *records for humans*; an opaque internal ID identifies *rows for foreign keys*.

```text
students (immutable internal identity)
  id: uuid                         ← ALL foreign keys point here
  institution_id: varchar
  canonical_name, dob, gender, created_at, ...

entity_identifiers (key registry; one row per key per scope)
  institution_id, entity_type (student | staff), entity_id (internal uuid)
  key_type: INTERNAL_ID | ADMISSION_NO | ROLL_NO | INSTITUTIONAL_EMAIL | EMPLOYEE_CODE | APAAR | AADHAAR_LAST4
  key_value
  scope: { academic_year, section_id?, department_id?, campus_id? }
  scope_hash                        ← part of the unique constraint
  is_primary, valid_from, valid_to
  UNIQUE (institution_id, entity_type, key_type, key_value, scope_hash)
```

**Required behaviour**
- `ADM000001` (admission no, year 2026‑27) + `4B-002` (roll no, Class 4 / Sec 4B) + `4b002@shantiniketan-cbse.school` (generated institutional email) + internal `stu_9f3a…` all resolve to the **same student**.
- Roll numbers may repeat across sections and academic years because scope is part of the unique key.
- Correcting a roll number updates one identifier row (and optionally regenerates the email); attendance, fees and enrollments never move.
- `POST /api/v1/identity/resolve` with `{ institution_id, value, key_type?, academic_year? }` returns the canonical entity and all its active keys. Used by SmartBoard scanners, fee counters, import scripts and parent links.
- Email is generated **only after admission and roll numbers are decided** (Admissions Step 1), and registered as an identifier row.
- Staff follow the same pattern: `employee_code` + `institutional_email` + `firebase_uid` → internal `staff_id`.

**Migration path:** keep existing `users.id` values as the internal IDs where they are stable; introduce `entity_identifiers`, backfill from `student_profiles.roll_number`, `admissions.admission_no`, `users.email`, and stop deriving new IDs from business keys.

---

## 3. Organisation and role model (200–300 staff)

```text
departments (hierarchical, typed)
  id, institution_id, parent_id,
  type: wing | academic_dept | transport | kitchen | accounts | store | hostel,
  code, name
campuses (multi-site)

user_assignments (the heart of the model)
  id, user_id, institution_id
  campus_id?, department_id?, module_code?,
  role_code, scope_type (institution | campus | department | section), scope_id,
  active_from, active_to
```

- One staff member can hold **multiple concurrent assignments** (e.g. HOD of Primary + Exam coordinator).
- Authorization is the **union of assignments**:

  ```text
  can(user, action, scope) =
    ∃ assignment where
      module_enabled(institution, assignment.module_code)
      ∧ feature_enabled(institution, assignment.module_code, feature)
      ∧ role_permits(assignment.role_code, action)
      ∧ scope_matches(assignment, scope)
  ```

- The same `can()` and `scope_select` policy govern `/me/context` and every API handler — no independent permission logic in the UI.
- Institution remains the hard RLS boundary; `departments`, `user_assignments`, `entity_identifiers`, and all module tables get tenant RLS policies. Campus/department/section scope is applied through the shared scope helper.

---

## 4. Module ownership, features, workflows, dashboards

```text
module_catalog (existing CATALOG, extended)
  code, status, requires, clients,
  section_key, section_label, icon,
  default_features, default_owner_mode, default_dashboards

dashboard_registry (new)
  key (transport_dashboard, kitchen_dashboard, expenses_dashboard,
       accounts_dashboard, fees_dashboard, admissions_dashboard,
       academics_dashboard, store_dashboard, ...)
  module_code, owner_mode, required_features, widget_set, perms

institution_module_config (new, per institution × module)
  owner_mode: central | dedicated     ← main admin vs dedicated module admin
  owner_role                          ← e.g. admin | transport_admin | accountant
  features: { ... }                   ← sub-functionalities enabled for this institution
  workflow_key                        ← per-institution workflow for the module's process
  dashboard_key?
```

**Ownership semantics**
- `owner_mode = central`: screens appear in the main School Admin context; a dedicated module admin role is not created.
- `owner_mode = dedicated`: a dedicated role/axis appears in the context switcher (e.g. “Transport Admin”), with its own dashboard and scoped permissions; main admin retains oversight where permitted.
- `features` gate **both** navigation items and API actions through `feature_enabled`.
- `workflow_key` binds a workflow template (and its approver roles from `user_assignments`) per institution per process, e.g. admission approval with 1 step for a small school vs 3 steps (office → principal → accounts) for a large one.

**`/me/context` becomes the single composition endpoint:**

```json
{
  "identity": { "internal_id": "...", "keys": [ ... ] },
  "assignments": [ ... ],
  "active_context": { "assignment_id": "...", "label": "...", "scope": { ... } },
  "dashboards": [ ... ],
  "navigation": [
    { "section": "...", "group": "...", "label": "...", "route": "...",
      "icon": "...", "module": "...", "owner_mode": "...",
      "feature": "...", "dashboard_key": "...", "scopes": [ ... ] }
  ],
  "labels": { "class": "Class", "section": "Section", "staff": "Staff" },
  "recents": [ ... ]
}
```

**Frontend rule (zero institution logic):** group `navigation` by `section` → collapsible accordion; hide empty sections; role/context switcher from `assignments`; Recents at top-left scoped to active context; terminology from `labels`. Adding a new Department or Dashboard = inserting metadata rows, not shipping code.

---

## 5. Scenario matrix

| Scenario | Identity | Org | Module owner | Dashboards | Nav |
|---|---|---|---|---|---|
| **S1 — Small K‑12** (44 staff, 339 students) | admission + roll + email, single year | 1 campus, 3 wings | all `central` | Academics, Admissions, Fee | Sections for enabled modules only |
| **S2 — Medium CBSE** | + section-scoped rolls | 1 campus, Primary/Middle/Secondary | Transport `dedicated`, Accounts `dedicated` | School Admin + Transport Admin + Accounts Admin | Context switcher shows 3 roles |
| **S3 — Large institution (300 staff)** | + department-scoped employee codes | Multi-campus, academic + service depts | Most modules `dedicated`, HODs department-scoped | Transport, Kitchen, Store, Student Expenses, Accounts, Exams, Hostel | Each staff sees only their assignment's sections |
| **S4 — College / University** | + programme/year/semester scopes | Departments = programmes | HOD + exam cell + accounts | Programme dashboards | Archetype labels: Year/Semester instead of Class |
| **S5 — Multi-campus chain** | `(institution, campus, year, roll)` | Campuses as children | Central + campus admins | Campus + institution rollups | Campus filter in context switcher |

---

## 6. Phased roadmap

| Phase | Scope | Deliverable |
|---|---|---|
| **0 — This repo state** | Diagnostics + decision record | This RFC; UI-only Recents + collapsible sidebar PR delivered separately against current `/me/context` |
| **1 — Identity foundation** | `entity_identifiers`, `POST /identity/resolve`, immutable internal IDs, backfill script | No more business-key-derived FKs; admission and roll numbers independent |
| **2 — Org & assignments** | Hierarchical `departments`, `user_assignments`, central `can()` / `scope_select`, RLS policies | Department/campus scoping for 300-staff institutions |
| **3 — Module operating model** | `institution_module_config`, `dashboard_registry`, archetype presets, Settings → “Modules & Ownership” UI | Central vs dedicated admin, per-institution features, preset defaults |
| **4 — Server-driven navigation** | `/me/context` returns `section`, `dashboards`, `assignments`, `labels`, `recents`; frontend becomes generic | New module/department/dashboard = metadata |
| **5 — Configurable workflows** | `workflow_key` per institution per process, approver roles from assignments | Different approval chains without code branches |

---

## 7. Open decisions to confirm before Phase 1

1. **Identity:** approve opaque internal IDs as the only FK target, with `entity_identifiers` holding admission no, roll no, institutional email, and optional govt IDs — email generated only after keys are finalized?
2. **Roll scope:** unique per `(institution, academic_year, section)`; admission no unique per `(institution, academic_year)`?
3. **Department isolation:** hard RLS boundary (HOD cannot query another department's rows) or filtered view within institution RLS? Hard boundary is safer but needs more migration work.
4. **Assignments:** multiple concurrent assignments per staff member with a context switcher?
5. **Dashboard priority order:** Transport, Kitchen, Student Expenses, Accounts, Fees, Admissions, Academics — which first?
6. **Presets:** auto-apply a default `institution_module_config` from archetype/band at onboarding with manual override, or manual only?
7. **Recents storage:** per-user browser storage (fast, per device) or server-stored per user+context (survives device changes for 300 staff)?

---

## 8. Invariants (must never be violated)

- Module off ⇒ routes hidden **and** API refused (fail closed).
- Feature off ⇒ both nav items and page actions hidden **and** API refused through the same resolver.
- All keys scoped by `institution_id`; no global unique business numbers.
- All foreign keys point to immutable internal IDs, never to roll numbers or emails.
- One permission/scope resolver for both UI metadata and API enforcement.
- Every ownership/feature/workflow change is audited with actor and institution.
