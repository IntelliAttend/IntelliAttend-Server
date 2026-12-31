# Security Invariants — Institution Role & Access Control

## 1. Two-Door Anti-Escalation Rule

A user may create/edit/assign a role **only if ALL three conditions hold**:

1. `granted_permissions ⊆ actor_effective_permissions` — cannot grant a permission you don't hold.
2. `granted_scope ⊆ actor_scope` — cannot widen scope beyond your own.
3. `target_role.rank ≤ actor_max_rank` — cannot create a role above your own rank.

**Enforcement:** `roles_service.save_role()` and `assign_role()` must check all three before committing. Violation → `403 INSUFFICIENT_PRIVILEGES`.

## 2. Last-Admin Lockout Protection

- Block any role edit, role revocation, or user deactivation that would leave **fewer than 1 active user** holding `role:manage` AND `access:assign` AND `user:manage` at `institution` scope, where:
  - `users.is_active = True`
  - `institution_roles.is_active = True`
  - `user_roles.expires_at IS NULL`
- Enforced inside a transaction with row locking (`SELECT ... FOR UPDATE`) to prevent concurrent lockout race conditions.
- Block deletion of the last role that grants all three permissions.
- Block removal of any of the three from the last role that has them.
- **UI:** disable Delete/Deactivate buttons with tooltip "Cannot remove the last admin."

## 3. Single Source of Truth (`use_static_floor`)

- All editable seeded roles: `use_static_floor = False` (100% DB-authoritative), **including `admin`**.
- Migration order: (1) Backfill missing baseline rows in `institution_role_permissions` → (2) Parity-test on `mrcet` snapshot (zero unexpected permission drops) → (3) Flip `use_static_floor = False` for ALL tenant system roles (`admin` included, `super_admin` excluded).
- Only a minimal, code-enforced anti-lockout floor `ADMIN_ANTI_LOCKOUT_PERMISSIONS = frozenset({ROLE_MANAGE, ACCESS_ASSIGN, USER_MANAGE})` remains non-removable on `admin`, shown with a locked padlock icon in the UI. This floor is enforced independently of `use_static_floor`.
- `SYSTEM_ROLES` / `ROLE_PERMISSIONS` is purely the seed template.

## 4. Scope-Bleed Prevention

### Phase 1A Guardrail
- **Single-scope homogeneity:** A user cannot hold an institution-scoped role AND a campus/department-scoped role simultaneously. All roles on a user must share the same effective scope.
- **UserCampus intersection:** `campus_filter_ids()` must intersect `UserCampus` with the user's role-granted campus scopes. No independent widening.
- **`my_access` fix:** Read scope from `UserRole` + `UserCampus`, not just legacy `UserRoleAssignment`.

### Phase 6 Upgrade (Option A)
- Full scope-bound permission resolution: `dict[Permission, frozenset[Scope]]`.
- `authorize()` accepts `target_scope` parameter and checks `(permission, scope) ∈ grants`.

## 5. Zero-IDOR (Institution ID Derivation)

- Institution Admin endpoints under `/api/v1/access/*` derive `institution_id` exclusively from `ctx.institution_id` (never from URL path or request body).
- Platform Console endpoints under `/api/v1/platform/institutions/{id}/roles` require `platform_admin` gate.
- No endpoint accepts `institution_id` as a parameter from the client.

## 6. Multi-Tenant Firebase Safety

### Cross-Tenant Firebase UID Check (SECURITY DEFINER)
- `reset_operator_password` must verify `firebase_uid` is not shared across institutions before mutating Firebase.
- PostgreSQL `FORCE RLS` hides other tenants' rows, so a naive `SELECT count(*) FROM users WHERE firebase_uid = :uid` always returns 1.
- **Solution:** Create a `SECURITY DEFINER` function that bypasses RLS:
```sql
CREATE OR REPLACE FUNCTION count_users_by_firebase_uid(p_uid TEXT)
RETURNS INTEGER AS $$
  SELECT count(*)::integer FROM users WHERE firebase_uid = p_uid;
$$ LANGUAGE sql SECURITY DEFINER;
```
- Or use `SET LOCAL app.current_platform = 'true'` in a read-only platform-bypass session (same pattern as Alembic migrations).
- **RLS integration test:** Tenant B provisions a user with a Firebase UID shared with Tenant A → expects `409 SHARED_ACCOUNT`.

### Provisioning Contract
1. **Brand-new email:** Create Firebase user with temp password + `first_login_completed = False`. Force password change on first login.
2. **Existing Firebase email:** Reject with `409 EMAIL_EXISTS`. Offer invitation flow (user signs in with existing password, accepts join). Never set/reset password.
3. **Deactivation:** Revoke only tenant-scoped rows (`UserRole`, `UserRoleAssignment`, `UserCampus`) + bump entitlement version. Never disable/delete shared Firebase account.
4. **Password reset:** Only reset if `firebase_uid` is unique to this tenant. Otherwise, use invitation flow.

### Forced First-Login Password Change
- `users.first_login_completed` (Boolean, default False) already exists on 19 active users (all `False`).
- **Backfill required:** Set `first_login_completed = True` for all existing active users BEFORE enabling the gate (migration).
- Alternatively: introduce `must_change_password BOOLEAN NOT NULL DEFAULT FALSE`, set `True` only on new temp-password provisioning.
- Backend: block all API access except allowlisted endpoints until `first_login_completed = True` (or `must_change_password = False`):
  - `/auth/change-password`, `/me`, `/me/context`, `/auth/logout`
- AdminPanel: redirect to password-change screen on first login.

## 7. Audit Log Safety

- `platform_audit_events` has RLS policy `tenant_isolation` (institution_id = current_setting or platform bypass).
- Tenant-facing audit log filters by `institution_id` (RLS) AND explicit allowlist:
  - `ROLE_*`, `USER_ROLE_*`, `STAFF_PROVISIONED`, `STAFF_REVOKED`, `STAFF_PASSWORD_RESET`, `USER_CAMPUS_UPDATED`
- Never expose platform-only events (`MODULE_ACTIVATED`, `TENANT_CREATED`, `OPERATOR_PROVISIONED`, etc.) to tenants.

## 8. Permission Accounting Invariant

- Every `Permission` enum member must appear in exactly one of:
  1. Standard 8-action matrix (view/create/update/delete/approve/print/export/forward) per module, OR
  2. "Domain / Special Actions" row per module, OR
  3. Explicitly tagged `platform` (hidden from tenant role designer).
- CI test: `All Permissions == (Matrix + Domain) ∪ (Platform-Only)`. Zero orphans.

## 9. Threat Model & Abuse-Case Matrix

| # | Attack Scenario | Backend Guard | Expected Response |
|---|---|---|---|
| 1 | Non-admin (e.g., Campus Admin without `role:manage`) tries to grant `role:manage` to a lower role | Anti-escalation: granted_perms ⊆ actor_perms. `role:manage` not in actor's effective perms. | 403 `INSUFFICIENT_PRIVILEGES` |
| 2 | Institution Admin creates role with rank 95 (above admin) | Anti-escalation: target_role.rank ≤ actor_max_rank (90). | 400 `INVALID_RANK` |
| 3 | Institution Admin assigns role to user in another tenant | `institution_id` derived from `ctx.institution_id`, not URL. `UserRole.institution_id` stamped from ctx. Cross-tenant target user lookup under RLS returns empty. | 404 `USER_NOT_FOUND` (anti-enumeration) |
| 4 | Institution Admin provisions existing Firebase email | `EmailAlreadyExistsError` → 409. No password mutation. | 409 `EMAIL_EXISTS` |
| 5 | Institution Admin resets password of shared Firebase account | `reset_operator_password` checks `firebase_uid` uniqueness across institutions (SECURITY DEFINER). | 404 `OPERATOR_NOT_FOUND` or 409 `SHARED_ACCOUNT` |
| 6 | Institution Admin deactivates user with shared Firebase account | `revoke_operator` only sets `is_active=False` + `permission_revoked_at`. Never touches Firebase. | 200 (tenant-scoped revocation) |
| 7 | Institution Admin removes last admin role | Last-admin lockout guard blocks (role:manage AND access:assign AND user:manage, is_active, institution_roles.is_active, user_roles.expires_at IS NULL, SELECT FOR UPDATE). | 409 `LAST_ADMIN_LOCKOUT` |
| 8 | Institution Admin deletes system role | `is_system=True` guard blocks. | 409 `SYSTEM_ROLE_LOCKED` |
| 9 | Institution Admin deletes role with active holders | `holders` check blocks. | 409 `ROLE_HAS_HOLDERS` |
| 10 | Disabled module permission granted via role | `module_ceiling()` filters at resolution time. Even if DB has the grant, runtime denies. | 403 `INSUFFICIENT_PERMISSIONS` |
| 11 | Ghost permission from `use_static_floor=True` | After migration, all editable roles have `use_static_floor=False`. Static floor only on anti-lockout set. | Permission not in effective set |
| 12 | Scope bleed: campus A role + institution viewer | Phase 1A: single-scope homogeneity blocks mixed scopes. Phase 6: scope-bound resolution. | 403 `SCOPE_VIOLATION` |
| 13 | Tenant A admin reads Tenant B audit events | RLS `tenant_isolation` policy filters by `institution_id`. | Empty result set |
| 14 | Tenant admin sees platform-only audit events | Allowlist filter on action names. | Events filtered out |
| 15 | Stale token after role change | Live DB resolution in `authorize()` (returns 403 INSUFFICIENT_PERMISSIONS on mismatch). `bump_entitlement_version` increments DB counter; AdminPanel invalidates its 5-min `useMeContext` cache via returned `entitlement_version`/`X-Entitlement-Version`. **Do NOT set `permission_revoked_at`** (that would force-logout every role holder and lock out the admin editing their own role). `permission_revoked_at` is reserved for user deactivation/revocation only (AUTHORITY_REVOKED). | 403 `INSUFFICIENT_PERMISSIONS` |

## 10. Group & User-Override Anti-Escalation

- `InstitutionUserGroup` role assignments: when assigning a role to a group, enforce the same Two-Door Anti-Escalation (permission subset + scope subset + rank ≤ actor). Group members inherit the role's permissions at the group's scope.
- `UserCapabilityOverride` writes: an actor may only set capability overrides for capabilities they themselves hold. Cannot grant a capability they don't have.
- Both paths must call the same anti-escalation validation function as `save_role()` and `assign_role()`.

## 11. Tenant-Safe Audit Log Allowlist

Tenant-facing audit log (`GET /api/v1/access/audit-log`) filters `platform_audit_events` by:
1. RLS `institution_id` (automatic)
2. Explicit action allowlist: `ROLE_DEFINITION_SAVED`, `ROLE_DEFINITION_DELETED`, `ROLE_CAPABILITIES_SAVED`, `ROLE_ASSIGNED`, `ROLE_UNASSIGNED`, `ROLE_CLONED`, `ROLE_RESET_TO_DEFAULT`, `STAFF_PROVISIONED`, `STAFF_REVOKED`, `STAFF_PASSWORD_RESET`, `STAFF_INVITED`, `STAFF_INVITATION_REVOKED`, `STAFF_INVITATION_ACCEPTED`, `USER_CAMPUS_UPDATED` (plus legacy aliases `ROLE_CREATED`, `ROLE_UPDATED`, `ROLE_DELETED`, `ROLE_PERMISSIONS_CHANGED`, `ROLE_CAPABILITIES_CHANGED`, `USER_ROLE_ASSIGNED`, `USER_ROLE_REVOKED`)

Never expose: `MODULE_ACTIVATED`, `TENANT_CREATED`, `OPERATOR_PROVISIONED`, `TENANT_TRANSITION`, `API_TOKEN_CREATED`, or any platform-only event.

## 12. Two-Plane Separation

- `ck_institution_roles_no_platform_roles` on `institution_roles`.
- `institutions` is a platform registry table (readable for login/slug resolution).
- Module ceiling enforced on role save (`MODULE_NOT_ENABLED`) and list (`module_ceiling`).
