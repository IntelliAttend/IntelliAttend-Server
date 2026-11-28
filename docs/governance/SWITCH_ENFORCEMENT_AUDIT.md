# Switch Enforcement Audit

Scope: Super Admin → tenant. Rule under test: **anything switched off in the
control plane must be neither visible nor functional inside the tenant.**

Verification date: 2026-11-25/26. All evidence below is local (`mrcet`), not production.
No changes were pushed to any remote branch.

## 0. Setup & customization workspace

Institution setup is now a staged flow, not a collection of unrelated toggles:

- `tenant_setup_drafts` (migration 0079) holds a **draft only**. Gates and
  `/me/context` never read it — runtime truth stays in the authoritative tables.
- `POST /api/v1/platform/setup/preview` returns the exact `/me/context` payload a
  chosen persona would get under the draft. Live check: preview modules/surfaces/
  dashboards matched the live context exactly (13 modules, 8 surfaces, 17 cards),
  and a published draft left the live context unchanged.
- `POST /api/v1/platform/setup/publish` writes modules, clients, functions,
  capability matrix, persona presence and org preset in one transaction, then
  runs readiness and activates a pre-live tenant when it passes.
- Operator provisioning is person-centric: one Firebase account can hold several
  role assignments (principal = examiner + operator). Credentials are generated,
  self-tested, shown once and audited; reset is issued the same way; revoke
  disables and invalidates tokens without deleting the account.

UI: `/dashboard/infrastructure/platform/setup` — a 7-step wizard with draft
resume, a live persona simulator and one-click publish. Screenshots:
`setup-01-mode.png`, `setup-03-subscription.png`, `setup-04-preview.png`.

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
- `GET /api/v1/messaging/dnd` and `GET /api/v1/messaging/campaigns/{id}` (recipient phones/users of scoped departments)
- `GET /api/v2/admin/notifications` (stored notifications of scoped users)

Section expansion now joins `Section.program_id → Program.department_id`;
the earlier direct `Section.department_id` reference was invalid and is fixed.

Root binding ⇒ unrestricted. No linked resources ⇒ no filter (fail-open by
design, so an unconfigured tenant is not silently emptied).

## 5. Tests

`backend/tests/governance/test_switch_matrix.py` — **44 tests**, covering module,
client, function, capability, persona, plan-flag, plan-resolution parity, quota,
scope, seat, transfer, break-glass mounting (fees + admissions), person/student/
phone scope helpers, remaining-gap route mounting, UI contract (every catalog
module appears in `MODULE_PATHS`) and capability→module mapping totality.

Full backend suite: **765 passed, 34 skipped** (integration tests require
`--run-integration` with live Redis/PostgreSQL). `ruff` clean on `main.py`,
`app/` and `tests/governance/`. `GET /openapi.json` → 200 (a forward-ref in
`gated_scoped_student` had broken schema generation; `Request` is now imported
at module level).

Frontend: `npx tsc -b` clean, `npm run lint` 0 errors (pre-existing warnings only),
`npm run build` clean.

## 5b. People management and tenant addressing (Phase 2)

Faculty and student creation on the institution side is now subject to explicit
permissions (`faculty:create` / `student:create`), quotas (`staff_seats` /
`student_records`) and active org-node scope checks. Security properties:

- user ids are derived from the tenant, never a caller-supplied global key;
- an existing Firebase identity is **never adopted** across tenants;
- a failed database write deletes the Firebase account (no orphan identity);
- credentials are generated, self-tested and shown once, never written to the
  audit ledger;
- `tenant_audit_events` (migration 0080, RLS-protected) records every people
  mutation.

Live evidence (local, Firebase emulator): tenant admin was refused the platform
setup API (403); an unbound `X-Org-Unit` denied faculty creation (403
`SCOPED_CAPABILITY_DENIED`); faculty and student were created with one-time
credentials that both signed in successfully; four audit events were written
with no passwords in `detail`; a new tenant created with `TENANT_BASE_DOMAIN=intelliattend.com`
received `livecollege…intelliattend.com`.

Public URLs are `<slug>.<TENANT_BASE_DOMAIN>`; hostname resolution already reads
registered domains first and the slug second, so changing the base domain does
not break existing tenants.

## 5c. Super-admin-defined roles (Phase 3)

Roles are now Cloudflare-style policies: permission group + scope + actor.

- `institution_roles` + `institution_role_permissions` are the permission group;
  `user_roles(scope_type, scope_id)` is the scoped assignment; a person may hold
  any number of them. `use_static_floor=false` makes a role grant **exactly**
  what was defined, with no inheritance from the hardcoded map.
- `infrastructure_admin` was renamed to `institution_admin` (migration 0081).
- Runtime resolves scope class and UI axis from the role definition;
  `/me/context` exposes `role_definition` and `role_axis`, and the client uses
  the server axis before any legacy fallback.
- Only the platform operator can define or assign roles; every change is
  audited and unassigning stamps `permission_revoked_at` (current tokens die).

Live evidence: permission catalog and role catalog returned; a custom
`exam_steward` role with `use_static_floor=false` granted only `exam:view` and
`exam:manage`, with axis `academic` and department scope; the person's
`/me/context` returned that same axis; a tenant admin was refused role creation
(403); unassign revoked tokens and the role was deleted. Browser: the Roles &
Authority designer rendered and created a role through the UI
(`roles-01-designer.png`, `roles-02-created.png`).

Capability switches are also per custom role (`role_capability_overrides`,
migration 0082). An explicit OFF on a role removes the mapped enforcement
permission for everyone holding that role, while other grants survive. Live:
`exams.view=false` on a role removed `exam:view` from effective access and from
the person's real `/me/context`, leaving `exam:manage` intact.

## 5d. User groups and API tokens (Phase 4)

- `institution_user_groups` + member/role tables (migration 0083) implement
  Cloudflare-style policies: a group is a named set of people with scoped role
  assignments. `resolve_access()` and capability-deny resolution take the union
  of direct and group assignments.
- `tenant_api_tokens` stores only a SHA-256 hash and a display prefix. Tokens
  carry role keys and an org scope, authenticate through `authorize()` with the
  `ita_` prefix, and can be revoked or expired. The plaintext is shown once.
- Live evidence: a group member received `exam:view` from the group's scoped
  role; a token authenticated with exactly the role's permissions; the plaintext
  never appeared in `/me/context` or the token list; after revocation the same
  token returned 401. Browser: `groups-tokens-01.png`.

Production-readiness work is tracked in `docs/operations/PRODUCTION_READINESS.md`:
MFA gating for platform identities, host allowlisting, platform read auditing,
system-context background jobs, a frontend unit-test runner and a backup/restore
drill. The remaining no-go items there are operational (real Firebase/SMTP,
Postgres RLS cutover, DR rehearsal, monitoring).

## 6. Fixes since the first audit

- Foundation repaired before the wizard: capability template registry + single
  resolver; support close keeps its tenant so the exit gate releases; platform
  identity now sets `app.current_platform` for RLS; CORS allows both scope
  headers; migration 0078 extends tenant RLS to the customization tables.

- Messaging DND/campaign reads now resolve recipient users and phones from the
  active org node. Live: both endpoints 200 unscoped and 200 with a CS node header.
- Added a node-scoped admin notification list at `/api/v2/admin/notifications`
  (live: 200 with `items`).
- Break-glass now also covers admissions fee decisions. Live: `agree_fee` with an
  open support session → `403 IMPERSONATION_MUTATION_BLOCKED`.
- `transport` now has a user-facing screen (nav + `/dashboard/academic/transport`,
  screenshot `06-transport.png`, signed in as the institute admin) backed by a
  module-gated admin read endpoint. Live switch: module ON → API 200; OFF →
  `transport` absent from `/me/context` and API `403 MODULE_NOT_ENABLED`;
  restored → 200.

## 7. Honest remaining gaps

- `campus_perimeter` is a RESERVED catalog slot with no routes — there is nothing
  to hide or gate yet. This is deliberate, not an oversight.
- Transport tap events have no department link (bus devices are institution-wide),
  so that endpoint is tenant-scoped rather than node-scoped.
- Chrome evidence is a headless CDP session (real UI sign-in), not an interactive
  desktop session; screenshots are under `D:\Temp\opencode\shots\`.
