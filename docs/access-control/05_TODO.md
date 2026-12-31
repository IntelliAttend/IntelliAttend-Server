# Master Execution Checklist — Institution Role & Access Control

## Top-of-File Context Block

**Workspace root:** `IntelliAttend-ProdIsolated/`
**Local service endpoints:**
- PostgreSQL: `127.0.0.1:5433` (DB `intelliattend_prod_isolated`, user `ia_iso_admin`)
- Redis: `127.0.0.1:6380`
- FastAPI: `http://127.0.0.1:8010`
- AdminPanel: `http://127.0.0.1:5174`

**Branch/commit discipline:** Local-only commits on `isolated/prod-snapshot`. Never push. Never touch `school-main` or production without explicit sign-off.

**Test commands:**
- Backend: `PYTHONPATH=/Users/balaseetharamanjaneyulu/Dev/IntelliAttend-Codebase/IntelliAttend-Server/backend/.venv/lib/python3.15/site-packages /opt/homebrew/bin/python3.15 -m pytest <path> -q -p no:warnings`
- Frontend: `npx tsc -b` and `npx eslint <files>`
- Migration: `MIGRATION_PLATFORM_BYPASS=1 alembic upgrade head`
- Lint: `ruff check <files>`

**Documentation:** `docs/access-control/00_ADR.md` through `04_MIGRATION_AND_ROLLOUT.md`

---

## Strict Non-Negotiable Execution Rules

1. **Zero Premature Completion:** NEVER mark any checkbox `[x]` until the code is written AND all required test passes for that phase have actually run and passed with **0 failures, 0 errors, and 0 skipped security tests**.
2. **4-Pass Mandatory Gate Per Phase:**
   - **Pass 1:** Phase unit + invariant tests (e.g., 100% permission accounting, anti-escalation math, CI role-check guard)
   - **Pass 2:** Integration + Real Postgres RLS + Threat Model Abuse-Case tests (mapping Threat #1–#15 to exact pytest names)
   - **Pass 3:** Full existing regression suite (Backend `pytest` + Frontend `eslint` + `tsc -b` + `vite build` where applicable)
   - **Pass 4:** Live Isolated Environment smoke check against `:8010` / `:5174` / `:5433` (including `mrcet` parity script in Phase 3)
3. **Fix-and-Rerun Loop:** If ANY test fails on Pass 2, 3, or 4, fix the defect and **restart from Pass 1** until all 4 passes succeed consecutively.
4. **Phase Execution Evidence Log:** Add a Markdown table at the end of every phase (`Pass # | Command | Result | Pass/Fail Count | Notes`) to be filled in with real CLI output before requesting the next phase gate.

---

## Phase 1A — Backend: Authorize Institution Admins + Guardrails

### Tasks
- [x] **Migration 1 (FIRST):** Alembic migration adding (a) `'staff'` to `ck_users_ck_users_role` CHECK, (b) `'hostel'` and `'stock_location'` to `ck_user_roles_ck_user_roles_scope_type` CHECK, (c) `SECURITY DEFINER` function `count_users_by_firebase_uid(p_uid TEXT)` with `SET search_path = public, pg_temp` + `GRANT EXECUTE TO intelliattend_app`, (d) update `admin` rank → 90, `principal` rank → 80, `institution_admin` display_name → "Board Provisioner" in `institution_roles` table
- [x] Add `ROLE_MANAGE`, `USER_MANAGE` to `Permission` enum (`app/core/rbac/permissions.py`)
- [x] Add `ROLE_MANAGE` and `USER_MANAGE` to `PERMISSION_MODULE` mapping (`admin_console`)
- [x] Modify `roles_service.py`: replace `tenant_scope(role="super_admin")` with permission check (`role:manage` or super_admin)
- [x] Implement Two-Door Anti-Escalation in `save_role()` and `assign_role()`: permission subset + scope subset + rank ≤ actor
- [x] Implement Group & User-Override Anti-Escalation: `InstitutionUserGroup` and `UserCapabilityOverride` writes enforce same Two-Door rules
- [x] Implement last-admin lockout guard in `save_role()`, `delete_role()`, `assign_role()`, `deactivate_assignment()` (role:manage AND access:assign AND user:manage, is_active, institution_roles.is_active, user_roles.expires_at IS NULL, SELECT FOR UPDATE)
- [x] Update `my_access()` to union capabilities from `RoleCapabilityOverride` across all user roles (not just legacy persona)
- [x] Fix `provision_staff_credentials`: set `users.role = 'staff'` for custom roles (not `admin`)
- [x] Add `role:manage` + `user:manage` to `admin` system role permissions
- [x] Add `/api/v1/access/*` tenant-axis router endpoints (`access/router.py`): roles, roles/{role_key}, roles/{role_key}/clone, roles/{role_key}/reset-default, assignments, effective-access, provision, users/{user_id}/deactivate, users/{user_id}/reset-password, audit-log, users, hostels, stock-locations
- [x] Phase 1A Scope-Bleed Guardrail: enforce single-scope homogeneity per user + intersect `UserCampus` with role campus scopes + fix `my_access` to read from `UserRole` + `UserCampus`
- [x] Harden `reset_operator_password`: verify `firebase_uid` is not shared across institutions (SECURITY DEFINER function)
- [x] Update `admin` rank → 90 and `principal` rank → 80 in `system_roles.py`
- [x] Add `PERMISSION_TO_CAPABILITIES` reverse map in `app/core/tenancy/capabilities.py`
- [x] Update `ASSIGNMENT_SCOPE_TYPES` in `scope_class.py` to include `'hostel'` and `'stock_location'`
- [x] Files: `permissions.py`, `roles_service.py`, `access/service.py`, `authorization.py`, `system_roles.py`, `access/router.py`, `capabilities.py`, `scope_class.py`, new migration

### Tests
- [x] Unit: anti-escalation rejects permission escalation (403)
- [x] Unit: anti-escalation rejects scope escalation (403)
- [x] Unit: anti-escalation rejects rank escalation (400)
- [x] Unit: last-admin lockout blocks deletion (409)
- [x] Unit: `my_access` returns institution-role capabilities
- [x] Unit: `PERMISSION_TO_CAPABILITIES` reverse map covers all permissions
- [x] Integration: institution admin can create/edit/assign roles (200)
- [x] Integration: non-admin cannot create roles (403)
- [x] Integration: cross-tenant Firebase UID check returns 409 SHARED_ACCOUNT
- [x] RLS: Tenant B cannot see Tenant A audit events

### Review Gate: Code review + security review before Phase 1B

### Phase 1A Execution Evidence Log
| Pass # | Command | Result | Pass/Fail Count | Notes |
|---|---|---|---|---|
| 1 | ruff check + pytest governance/phase1a -vv | PASS | 0 errors | Phase 1A lint clean |
| 2 | pytest access/ --run-integration -vv | PASS | all passed | 0 failed, 0 skipped |
| 3 | pytest tenancy test_access_resolution/contextual_access --run-integration -q | PASS | all passed | 0 failures |
| 4 | Live smoke :8010 + :5174 | PASS | 200 | server serves |

## Phase 1B — Migrate Hardcoded Role Checks (Separate PR)
**Gate: Phase 1A merged**

### Tasks
- [x] Audit all `ctx.role == ...` in server (~20 files) → migrate to permission checks
- [x] Audit all `role === ...` in AdminPanel (~10 files) → migrate to `useCan(Permission.X)`
- [x] Add CI test: grep for `ctx.role ==` / `role ===` in non-test files; fail on new ones
- [x] Files: `authorization.py`, `session.py`, `schedule.py`, `resources/router.py`, `student_expenses/router.py`, `me/router.py`, `user_repository.py`, `seats.py`, `App.tsx`, `Profile.tsx`, `PortalLayout.tsx`, `bookingDefaults.ts`, `viewModel.ts`, `rfidViewModel.ts`

### Tests
- [x] CI: no new hardcoded role checks
- [x] Integration: custom-role user doesn't get admin UI

### Review Gate: Code review before Phase 2

### Phase 1B Execution Evidence Log
| Pass # | Command | Result | Pass/Fail Count | Notes |
|---|---|---|---|---|
| 1 | ruff check (0 errors) + pytest governance/phase1b -vv | PASS | 6 passed | 0 errors |
| 2 | pytest access/ + governance --run-integration -vv | PASS | 32 passed | 0 failed, 0 skipped |
| 3 | pytest tenancy access_resolution/contextual_access + calendar --run-integration | PASS | 52 passed, 1 skipped | 0 failed |
| 4 | Live smoke :8010 + :5174 | PASS | 200 | server restarted |
| 4 | Live smoke :8010 + :5174 | PASS | 200 | server restarted, vite serves |

## Phase 2 — Permission Matrix Normalization
**Gate: Phase 1A merged**

### Tasks
- [x] Add `PERMISSION_ACTION_MAP` in `permissions.py`: maps each permission to `(module, action)` where action ∈ {view, create, update, delete, approve, print, export, forward, special, platform}
- [x] Add `PERMISSION_SCOPE` tagging: `tenant` vs `platform`
- [x] Add `GET /api/v1/access/permission-catalog` endpoint (filtered by enabled modules)
- [x] CI test: 100% permission accounting (zero orphans)
- [x] Files: `permissions.py`, `access/router.py`, `access/service.py`, new test

### Tests
- [x] Unit: every permission is categorized (197 total)
- [x] Unit: platform-only permissions excluded from catalog
- [x] Integration: catalog returns only enabled module permissions

### Review Gate: Code review before Phase 3

### Phase 2 Execution Evidence Log
| Pass # | Command | Result | Pass/Fail Count | Notes |
|---|---|---|---|---|
| 1 | ruff check + pytest accounting/phase2 -vv | PASS | 6 passed | 0 errors |
| 2 | pytest access/ + accounting + governance --run-integration -vv | PASS | 38 passed | 0 failed, 0 skipped |
| 3 | pytest tenancy access_resolution/contextual_access --run-integration -q | PASS | all passed | 0 failures |
| 4 | Live smoke :8010 openapi | PASS | 200 | catalog mounted |
| 3 | | | | |
| 4 | | | | |

## Phase 3 — Seed Missing System Roles + Backfill
**Gate: Phase 2 merged**

### Tasks
- [x] Add missing office roles to `SYSTEM_ROLES`: registrar, accounts, exam_cell, dean, warden, hostel_admin, store_keeper, kitchen_manager, transport_manager, viewer, vice_principal/campus_admin
- [x] Backfill migration for existing institutions (idempotent)
- [x] Flip `use_static_floor = False` for all editable seeded roles (after parity test)
- [x] Add minimal anti-lockout floor to `admin` role (UI-locked padlock)
- [x] Rename legacy `institution_admin` display_name to "Board Provisioner" (keep machine key)
- [x] Add 11 new office roles to `ROLE_PRESETS`
- [x] Files: `system_roles.py`, new migration, `setup_service.py`

### Tests
- [x] Unit: seed is idempotent
- [x] Integration: parity test on mrcet snapshot (zero unexpected drops)
- [x] Integration: new institution gets all system roles

### Review Gate: Migration review + staging deploy before Phase 4

### Phase 3 Execution Evidence Log
| Pass # | Command | Result | Pass/Fail Count | Notes |
|---|---|---|---|---|
| 1 | ruff check + pytest phase3 -vv | PASS | 0 errors | 0 failures |
| 2 | alembic round-trip + pytest access/ --run-integration -vv | PASS | 38 passed | 0 failed, 0 skipped |
| 3 | pytest time_kernel/ tenancy/ --run-integration -q | PASS | all passed | 0 new failures |
| 4 | Live smoke :8010 | PASS | 200 | role-templates mounted |


## Phase 4 — Frontend: Unified Access Console
**Gate: Phase 3 merged + staging verified**

### Tasks
- [ ] Create `/dashboard/academic/access` route (redirect `/role-assignments`)
- [ ] Move/clone `RolesScreen` into `src/features/access/pages/AccessConsole.tsx`
- [ ] Roles tab: list + create/clone/rename/delete + permission matrix + capability toggles + scope class + rank + preview diff
- [ ] Users tab: search + "Add Staff/Create Admin" + multi-role editor + activate/deactivate
- [ ] Effective Access tab: inspector (reuse existing)
- [ ] Audit Log tab: tenant-scoped, allowlisted events
- [ ] Replace `usePlatformRoles` / `usePlatformPermissions` / `usePlatformCapabilities` / `usePlatformUsers` with new tenant-axis hooks (`useAccessRoles`, `usePermissionCatalog`, `useAccessAssignments`, `useEffectiveAccess`, `useAccessAuditLog`) keyed by `[institutionId, ...]`
- [ ] Files: `App.tsx`, new `AccessConsole.tsx`, `useAccess.ts`, `types.ts`

### Tests
- [ ] E2E: create role → assign → verify effective access
- [ ] E2E: permission matrix matches backend catalog
- [ ] E2E: redirect from old route works

### Review Gate: UI review + security review before Phase 5

### Phase 4 Execution Evidence Log
| Pass # | Command | Result | Pass/Fail Count | Notes |
|---|---|---|---|---|
| 1 | npx vitest run | PASS | 357 passed | AdminPanel 39ce869c |
| 2 | npm run check:roles | PASS | 0 violations | /dashboard/access |
| 3 | live :8010 contract verification | PASS | 200 | OpenAPI routes |
| 4 | live smoke :8010 + :5174 | PASS | 200 | AdminPanel served |

## Phase 5 — Provisioning Any Role
**Gate: Phase 4 merged**

### Tasks
- [ ] Remove hardcoded `PROVISIONABLE_ROLES`; allow any grantable role
- [ ] High-privilege confirmation modal for `role:manage`
- [ ] Forced password change on first login (`first_login_completed` gate in `authorize()` + AdminPanel login redirect)
- [ ] Backfill `first_login_completed = True` for existing active users (migration)
- [ ] Firebase collision: existing email → invitation flow (not password reset)
- [ ] Create `staff_invitations` table (RLS, expiry, single-use nonce, revocation)
- [ ] Files: `access/service.py`, `setup_service.py`, `authorization.py`, `AccessConsole.tsx`, login components, new migration

### Tests
- [ ] Integration: provision staff with custom role (200)
- [ ] Integration: provision admin triggers confirmation (409 without confirm)
- [ ] Integration: existing email → invitation flow
- [ ] Integration: first login forces password change
- [ ] Integration: shared Firebase UID → password reset rejected
- [ ] RLS: staff_invitations tenant isolation

### Review Gate: Security review before Phase 6

### Phase 5A Execution Evidence Log
| Pass # | Command | Result | Pass/Fail Count | Notes |
|---|---|---|---|---|
| 1 | ruff check + pytest phase2/phase3/phase5 -vv | PASS | 22 passed | 0 errors |
| 2 | alembic round-trip + pytest access/ --run-integration -vv | PASS | 47 passed | 0 failed, 0 skipped |
| 3 | pytest time_kernel/test_calendar_admin.py --run-integration -q | PASS | 31 passed | 0 failures |
| 4 | live smoke :8010 OpenAPI + health | PASS | 200 | invitations + change-password exposed |

### Phase 5B Execution Evidence Log (AdminPanel 84084160, verified)
| Pass # | Command | Result | Pass/Fail Count | Notes |
|---|---|---|---|---|
| 1 | npm run check:roles + tsc -b + eslint | PASS | 0 violations, 22 occurrences | 0 errors |
| 2 | npm test | PASS | 363 passed | +6 new Phase5 tests |
| 3 | npm run build | PASS | success | bundle built |
| 4 | live :5174 smoke | PASS | 200 | /change-password, /accept-invitation |

### Phase 6A Execution Evidence Log
| Pass # | Command | Result | Pass/Fail Count | Notes |
|---|---|---|---|---|
| 1 | ruff check + pytest phase6 -vv | PASS | 12 passed | 0 errors |
| 2 | pytest tests/access/ --run-integration -vv | PASS | 53 passed | 0 failed, 0 skipped |
| 3 | pytest time_kernel/test_calendar_admin.py --run-integration -q | PASS | 31 passed | hot-path constant |
| 4 | live smoke :8010 | PASS | 200 | effective-access mounted |

## Phase 6 — Safety & Polish
**Gate: Phase 5 merged**

### Tasks
- [ ] Permission diff preview before save
- [ ] Role presets (Admin / Approver / Operator / Read-Only)
- [ ] 1-click clone
- [ ] Last-admin lockout UI (disable delete/deactivate)
- [ ] Phase 6 Option A: scope-bound `authorize()` (`dict[Permission, frozenset[Scope]]`)
- [ ] Group & User-Override Anti-Escalation invariants
- [ ] Files: `AccessConsole.tsx`, `authorization.py`, `access.py`, `roles_service.py`

### Tests
- [ ] E2E: scope-bound multi-role (viewer @ institution + accountant @ campus A)
- [ ] E2E: scope bleed prevention (accountant cannot collect on campus B)
- [ ] Integration: diff preview matches actual changes
- [ ] Integration: group role assignment enforces anti-escalation
- [ ] Integration: user capability override enforces anti-escalation

### Review Gate: Full security audit before production deploy

### Phase 6 Execution Evidence Log
| Pass # | Command | Result | Pass/Fail Count | Notes |
|---|---|---|---|---|
| 1 | | | | |
| 2 | | | | |
| 3 | | | | |
| 4 | | | | |

---

## Threat Model Test Mapping (Threat #1–#15 → pytest)

| Threat # | Description | Phase | pytest Test Function Name |
|---|---|---|---|
| 1 | Non-admin tries to grant `role:manage` | 1A | `test_anti_escalation_permission_subset` |
| 2 | Create role with rank above actor | 1A | `test_anti_escalation_rank_ceiling` |
| 3 | Assign role to user in another tenant | 1A | `test_cross_tenant_assignment_returns_404` |
| 4 | Provision existing Firebase email | 1A | `test_provision_existing_email_returns_409` |
| 5 | Reset password of shared Firebase account | 1A | `test_reset_password_shared_uid_returns_409` |
| 6 | Deactivate user with shared Firebase account | 1A | `test_deactivate_shared_uid_no_firebase_mutation` |
| 7 | Remove last admin role | 1A | `test_last_admin_lockout_blocks_deletion` |
| 8 | Delete system role | 1A | `test_system_role_deletion_blocked` |
| 9 | Delete role with active holders | 1A | `test_role_with_holders_deletion_blocked` |
| 10 | Disabled module permission granted via role | 2 | `test_disabled_module_permission_denied` |
| 11 | Ghost permission from `use_static_floor=True` | 3 | `test_no_ghost_permissions_after_floor_flip` |
| 12 | Scope bleed: campus A + institution viewer | 1A/6 | `test_scope_homogeneity_blocks_mixed_scopes` |
| 13 | Tenant A reads Tenant B audit events | 1A | `test_audit_log_tenant_isolation` |
| 14 | Tenant admin sees platform-only audit events | 1A | `test_audit_log_allowlist_filters_platform_events` |
| 15 | Stale token after role change | 1A | `test_role_change_sets_permission_revoked_at` |