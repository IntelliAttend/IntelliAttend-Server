# Switch Enforcement Audit

Scope: Super Admin → tenant. Rule under test: **anything switched off in the
control plane must be neither visible nor functional inside the tenant.**

Verification date: 2026-11-25. All evidence below is local (`mrcet`), not production.
No changes were pushed to any remote branch.

## 1. The control layers

| Layer | Table | What it decides |
|---|---|---|
| Entitlement (plan) | `institution_modules`, `plan_definitions` | what the tenant bought and which flags it has |
| Module | `institution_modules.enabled` | whole capability area |
| Client surface | `institution_clients.enabled` | which app exists |
| Function | `institution_function_overrides.enabled` | one action inside one app |
| Authority | `role_bundles`, `org_assignments`, `role_capabilities`, `org_units` | who may act, at which node |
| Persona presence | `institution_personas` | whether a role exists in the tenant at all |
| Seat licence | `module_seats` | which named staff may consume a high-value module |

Commercial checks (plan/quota/seat) are deliberately distinct from role checks:
`FEATURE_NOT_IN_PLAN` / `QUOTA_EXCEEDED` / `SEAT_NOT_LICENSED` are never confused
with an RBAC `403`.

## 2. Switch → enforcement matrix

| Super Admin switch | Hidden in UI | Blocked in API | Verified |
|---|---|---|---|
| Module OFF (e.g. Fees) | `MODULE_PATHS` → sidebar + "Feature switched off" route | `gated_route` → `MODULE_NOT_ENABLED` | matrix test + browser |
| Client OFF (e.g. student_mobile) | `PATH_FUNCTIONS` → route unavailable | `gated_client` → `SURFACE_DISABLED` | matrix test |
| Function OFF (e.g. `admin_web/timetable`) | `PATH_FUNCTIONS` → route unavailable | `gated_function` → `FEATURE_DISABLED` | matrix test + browser |
| Capability OFF (`timetable.view`) | `PATH_CAPABILITIES` → route; `CanCapability` → buttons | `role_capabilities` in `resolve_access` + `effective_capabilities` | matrix test + live `200 → 403` |
| Persona absent | bundle has no capabilities | `effective_capabilities` empty → `scoped_can` false | matrix test |
| Plan flag OFF (`exam_automation`) | `CanFeatureFlag` hides Seating/Grade buttons; basic Exams page stays | `gated_feature_flag` on seating/evaluate → `FEATURE_NOT_IN_PLAN` | matrix test + live `200 → 403` |
| Quota full | n/a | `gated_quota` on staff invite → `QUOTA_EXCEEDED` | matrix test |
| Org scope | scope switcher shows node | `gated_scoped_capability` + row filter | live: CS=`dept_ci_001` only; Commerce=`403` |
| Seat licence ON, no seat | seat-assignment UI in Organization | `gated_module_seat` → `SEAT_NOT_LICENSED` | matrix test + live |
| Break-glass session open | persistent warning banner in layout | financial POST blocked → `IMPERSONATION_MUTATION_BLOCKED` | matrix test + live |
| Mid-term transfer | transfer form in Organization | old binding deleted, `permission_revoked_at` stamped | matrix test |

### Critical invariant: one plan resolver

`/me/context` and every commercial gate now share `infer_plan(modules)` via
`app/core/tenancy/entitlements.py`. Previously `/me/context` inferred the plan
from the enabled module set while the gates read the stale per-module
`institution_modules.plan_code` column. For `mrcet` this meant the UI advertised
`campus_enterprise` flags while the API enforced `campus_core` flags. That
divergence was found by a live test and fixed; a regression test
(`test_gates_resolve_the_same_plan_as_me_context`) now pins it.

## 3. Live evidence (2026-11-25, local API + Firebase emulator)

```
SEAT LICENSING (plan campus_enterprise, seat_licensing=true)
  register without seat  -> 403 SEAT_NOT_LICENSED
  seating without seat   -> 403 SEAT_NOT_LICENSED
  assign examinations seat to localadmin2 -> 200
  register after seat    -> 404 "No exam cycle" (gate passed, entity missing)
  restore flags          -> 200, /me/context flags back to original

PLAN FLAG (exam_automation=false after save)
  /me/context exam_automation            -> false
  POST seating                           -> 403 FEATURE_NOT_IN_PLAN
  GET  /exams/types (basic exams)        -> 200  (flag gates actions, not the module)

BREAK-GLASS
  POST /platform/support-sessions        -> 201, session_id=pa_...
  fee POST + X-Impersonation-Session     -> 403 IMPERSONATION_MUTATION_BLOCKED
  same fee POST without header           -> 404 "No fee firm" (guard not applied)
  POST /support-sessions/close            -> 200
  fee POST + same header after close     -> 404 (guard released)

HOD SCOPE (earlier session)
  students unscoped -> 200 (all departments)
  students CS       -> 200, department_id = dept_ci_001 only
  students Commerce -> 403 SCOPED_CAPABILITY_DENIED

BROWSER (headless Chrome, real sign-in through the UI)
  login -> /dashboard/infrastructure/platform
  localStorage token present (647 chars)
  Platform Console rendered with the break-glass banner while a session was open
  Tenants → MRCET selected; Organization screen showed the 4-node tree, role
  bundles and 5 scoped bindings; Plans & Billing showed module checkboxes,
  quotas and the two feature-flag toggles.
  screenshots: D:\Temp\opencode\shots\01-dashboard.png, 02-platform.png,
  03-tenants.png, 04-org.png, 05-plans.png
```

Observed, not inferred: status codes, error codes and response bodies above are
copied from the live run. The plan/seat/support mutations were all reverted;
the final `/me/context` flags equal the originals.

## 4. Row-level scope coverage

Converted to `X-Org-Unit` row filtering:

- `GET /api/v2/admin/faculties` (department_id)
- `GET /api/v2/admin/students` (department_id; ignored `department`/`section` params fixed)
- `GET /api/v2/admin/sessions`, `/timetable-slots`, `/sections`, `/subjects`, `/rooms`, `/enrollments`
- `GET /api/v2/admin/reports/sections`, `/daily-summary` (section_id)
- admin reports, smartboards, alumni/progression (section / department)
- `GET /v2/admin/leaves` (applicant user IDs from scoped departments)
- `GET /api/v1/discipline/students/{id}` and `/exit-blocking` (target student must be in scope)

Section expansion now joins `Section.program_id → Program.department_id`;
the earlier direct `Section.department_id` reference was invalid and is fixed.

Root binding ⇒ unrestricted. No linked resources ⇒ no filter (fail-open by
design, so an unconfigured tenant is not silently emptied).

## 5. Tests

`backend/tests/governance/test_switch_matrix.py` — **18 tests**, covering module,
client, function, capability, persona, plan-flag, plan-resolution parity, quota,
scope, seat, transfer, break-glass mounting, person/student scope helpers, UI
contract (every catalog module appears in `MODULE_PATHS`) and capability→module
mapping totality.

Full backend suite: **739 passed, 34 skipped** (integration tests require
`--run-integration` with live Redis/PostgreSQL). `ruff` clean on `main.py`,
`app/` and `tests/governance/`.

Frontend: `npx tsc -b` clean, `npm run lint` 0 errors (pre-existing warnings only),
`npm run build` clean.

## 6. Honest remaining gaps

- `transport` and `campus_perimeter` have no user-facing page; disabling them has
  no visible consequence by definition, but the API gate still applies.
- Messaging (`/dnd`, campaign report) has no department/section link in its data
  model, so it remains tenant-scoped rather than node-scoped. Notifications have
  no list endpoint to scope. Neither leaks across tenants.
- Break-glass currently blocks financial mutations on the fees router only;
  other monetary surfaces are not yet behind that guard.
- Chrome evidence is a headless CDP session (real UI sign-in), not an interactive
  desktop session; the screenshots are stored under `D:\Temp\opencode\shots\`.
