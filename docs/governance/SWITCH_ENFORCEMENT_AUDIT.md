# Switch Enforcement Audit

Scope: Super Admin → tenant. Rule under test: **anything switched off in the
control plane must be neither visible nor functional inside the tenant.**

Verification date: 2026-11-25. All evidence below is local (`mrcet`), not production.

## 1. The five control layers

| Layer | Table | What it decides |
|---|---|---|
| Entitlement (plan) | `institution_modules`, `plan_definitions` | what the tenant bought and which flags it has |
| Module | `institution_modules.enabled` | whole capability area |
| Client surface | `institution_clients.enabled` | which app exists |
| Function | `institution_function_overrides.enabled` | one action inside one app |
| Authority | `role_bundles`, `org_assignments`, `role_capabilities`, `org_units` | who may act, at which node |

Commercial checks (plan/quota) are deliberately distinct from role checks; a
plan error is `FEATURE_NOT_IN_PLAN` / `QUOTA_EXCEEDED`, never `403` from RBAC.

## 2. Switch → enforcement matrix

| Super Admin switch | Hidden in UI | Blocked in API | Verified |
|---|---|---|---|
| Module OFF (e.g. Fees) | `MODULE_PATHS` → sidebar + "Feature switched off" route | `gated_route` → `MODULE_NOT_ENABLED` | matrix test + earlier browser test |
| Client OFF (e.g. student_mobile) | `PATH_FUNCTIONS` → route unavailable | `gated_client` → `SURFACE_DISABLED` | matrix test |
| Function OFF (e.g. `admin_web/timetable`) | `PATH_FUNCTIONS` → route unavailable | `gated_function` → `FEATURE_DISABLED` | matrix test + earlier browser test |
| Capability OFF (e.g. `timetable.view`) | `PATH_CAPABILITIES` → route unavailable; `CanCapability` for buttons | `role_capabilities` deny in `resolve_access` and `effective_capabilities` | matrix test + live 403 |
| Persona absent | bundle has no capabilities | `effective_capabilities` empty → `scoped_can` false | matrix test |
| Plan flag OFF (e.g. `exam_automation`) | `feature_flags` in `/me/context` (display layer pending) | `gated_feature_flag` on exams router → `FEATURE_NOT_IN_PLAN` | live: ON=200, OFF=403 |
| Quota full | n/a | `gated_quota` on staff invite → `QUOTA_EXCEEDED` | matrix test |
| Org scope | scope switcher shows node | `gated_scoped_capability` + row filter | live: CS=dept_ci_001 only; Commerce=403 |

## 3. Live evidence (2026-11-25)

```
PLAN FLAG ON:  exam types → 200 (1 row)
PLAN FLAG OFF: exam types → 403 FEATURE_NOT_IN_PLAN (plan=campus_core)
PLAN RESTORED: feature_flags = {multi_campus:false, exam_automation:false, custom_roles:false}

HOD STUDENTS UNSCOPED → 200 (all departments)
HOD STUDENTS CS       → 200, department_id = dept_ci_001 only
HOD COMMERCE SCOPE    → 403 SCOPED_CAPABILITY_DENIED

Effective plans: 3   Onboarding presets: 3
```

## 4. Row-level scope coverage

Converted to `X-Org-Unit` row filtering:

- `GET /api/v2/admin/faculties` (department_id)
- `GET /api/v2/admin/students` (department_id; also fixed ignored `department`/`section` params)
- `GET /api/v2/admin/sessions` (section_id, expanded from linked departments)
- `GET /api/v2/admin/timetable-slots` (section_id)
- `GET /api/v2/admin/sections` (program → department)
- `GET /api/v2/admin/subjects` (department_id)
- `GET /api/v2/admin/rooms` (department_id)
- `GET /api/v2/admin/enrollments` (section_id)

Root binding ⇒ unrestricted; no linked resources ⇒ no filter (fail-open, by
design, so an unconfigured tenant is not silently emptied).

## 5. Tests

`backend/tests/governance/test_switch_matrix.py` — 14 tests, full backend suite
`709+ passed`. Covers module, client, function, capability, persona, plan flag,
quota, scope, UI contract (every catalog module must appear in `MODULE_PATHS`),
and capability→module mapping totality.

## 6. Honest gaps

- Plan feature flags are returned to the UI but not yet used to hide individual
  buttons/pages — API enforcement is complete, display is not.
- Some list endpoints (reports, messaging, notifications, smartboards, progression)
  remain tenant-scoped only, not node-scoped.
- Break-glass impersonation, mid-term transfer and per-module seat licensing
  are not built.
- `transport` and `campus_perimeter` have no user-facing page; disabling them
  has no visible consequence by definition, but the API gate still applies.
