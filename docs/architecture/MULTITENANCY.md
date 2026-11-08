# Multitenancy foundation

Status: **draft for review** · Branch: `feature/multitenancy-foundation` · Owner: platform
Supersedes: nothing · Related: [`MULTITENANCY_ROUTE_INVENTORY.md`](./MULTITENANCY_ROUTE_INVENTORY.md)

This document is the contract for running IntelliAttend as a multi-school platform. It records the
decisions, the invariants that follow from them, and the order of work. Code that violates an
invariant is a bug even if it passes tests.

---

## 0. How to use this

- **New endpoint?** It must be classified in the route manifest (see §8) and satisfy §3.
- **New tenant-owned table?** It must carry `institution_id` unless §3 I2 says otherwise.
- **New "a school wants it different"?** It resolves to a module add-on, a typed config key, or a
  role — never a code branch (D4).
- **Reviewing a PR?** §3 is the checklist.

---

## 1. Measured baseline (2026-11)

Everything below is measured against `school-dev` at the time of writing, not estimated.

| Area | Measurement |
|---|---|
| Model classes | 50 total; **21** carry `institution_id`; **22** reach a tenant only through a parent FK; **6** have no tenant path at all (`bus_*` ×5 and `media_push_sessions`); 1 is the tenant registry itself (`institutions`) |
| Query sites | **434** `select(` call sites; **14** use `ScopeBuilder` |
| Hand-written tenant filters | **372** `institution_id` references in `app/` |
| Route operations | **288** (284 HTTP + 4 WebSocket): **243** guarded by `authorize()`, **12** by a custom dependency, **33** with no dependency at all |
| RLS | Migration `0037` enables RLS on **31** tables; the session-variable listener is **commented out** (`main.py:71`); no dedicated non-owner DB role exists in any migration |
| Tenant lifecycle | `institutions.status` is **never read** by the auth flow |
| Hardcoded single tenant | **12** `mrcet` literals in `app/`, plus `DEFAULT_INSTITUTION`, a `"mrcet_001"` fallback, and tenant derivation from the email domain |
| Identity | Single Firebase project; `users.email` is **globally unique**; `authorize()` falls back to lookup by email, then by roll number |
| Cache | Redis keys are not tenant-namespaced (`timetable:`, `doc:`, `manifest:`, `session:`, `board:`); one Redis with `allkeys-lru` |
| Jobs | `period_alert_service._scan_upcoming_periods()` scans **all** `TimetableSlot` rows and uses server-local date/UTC |
| Migrations | 52 Alembic revisions |

Conclusion: the schema is *tenant-shaped*, the enforcement is *single-tenant*. The project is
therefore primarily an enforcement and proof problem, not a data-modelling problem.

---

## 2. Decisions

### D1 — Isolation model: shared schema, tenant discriminator (pool)

All tenants share one database and one schema; every tenant-owned row carries `institution_id`.

Rejected: schema-per-tenant (52 migrations × N schemas for no gain over RLS) and
database-per-tenant (connection-pool and migration multiplication).

Escape hatch: `institutions.isolation_mode` may be `pool` or `dedicated`. A dedicated tenant gets its
own database without changing the application, because the application never assumes a shared
database — it assumes *a* database with one tenant. Build this column in Phase 1; implement the
dedicated path only when a customer pays for it.

**Consequence to internalise:** in the pool model the application layer is the security boundary.
RLS only catches bugs; it does not make the system safe on its own.

### D2 — Enforcement at the application layer, RLS as a write-integrity backstop

- Application: one data-access chokepoint that scopes reads and stamps writes (§6).
- Database: RLS enabled with `WITH CHECK` so a bug cannot write another tenant's row; reads are
  additionally filtered as defence in depth.
- The application must connect as a **non-owner** role (`app_rw`) and the tables must use
  `FORCE ROW LEVEL SECURITY`, otherwise RLS is silently a no-op.

### D3 — Entitlements are data, not code

A school buys *modules*. Module definitions live in code (so they ship with the deploy); activation
lives in the database (`institution_modules`). No deployment per school, no code fork per school.

### D4 — Configuration over forks

Every "our school is different" request must resolve to exactly one of:

1. an **add-on module** (a distinct capability with its own tables and UI),
2. a **typed config key** (validated against a schema, tenant-scoped),
3. a **role/permission** (a different actor, not a different system).

If it fits none of those, it is a product decision. It is *not* a tenant customisation. This rule
belongs in `AGENTS.md` so it survives the next five customer conversations.

### D5 — Modular monolith, module boundaries enforced at router registration

Keep one deployable. Enforce module boundaries in `main.py` so a module can be extracted later
without an archaeology project. No microservices now.

### D6 — Identity: Firebase custom claims; no heuristic tenant resolution

- Firebase custom claims carry `tenant_id` and `role`.
- Token claim must equal the user row's `institution_id`; a mismatch is a `403`, never "use the DB
  value".
- Delete the email and roll-number fallback paths in `authorize()`. They are a cross-tenant
  impersonation vector and cannot survive multiple schools.

### D7 — Failure semantics

| Situation | Response | Why |
|---|---|---|
| Resource exists in another tenant | `404 NOT_FOUND` | A `403` confirms the ID exists — an enumeration oracle |
| Tenant lacks the module (whole surface) | `403 MODULE_NOT_ENABLED` | No resource is disclosed; helps the client hide the UI |
| Tenant suspended / archived | `403 TENANT_SUSPENDED` | Clear, actionable, distinct from account state |
| Token tenant ≠ user tenant | `403 TENANT_MISMATCH` | Fail closed, log as a security event |

---

## 3. Invariants

- **I1 — Tenant ownership is explicit.** Every tenant-owned table has `institution_id NOT NULL` and a
  FK to `institutions`. Tables that intentionally do not are listed in §3.1 with a reason.
- **I2 — Reads are scoped or declared.** Every `SELECT` over tenant data is tenant-scoped
  automatically, or the handler is explicitly marked `@platform_level`. There is no third state.
- **I3 — Writes are stamped, never trusted.** `institution_id` is set by the data-access layer from
  the request context. A client-supplied `institution_id` is ignored (and logged) on writes.
- **I4 — No heuristic tenant resolution.** No inference from email domain, roll number, request
  host, or "the only tenant in the DB". Tenant comes from the verified token claim, cross-checked
  against the user row.
- **I5 — `super_admin` is the only cross-tenant role.** Cross-tenant access is audited with actor,
  tenant(s), route, and timestamp. School `admin` is institution-scoped, full stop.
- **I6 — Module gating happens at registration,** not per-handler, so a new route in a gated module
  cannot accidentally ship ungated.
- **I7 — No per-tenant code branches.** No `if institution_id == ...`, no per-school settings files.
- **I8 — Shared infrastructure is namespaced.** Redis keys are `t:{institution_id}:...`; WebSocket
  rooms are `t:{institution_id}:...`; background jobs iterate entitled tenants.
- **I9 — Time is tenant-local.** Jobs and "today"/"now" logic use the tenant's timezone, not the
  server's.

### 3.1 Intentional exceptions (must be justified in the manifest)

| Table | Reason |
|---|---|
| `institutions` | It is the tenant registry |
| `bus_devices`, `bus_trips`, `bus_boardings`, `bus_tap_events`, `bus_positions` | **Not an exception — a gap.** These have no tenant path and must gain `institution_id` before transport is sold to a second school |
| `media_push_sessions` | **Not an exception — a gap.** No FK to a tenant, user or board; only `created_by` as a bare string. Must gain `institution_id` before `media_push` is sold |

---

## 4. Module catalog

Derived from the route surface and the client apps. `requires` is a hard dependency enforced at
activation time.

| Module | Requires | Backend surface | Client apps |
|---|---|---|---|
| `attendance_core` | — | sessions, attendance, timetable, sections, faculties, students, enrollments | Faculty, Student, Parent |
| `smartboard` | `attendance_core` | board profiles, config, hydration, updates, WS, telemetry | SmartBoard |
| `admin_console` | `attendance_core` | admin/principal/HOD management and reports | AdminPanel |
| `notifications` | `attendance_core` | notifications, preferences, WhatsApp mappings | Parent, Faculty |
| `transport` | — | bus devices, trips, boardings, positions | BusUnit |
| `campus_perimeter` | `attendance_core` | perimeter scan/gatepass (routes not yet in this backend) | Watchman |
| `syllabus` | `admin_console` | curriculum, units, topic completion | AdminPanel, Faculty |
| `resources` | — | resource library, push-to-board | Faculty, Student, SmartBoard |
| `media_push` | `smartboard` | media push sessions | AdminPanel, SmartBoard |
| `leaves` | `attendance_core` | leave requests and approvals | Faculty, Student |

### Bundles

| Bundle | Modules | Notes |
|---|---|---|
| **Lite** | `attendance_core` + `smartboard` | Setup surfaces enabled in the API, hidden in the admin UI; ops-assisted provisioning |
| **Core** | `attendance_core` + `admin_console` | Attendance captured by faculty; no boards assumed |
| **Complete** | all modules | Plus add-ons à la carte |

`smartboard` is not standalone: a board cannot render without sections, a timetable grid and faculty
allocations. Model this as a dependency, never as a second small app.

---

## 5. Entitlement model

```sql
institution_modules (
  institution_id  TEXT NOT NULL REFERENCES institutions(id),
  module_code     TEXT NOT NULL,
  enabled         BOOLEAN NOT NULL DEFAULT TRUE,
  plan_code       TEXT NULL,
  config          JSONB NOT NULL DEFAULT '{}',   -- module-scoped, schema-validated
  activated_at    TIMESTAMPTZ NOT NULL,
  expires_at      TIMESTAMPTZ NULL,
  PRIMARY KEY (institution_id, module_code)
)
```

- Module codes are a `StrEnum` in code, with a manifest declaring `requires`, `client_apps`,
  `setup_surfaces`, and `is_addon`. The DB stores only activation.
- Resolution: once per request, into `AuthContext.modules: set[str]`, cached at
  `t:{institution_id}:entitlements` and invalidated on change.
- Enforcement: `Depends(require_module("transport"))` at `include_router` time (I6).
- Expiry: `expires_at` in the past means disabled; a nightly job flips state and notifies.
- Bootstrap: `GET /api/v1/tenant/bootstrap` returns `{modules, branding, timezone, config}` so every
  client hides surfaces instead of hardcoding assumptions.

**Boundary rule:** entitlements are coarse and commercial; feature flags (e.g. `BoardConfig.flags`)
are fine-grained and experiential. A purchased module must never live in `flags`, and a UX toggle
must never live in `institution_modules.config`.

---

## 6. Target request lifecycle

```
Firebase ID token
  → verify signature/expiry
  → read claims: uid, tenant_id, role
  → load user row by firebase_uid
  → assert claim.tenant_id == user.institution_id            (403 TENANT_MISMATCH)
  → assert institution.status == 'active'                    (403 TENANT_SUSPENDED)
  → load entitlements → AuthContext.modules
  → install tenant context (contextvar)
  → acquire connection, SET LOCAL app.current_institution_id
  → handler → TenantRepository scopes reads, stamps writes
  → commit (RLS WITH CHECK as final gate)
```

Data-access chokepoint:

```python
class TenantRepository:
    # reads: with_loader_criteria injects institution_id == ctx.tenant_id
    # writes: before_flush stamps institution_id, rejects mismatches
    # no tenant in context and not @platform_level → raise TenantContextMissing
```

`@platform_level` is an explicit opt-out, enumerated in the route manifest, and audited.

---

## 7. Route classification

Every operation is one of:

| Class | Meaning |
|---|---|
| `tenant` | Scoped by `institution_id`; the default |
| `platform` | Cross-tenant; `super_admin` only; audited |
| `public` | No tenant data (health, docs, public branding) |
| `device` | Authenticated by device credential (bus pairing secret) |
| `ticket` | Authenticated by a short-lived ticket (board WebSocket) |

Current state (see the [inventory](./MULTITENANCY_ROUTE_INVENTORY.md)): **45** operations are not
guarded by `authorize()` and therefore need an explicit class before Phase 2 can close.

---

## 8. Phase plan

| Phase | Work | Exit criteria |
|---|---|---|
| **0 — Contract** | This document; route inventory; manifest skeleton | Reviewed and merged |
| **1 — Foundation** | Schema completion (23 parent-FK models reviewed, 5 transport tables fixed); `institution_id NOT NULL`; composite indexes; backfill `mrcet`; delete all heuristic tenant resolution; `institutions` becomes real (slug, timezone, isolation_mode, status) | Single-tenant production behaviour unchanged; `mrcet` is a proper tenant |
| **2 — Enforcement** | `TenantRepository` / tenant context; fail-closed default; route manifest; Firebase claims; delete email/roll fallbacks | Cross-tenant test suite green; every route classified |
| **3 — Backstop** | `app_rw` non-owner role; `FORCE ROW LEVEL SECURITY`; `SET LOCAL` per transaction; `WITH CHECK`; staging soak | Deliberate leak test blocked by the database |
| **4 — Infra** | Redis prefixes; WS room tenancy; per-tenant jobs with failure isolation; tenant timezone | Two tenants run side-by-side with no cross-talk |
| **5 — Entitlements** | Module manifest, `institution_modules`, `require_module`, `/tenant/bootstrap` | A tenant can be onboarded with a strict module subset |
| **6 — Platform** | Onboarding API, suspend/archive/decommission, quotas, per-tenant credentials | School #2 onboarded through the API only |
| **7 — Modules** | Transport and perimeter brought to tenant standard | Each add-on module passes the same suite |

Phase 5 is deliberately small and additive; it may ship before Phase 3 if the Lite tier is needed
commercially sooner.

---

## 9. Open decisions

1. **Board-only provisioning** — in-product wizard or fully ops-assisted?
2. **Admin-only attendance capture** — faculty mobile app, or no capture at all?
3. **Commercial model** — per-module expiry/subscription, or one-time toggles?
4. **Client addressing** — `{slug}.domain` subdomains or tenant selection at login?
5. **Design partner** — which school is tenant #2, and what is its real module mix?
6. **Transport timing** — this quarter or later? It needs its own migration track.
7. **`mrcet`** — stays tenant #1 in the pool, or becomes `isolation_mode='dedicated'`?

---

## Appendix A — Known hazards (fix before onboarding tenant #2)

1. `authorize()` falls back to email, then roll number. Cross-tenant impersonation vector.
2. `users.email` is globally unique — two schools cannot both have `principal@…`.
3. `app/core/rls.py` installs session variables in `after_begin` on a **sync** `Session`; disabled
   because it broke async sessions. Do not re-enable it as-is.
4. `slot_definition_service.DEFAULT_INSTITUTION = "mrcet"` and the `"mrcet_001"` fallback in
   `api/v1/admin_config.py` silently bind writes to one tenant.
5. `ConfigService.resolve_tenant_id()` derives a tenant from the email domain and defaults to
   `"mrcet"` — delete it.
6. `period_alert_service` scans all timetable slots globally with server-local time.
7. `board_profiles` has no `institution_id`; board identity currently reaches a tenant only through
   `users`.
8. `bus_*` tables have no tenant path and `bus_devices.device_uid` is globally unique. `media_push_sessions` has no tenant path at all — only a bare `created_by` string.
9. Redis document cache keys (`doc:`, `manifest:`, `timetable:`) are not tenant-scoped.
10. `institutions.status` is never enforced, so suspension is not real today.
