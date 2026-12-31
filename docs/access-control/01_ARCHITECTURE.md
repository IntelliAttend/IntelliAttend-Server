# Architecture — Institution-Level Role & Access Control

## 1. 3-Tier Governance Boundary

> **Live hierarchy (v1):** Platform Super Admin → Module Entitlement Ceiling → Institution Admin → Staff. Tier 2 (Organization Owner) is deferred/future roadmap. `institutions` table carries `organization_id` for future org scoping but runtime tenant isolation keys on `institution_id`.

```mermaid
graph TB
    subgraph Platform["Tier 1 — Platform Super Admin (HQ)"]
        PA["/api/v1/platform/institutions/{id}/roles"]
        PS["seed_institution_roles()"]
    end
    subgraph Org["Tier 2 — Organization Owner (Deferred / Future Roadmap)"]
        OA["Org-level oversight (not live in v1)"]
    end
    subgraph Institution["Tier 3 — Institution Admin (School/College)"]
        IA["/api/v1/access/* (tenant-axis)"]
        IR["InstitutionRole + InstitutionRolePermission"]
        UR["UserRole (multi-role, scoped)"]
        RCO["RoleCapabilityOverride"]
        UCO["UserCapabilityOverride"]
        UC["UserCampus"]
    end
    subgraph Enforcement["Runtime Enforcement"]
        Auth["authorize() — permission check"]
        RA["resolve_access() — union + scope"]
        CF["campus_filter_ids() — data scoping"]
        EV["bump_entitlement_version() — token invalidation"]
    end

    PA -->|super_admin only| IR
    IA -->|role:manage / access:assign| IR
    IR --> UR
    UR --> RA
    RCO --> RA
    UCO --> RA
    UC --> CF
    RA --> Auth
    CF --> Auth
    IR -->|record_audit| Audit["platform_audit_events (RLS + allowlist)"]
    IA -->|bump_entitlement_version| EV
```

## 2. Database Schema (Existing Tables Reused)

No new tables required for Phases 1–4. `staff_invitations` table added in Phase 5.

```
institution_roles (institution_id, role_key) PK
  ├── name, description, axis, scope_class, rank
  ├── is_system, is_active, use_static_floor
  └── created_by, updated_by, updated_at

institution_role_permissions (institution_id, role_key, permission) PK
  └── allowed (bool), updated_by

user_roles (id PK, institution_id, user_id, role_key, scope_type, scope_id, expires_at, granted_by)
  └── FK → institution_roles(institution_id, role_key)

role_capability_overrides (institution_id, role_key, capability) PK
  └── allowed (bool), updated_by

user_capability_overrides (institution_id, user_id, permission) PK
  └── allowed (bool)

user_campus (user_id, campus_id, institution_id) PK
  └── is_default, created_by
```

RLS: `tenant_isolation` policy on all tables (institution_id = current_setting or platform bypass).

## 3. Backend Service Layers

```
app/core/tenancy/access.py
  ├── resolve_access()          → EffectiveAccess (permissions + roles + evidence)
  ├── _resolve_access_core()    → unions permissions across roles + groups + overrides
  ├── module_ceiling()          → filters by bought modules
  └── effective_capability_denies() → capability OFF → permission removal

app/modules/platform/roles_service.py
  ├── list_roles()              → roles + permissions + capabilities + holders
  ├── save_role()               → create/update + permission replace + audit + bump version
  ├── delete_role()             → guard: system roles, holders
  ├── assign_role()             → UserRole row + campus scoping
  ├── save_role_capabilities()  → RoleCapabilityOverride replace + audit + bump version
  └── (NEW) provision_staff()   → any grantable role (Phase 5)

app/modules/access/service.py
  ├── list_assignments()        → UserRoleAssignment (legacy persona) + UserCampus
  ├── create_assignment()       → persona-based, hostel/stock-location scoped
  ├── my_access()               → capabilities + modules for UI (needs fix: union from institution roles)
  └── provision_staff_credentials() → only admission_clerk (needs expansion)
```

## 4. REST API Contract

### Institution Admin endpoints (tenant-axis, institution_id from ctx)

| Method | Path | Permission | Description |
|---|---|---|---|
| GET | `/api/v1/access/roles` | `role:manage` | List roles + permissions + capabilities + holders |
| POST | `/api/v1/access/roles` | `role:manage` | Create role (anti-escalation enforced) |
| PUT | `/api/v1/access/roles/{role_key}` | `role:manage` | Update role + permissions (anti-escalation) |
| DELETE | `/api/v1/access/roles/{role_key}` | `role:manage` | Delete role (guard: system, holders, last-admin) |
| POST | `/api/v1/access/roles/{role_key}/clone` | `role:manage` | Clone role |
| POST | `/api/v1/access/roles/{role_key}/reset-default` | `role:manage` | Reset role to platform default permissions |
| PUT | `/api/v1/access/roles/{role_key}/capabilities` | `role:manage` | Save capability overrides |
| GET | `/api/v1/access/permission-catalog` | `role:manage` | Permission catalog filtered by enabled modules |
| GET | `/api/v1/access/role-templates` | `role:manage` | Curated on-demand role templates filtered by enabled modules |
| GET | `/api/v1/access/assignments` | `access:assign` | List role assignments |
| POST | `/api/v1/access/assignments` | `access:assign` | Assign role to user (scope + campuses) |
| PUT | `/api/v1/access/assignments/{id}` | `access:assign` | Update assignment |
| DELETE | `/api/v1/access/assignments/{id}` | `access:assign` | Deactivate assignment |
| POST | `/api/v1/access/provision` | `user:manage` | Provision staff/admin credentials |
| POST | `/api/v1/access/users/{user_id}/deactivate` | `user:manage` | Deactivate user (tenant-scoped) |
| POST | `/api/v1/access/users/{user_id}/reset-password` | `user:manage` | Reset password (Firebase UID uniqueness check) |
| GET | `/api/v1/access/effective-access?user_id=` | `access:assign` | Inspect effective permissions |
| GET | `/api/v1/access/audit-log` | `role:manage` | Tenant-scoped audit events (allowlisted) |
| GET | `/api/v1/access/users` | `user:view` | Searchable user list |
| GET | `/api/v1/access/hostels` | `user:view` | Hostel scope options |
| GET | `/api/v1/access/stock-locations` | `user:view` | Stock location scope options |
| POST | `/api/v1/access/invitations` | `user:manage` | Create staff invitation (Phase 5) |
| GET | `/api/v1/access/invitations/{token}` | (public) | Accept invitation |
| DELETE | `/api/v1/access/invitations/{id}` | `user:manage` | Revoke invitation |

### Platform Console (unchanged — super-admin only)

| Method | Path | Permission | Description |
|---|---|---|---|
| GET/POST/PUT/DELETE | `/api/v1/platform/institutions/{id}/roles` | platform_admin | Super-admin role management |

### Request/Response Examples

**POST `/api/v1/access/roles` (Create Role)**
```json
Request: {
  "role_key": "junior_cashier",
  "name": "Junior Cashier",
  "description": "Fee collection and receipt printing only",
  "axis": "academic",
  "scope_class": "campus",
  "rank": 50,
  "use_static_floor": false,
  "permissions": {
    "fee:view": true,
    "fee:collect": true,
    "accounts:report:view": true
  }
}
Response 200: { "role_key": "junior_cashier", "saved": true }
Error 403: { "error_code": "INSUFFICIENT_PRIVILEGES", "message": "..." }
Error 400: { "error_code": "INVALID_RANK", "message": "..." }
```

**POST `/api/v1/access/provision` (Provision Staff)**
```json
Request: {
  "email": "ravi@school.edu",
  "name": "Ravi Kumar",
  "role_key": "junior_cashier",
  "campus_ids": ["campus-a"],
  "confirm_high_privilege": false
}
Response 201: {
  "user_id": "usr_abc123",
  "email": "ravi@school.edu",
  "role_key": "junior_cashier",
  "temp_password": "Xk9#mP2$vL",
  "campus_ids": ["campus-a"]
}
Error 409: { "error_code": "EMAIL_EXISTS", "message": "..." }
Error 400: { "error_code": "ROLE_NOT_ALLOWED", "message": "..." }
```

**GET `/api/v1/access/permission-catalog`**
```json
Response 200: {
  "accounts": {
    "view": ["accounts:view", "accounts:dashboard:view"],
    "create": ["accounts:voucher:create"],
    "update": ["accounts:voucher:edit"],
    "delete": [],
    "approve": ["accounts:voucher:approve"],
    "print": ["accounts:vehicle-expense:print", "accounts:fuel:print"],
    "export": ["accounts:cheque:export", "accounts:report:export", "accounts:fuel:export", "accounts:vehicle-expense:export"],
    "forward": [],
    "special": ["accounts:ledger:manage", "accounts:settings:manage", "accounts:cheque:clear", "accounts:cheque:reconcile", "accounts:cheque:submit", "accounts:fuel:manage", "accounts:fuel:approve", "accounts:fuel:cancel", "accounts:vehicle-expense:manage", "accounts:vehicle-expense:approve", "accounts:vehicle-expense:cancel"]
  }
}
```

## 5. Request Authorization Sequence

```mermaid
sequenceDiagram
    participant Client
    participant Auth as authorize()
    participant TA as _resolve_permissions()
    participant RA as resolve_access()
    participant DB as PostgreSQL (RLS)
    participant CF as campus_filter_ids()

    Client->>Auth: Request with Firebase ID token
    Auth->>Auth: Decode token, load User
    Auth->>Auth: Check first_login_completed / must_change_password gate
    Auth->>Auth: If not completed → 403 MUST_CHANGE_PASSWORD (allowlisted endpoints only)
    Auth->>TA: _resolve_permissions(user, tenant, ctx)
    TA->>RA: resolve_access(user_id, role, institution_id, modules, session)
    RA->>DB: _load_assignments (UserRole + groups)
    RA->>DB: _load_role_definitions (InstitutionRole + permissions)
    RA->>DB: _load_user_overrides
    RA->>RA: Union permissions across roles
    RA->>RA: Apply static floor (if use_static_floor)
    RA->>RA: Apply module_ceiling() (filter by bought modules)
    RA->>RA: Apply user overrides
    RA->>RA: Apply capability denies
    RA-->>TA: EffectiveAccess (permissions + roles + evidence)
    TA-->>Auth: sorted permissions list
    Auth->>Auth: Check required permissions present
    Auth->>CF: campus_filter_ids() for data scoping (UserCampus ∩ role campus scopes)
    Auth-->>Client: 200 OK (or 403)
```

## 6. Multi-Tenant Staff/Admin Provisioning Flow

```mermaid
flowchart TD
    A[Institution Admin clicks "Add Staff/Admin"] --> B{Email exists in Firebase?}
    B -->|No| C[High-Privilege Confirmation if role:manage]
    C --> D[Create Firebase user with temp password]
    D --> E[Set first_login_completed = False]
    E --> F[Create User + UserRole + UserCampus in DB]
    F --> G[Show temp password once + force reset on first login]
    B -->|Yes| H[Reject with 409 EMAIL_EXISTS]
    H --> I[Offer Invitation Flow: send email link]
    I --> J[User signs in with existing password]
    J --> K[Accept institution join request]
    K --> L[Create User + UserRole + UserCampus in DB]
    L --> M[No password reset — existing account preserved]

    F --> N[Audit log: STAFF_PROVISIONED]
```

**Note:** High-privilege confirmation happens **BEFORE** creating the Firebase/DB user. If the admin cancels, no user is created.

## 7. Frontend Component Tree

```
/dashboard/academic/access (new route, redirect from /role-assignments)
├── AccessConsole.tsx (tabbed container)
│   ├── RolesTab
│   │   ├── RoleList (system + custom, with is_system badge)
│   │   ├── RoleDesigner (create/clone/rename/delete)
│   │   │   ├── PermissionMatrix (module × 8 actions + domain/special)
│   │   │   ├── CapabilityToggles (auto-derived, advanced drawer)
│   │   │   ├── ScopeClassSelector
│   │   │   └── PreviewDiffModal
│   │   └── RolePresets (Admin/Approver/Operator/Read-Only)
│   ├── UsersTab
│   │   ├── UserSearch
│   │   ├── ProvisionStaffDialog (any role, temp password/invite, campus scoping)
│   │   ├── MultiRoleEditor (add/remove roles + scopes)
│   │   └── ActivateDeactivateToggle
│   ├── EffectiveAccessTab
│   │   └── UserInspector (reuse existing)
│   └── AuditLogTab
│       └── TenantAuditEvents (allowlisted actions only)
```

## 8. State Management
- React Query for server state (new tenant-axis hooks: `useAccessRoles`, `usePermissionCatalog`, `useAccessAssignments`, `useEffectiveAccess`, `useAccessAuditLog`), keyed by `[institutionId, ...]` for safe multi-org switching.
- Local component state for draft role edits.
- `useMeContext` (5-min cache) for current user's capabilities/permissions.
- Entitlement version bump invalidates tokens on role changes.

## 9. Scope Enforcement Model
- **Phase 1A:** Single-scope homogeneity — all roles on a user share one effective scope. `UserCampus` is intersected with role campus scopes. `my_access` reads scope from `UserRole` + `UserCampus`.
- **Phase 6:** Scope-bound permission resolution — `authorize()` checks `(permission, target_scope)` against `dict[Permission, frozenset[Scope]]`.
- Data queries use `campus_filter_ids()` → `UserCampus` table. Phase 1A: intersect `UserCampus` with role campus scopes (no independent widening). Phase 6: scope-bound permission resolution.