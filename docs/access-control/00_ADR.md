# ADR-001 — Institution-Level Role & Access Control System

## Status
**Approved** (Architecture Review Board, 2026-12-30). Implementation gated on documentation review.

## Context
IntelliAttend currently has two parallel RBAC surfaces:
1. **Legacy contextual access** — 15 hardcoded personas (`admin`, `principal`, `hod`, …) assigned via `UserRoleAssignment` with hostel/stock-location/campus scoping. No permission grants, no CRUD granularity, no custom roles.
2. **Institution roles** — `InstitutionRole` + `InstitutionRolePermission` + `UserRole` + `RoleCapabilityOverride`, with a full role designer in `RolesScreen.tsx` (super-admin only). Institution admins cannot reach it.

The goal: give Institution Admins full freedom to create roles, provision staff/co-admins, and control every operation (view/create/update/delete/approve/print/export/forward) — while keeping multi-tenant SaaS boundaries airtight.

## Decisions

### D1 — Top Tenant Authority & Rank Tiers
- `admin` (Display Name: **"Institution Admin"**) = **Rank 90**, scope `institution` — undisputed ceiling inside the tenant (below Platform Super Admin = 100). Can create/edit/assign any role including another `admin` (90 ≤ 90) and `principal`.
- `principal` = **Rank 80** (academic/operational head).
- Coarse tiers: `90 = Tenant Admin`, `80 = Executive/Principal`, `70 = Leadership/HOD/Campus Admin`, `50 = Staff/Operator`, `20 = Read-Only/Basic`, `10 = Student`.
- **Anti-Escalation (Two-Door):** `granted_perms ⊆ actor_effective_perms` AND `granted_scope ⊆ actor_scope` AND `target_role.rank ≤ actor_max_rank`.
- Keep legacy machine key `institution_admin` (rank 40) **immutable**; change display name to **"Board Provisioner"** only.

### D2 — `users.role` Coarse Classification
- `users.role` becomes a coarse account classification (`super_admin`, `staff`, `faculty`, `student`, `board`), never used for fine-grained authorization.
- `user_roles` is the sole source of truth for permissions/capabilities.
- **Alembic migration required:** Add `'staff'` to `ck_users_ck_users_role` CHECK constraint before provisioning custom-role users with `users.role = 'staff'`.
- Replacing hardcoded `ctx.role == ...` checks across Server (~20 files) and AdminPanel (~10 files) is a dedicated **Phase 1B PR** with CI regression test.

### D3 — Zero Ghost Permissions
- All editable seeded roles become `use_static_floor = False` (100% DB-authoritative), **including `admin`**.
- Migration order: (1) Backfill missing baseline rows in `institution_role_permissions` → (2) Parity-test on `mrcet` snapshot (zero unexpected permission drops) → (3) Flip `use_static_floor = False` for ALL tenant system roles (`admin` included, `super_admin` excluded).
- Only a minimal, code-enforced anti-lockout floor `ADMIN_ANTI_LOCKOUT_PERMISSIONS = frozenset({ROLE_MANAGE, ACCESS_ASSIGN, USER_MANAGE})` remains non-removable on `admin`, shown with a locked padlock icon in the UI. This floor is enforced independently of `use_static_floor`.

### D4 — Scope-Bleed Prevention (Staged)
- **Phase 1A Guardrail:** Enforce single-scope homogeneity per user (cannot combine institution-scoped role with narrower campus/department-scoped role). Intersect `UserCampus` with role campus scopes (no independent widening). Fix `my_access` to read scopes from `UserRole` + `UserCampus`, not just legacy `UserRoleAssignment`. Extend `user_roles.scope_type` CHECK to include `'hostel'` and `'stock_location'` (Migration 1).
- **Phase 6 Upgrade (Option A):** Full scope-bound permission resolution (`dict[Permission, frozenset[Scope]]`) verified inside `authorize()`.

### D5 — Zero-IDOR API Separation & Audit Log Safety
- Platform Console keeps `/api/v1/platform/institutions/{id}/roles` (super-admin only).
- Institution Admin gets dedicated tenant-axis endpoints under `/api/v1/access/*` (`roles`, `roles/{role_key}`, `assignments`, `permission-catalog`, `effective-access`, `provision`, `audit-log`) deriving `institution_id` exclusively from `ctx.institution_id`.
- Tenant Audit Log filters `platform_audit_events` by RLS `institution_id` AND strict allowlist: `ROLE_*`, `USER_ROLE_*`, `STAFF_PROVISIONED`, `STAFF_REVOKED`, `STAFF_PASSWORD_RESET`, `USER_CAMPUS_UPDATED`.

### D6 — Multi-Tenant Firebase Safety & Forced First-Login Password Change
- **Phase 1A:** Harden `reset_operator_password` to verify `firebase_uid` is not shared across institutions before mutating Firebase (via `SECURITY DEFINER` function or platform-bypass read-only query). Deactivation revokes only tenant-scoped rows + bumps entitlement version.
- **Instant Revocation (Two Mechanisms):**
  - **Role/permission/assignment edits** (`save_role`, `assign_role`, `deactivate_assignment`): Enforced immediately via live DB resolution in `authorize()` (returns `403 INSUFFICIENT_PERMISSIONS` on mismatch). Increment `entitlement_version` and return it in `/me/context` (and/or `X-Entitlement-Version` header) so AdminPanel invalidates its 5-min `useMeContext` cache immediately. **Do NOT set `permission_revoked_at`** (that would force-logout every role holder and lock out the admin editing their own role).
  - **User deactivation / revocation** (`deactivate_user`, `revoke_operator`): Set `is_active = False` + `permission_revoked_at = now()` (`403 AUTHORITY_REVOKED`).
- **Backfill required:** All 19 existing active users have `first_login_completed = False`. Backfill `first_login_completed = True` for existing active users BEFORE enabling the forced password-change gate (Migration 6). Alternatively introduce `must_change_password BOOLEAN NOT NULL DEFAULT FALSE` set `True` only on new temp-password provisioning.
- **Allowlisted endpoints during forced password change:** `/auth/change-password`, `/me`, `/me/context`, `/auth/logout`.
- Phases 1–4 reject already-existing Firebase emails cleanly (409). Phase 5 delivers the full Invitation/Existing-Account Link flow + enforced `first_login_completed` password-change gate.
- **Invitation storage:** New `staff_invitations` table (RLS, expiry, single-use nonce, revocation) — no existing table fits. Added in Phase 5 migration.

### D7 — 100% Permission Accounting & Capabilities
- Add `ROLE_MANAGE` and `USER_MANAGE` alongside `ACCESS_ASSIGN`.
- Map all 197 permissions (195 existing + 2 new) into `(module, action)` across 8 standard actions + `special` + explicit `platform` tag.
- Auto-derive base UI capabilities from granted permissions via reverse map (`PERMISSION_TO_CAPABILITIES`); keep `RoleCapabilityOverride` as optional "Advanced UI Overrides" drawer.
- CI test enforces 100% coverage (zero orphans).

## Consequences
- No new infrastructure except `staff_invitations` table (Phase 5).
- Backward-compatible: institutions without custom roles keep static-map behavior during transition (via `use_static_floor`).
- Phase 1B (hardcoded role check migration) is a separate PR to reduce blast radius.
- Scope-bound `authorize()` upgrade deferred to Phase 6.

## D8 — Strict Vendor Control Plane vs. Customer Tenant Plane Separation

- `institution_roles` holds customer tenant roles only.
- `ck_institution_roles_no_platform_roles` CHECK constraint blocks `role_key = 'super_admin'` and `scope_class = 'platform'`.
- Platform Super Admin resolves exclusively from Vendor Control Plane identity (`users.role == 'super_admin'`, control-plane rank `100`, `/api/v1/platform/*`).
- Two-Door Anti-Escalation (`granted_perms ⊆ actor_perms`, `granted_scope ⊆ actor_scope`) is primary authorization; Governance Tier (`rank`) is strictly a coarse tier ceiling.
