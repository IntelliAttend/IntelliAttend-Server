# Multitenancy foundation

Status: **draft for review** · Branch: `feature/multitenancy-foundation` · Owner: platform
Supersedes: nothing · Related: [`MULTITENANCY_ROUTE_INVENTORY.md`](./MULTITENANCY_ROUTE_INVENTORY.md),
[`INSTITUTION_MODEL.md`](./INSTITUTION_MODEL.md)

This document is the contract for running IntelliAttend as a multi-school platform. It records the
decisions, the invariants that follow from them, and the order of work. Code that violates an
invariant is a bug even if it passes tests.

---

## Architecture at a glance

IntelliAttend runs as a **modular monolith on one pooled PostgreSQL database**. Three concerns are
deliberately kept separate; conflating them is what turns five schools into five products.

```
                         ISOLATION          ENTITLEMENT         VARIATION
                      "whose data?"      "what did they buy?"  "how do they want it?"
                        institution_id       module_code          config keys
```

Eight client apps, one deployable, one database:

```
+------------------------------------+
|  8 client apps                     |
|  Faculty Student Parent Admin      |
|  SmartBoard BusUnit Watchman       |
+------------------------------------+
                  |
                  v
+------------------------------------+
|   FastAPI  (modular monolith)      |
|   auth / tenancy spine             |
|   attendance smartboard admin ...  |
+--------+------------------+--------+
         |                  |
         v                  v
+-----------------+  +-----------------+
| PostgreSQL      |  | Redis           |
| pooled, 1 schema|  | t:{tenant}:*    |
+-----------------+  +-----------------+
```

Identity comes from Firebase custom claims (`tenant_id`, `role`) — see §6 for the full request path.
The web console for the `mrcet` tenant lives at **`mrcet.intelliattend.app`** and resolves to that
tenant by hostname; every non-browser client uses `api.intelliattend.app` (§8).

Tenants are rows, not deployments. A school that demands physical separation gets its own database
and nothing in the application changes (D1).

---

## 0. How to use this

- **New endpoint?** It must be classified in the route manifest (see §7) and satisfy §3.
- **New tenant-owned table?** It must carry `institution_id` unless §3.2 lists it as an exception.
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
| Tenant lifecycle | `institutions.status` **is** read by the auth flow: seven states, and only `active` plus the three pre-live states may sign in. The state machine lives in `app/core/tenant_lifecycle.py` |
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

```
  mrcet.intelliattend.app ───┐
                             ├──▶ FastAPI (one deployable, modular monolith)
  api.intelliattend.app ─────┘         │
                                       ├──▶ PostgreSQL (pooled, one schema)
                                       │       └── escape hatch:
                                       │           isolation_mode = 'dedicated'
                                       │           → own database, same code
                                       └──▶ Redis (t:{tenant}:* keys and rooms)
```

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

### D8 — Addressing: subdomain per tenant for the web, one API host for everything else

- Default web address is `{slug}.intelliattend.app` — e.g. **`mrcet.intelliattend.app`**.
  `api`, `www`, `app`, `admin`, `staging`, `api-staging`, `status` and `mail` are reserved labels
  and never tenant slugs.
- Every non-browser client (mobile apps, SmartBoards, bus units) uses the single
  `api.intelliattend.app` host. Physical devices must never depend on a per-tenant DNS name.
- **A hostname may *look up* a tenant before login; only the token may *authorize* one after
  login.** Host header → `institution_domains` → public branding only; authorization still comes
  from the `tenant_id` claim (§6).
- Vanity domains (`attendance.mrcet.ac.in`) are an optional paid add-on: CNAME plus TXT
  verification, TLS issued on demand.
- Mobile clients bind a tenant explicitly (school code at first launch), never by inferring it from
  the email domain — that is the heuristic I4 forbids.

Schemas, edge configuration and onboarding: §8.

### D9 — Naming: environment in the resource name, humans keep the slug

- **The database is named `intelliattend_<env>`**: `intelliattend_prod`, `intelliattend_staging`,
  `intelliattend_dev`, `intelliattend_test`. `intelliattend_school` names a tenant, not the
  platform, and is retired.
- **Four roles, one job each.** `intelliattend_owner` (schema owner, DDL and Alembic),
  `intelliattend_app` (runtime, RLS-bound, never the table owner), `intelliattend_readonly` (BI),
  `intelliattend_backup` (`pg_dump`). The API must never connect as the owner: if it does, `FORCE
  ROW LEVEL SECURITY` is a self-imposed promise rather than a boundary.
- **`id` is opaque, `slug` is human, `name` is display.** `institutions.id` is an immutable
  identifier (ULID or UUID); `slug` is the DNS and support handle (D8); `name` is free text.
  Human-typed primary keys are how one college ended up with both `mrcet` and `mrcet_001`.
- **One name per concept.** `PUBLIC_BASE_URL` only — delete `SERVER_PUBLIC_URL`. `intelliattend-api`
  only — delete `spatial-auth-backend` and `titan-*`. Settings are read from `settings`, never from
  `os.environ`, so every knob appears in one place.

Privilege matrix, identifier rules and the production cut-over: Appendix B.

---

## 3. Invariants

- **I1 — Tenant ownership is explicit.** Every tenant-owned table has `institution_id NOT NULL` and a
  FK to `institutions`. Tables that intentionally do not are listed in §3.2 with a reason.
- **I2 — Reads are scoped or declared.** Every `SELECT` over tenant data is tenant-scoped
  automatically, or the handler is explicitly marked `@platform_level`. There is no third state.
- **I3 — Writes are stamped, never trusted.** `institution_id` is set by the data-access layer from
  the request context. A client-supplied `institution_id` is ignored (and logged) on writes.
- **I4 — No heuristic tenant resolution.** No inference from email domain, roll number, request
  host, or "the only tenant in the DB". The one permitted host lookup is an exact match against
  `institution_domains`, and it selects *branding only* — authorization always comes from the
  verified token claim, cross-checked against the user row (D8).
- **I5 — `super_admin` is the only cross-tenant role.** Cross-tenant access is audited with actor,
  tenant(s), route, and timestamp. School `admin` is institution-scoped, full stop.
- **I6 — Module gating happens at registration,** not per-handler, so a new route in a gated module
  cannot accidentally ship ungated.
- **I7 — No per-tenant code branches.** No `if institution_id == ...`, no per-school settings files.
- **I8 — Shared infrastructure is namespaced.** Redis keys are `t:{institution_id}:...`; WebSocket
  rooms are `t:{institution_id}:...`; background jobs iterate entitled tenants.
- **I9 — Time is tenant-local.** Jobs and "today"/"now" logic use the tenant's timezone, not the
  server's.

### 3.1 How tenancy is carried in the data model

`institution_id` is denormalised onto every tenant-owned table rather than resolved by join at query
time — joins are exactly the thing that gets forgotten.

```
institutions  <- tenant registry (slug, timezone, status, isolation_mode)
 |
 +-- users --+-- student_profiles --+-- enrollments *
 |           |                      +-- attendance_records *
 |           +-- faculty_profiles -- faculty_pins *
 |           +-- board_profiles * -- board_heartbeats *, board_drift_logs *
 |
 +-- departments -- programs -- sections -- timetable_slots *
 |                              +-- attendance_sessions -- attendance_summaries *
 |
 +-- slot_definitions        (per-school timetable grid)
 +-- calendar_days           (per-school calendar; renamed from institution_holidays in 0048,
 |                            adds kind / follows_day / scope)
 +-- institution_modules     (entitlement)

 *  no institution_id today; reaches a tenant only via a parent FK
 !  no tenant path at all: bus_devices, bus_trips, bus_boardings,
    bus_tap_events, bus_positions, media_push_sessions
```

### 3.2 Intentional exceptions (must be justified in the manifest)

| Table | Reason |
|---|---|
| `institutions` | It is the tenant registry |
| `bus_devices`, `bus_trips`, `bus_boardings`, `bus_tap_events`, `bus_positions` | **Not an exception — a gap.** These have no tenant path and must gain `institution_id` before transport is sold to a second school |
| `media_push_sessions` | **Not an exception — a gap.** No FK to a tenant, user or board; only `created_by` as a bare string. Must gain `institution_id` before `media_push` is sold |

---

## 4. Module catalog

Derived from the route surface and the client apps. `requires` is a hard dependency enforced at
activation time.

| Module | Requires | Status | Backend surface | Client apps |
|---|---|---|---|---|
| `attendance_core` | — | shipping | sessions, attendance, timetable, sections, faculties, students, enrollments | Faculty, Admin |
| `admin_console` | `attendance_core` | shipping | operator surface for the academic graph | Admin |
| `examinations` | `attendance_core` | **reserved** | exam calendar, seating, exam-day screen. No routes in this backend yet | Admin, Faculty, SmartBoard |
| `smartboard` | `attendance_core` | shipping | board profiles, config, hydration, updates, WS, telemetry | SmartBoard |
| `media_push` | `smartboard` | shipping | media push sessions. Only meaningful when boards exist | Admin, SmartBoard |
| `notifications` | `attendance_core` | shipping | notifications, preferences, WhatsApp mappings | Parent, Faculty |
| `student_app` | `attendance_core` | shipping | student phone. Off for K-12 tenants who do not issue student devices | Student |
| `transport` | — | shipping | bus devices, trips, boardings, positions. No tenant column yet — do not sell to a second school until that lands | BusUnit |
| `campus_perimeter` | `attendance_core` | **reserved** | watchman placement and crowd control. No routes yet | Watchman |
| `syllabus` | `admin_console` | shipping | curriculum, units, topic completion | Admin, Faculty |
| `leaves` | `attendance_core` | shipping | leave requests and approvals | Faculty, Student |
| `resources` | — | shipping | resource library. Push-to-board still requires `smartboard` | Faculty, Student |
| `store_inventory` | `admin_console` | shipping | item masters, opening stock, purchase/issue, returns, indents, planning | Admin, Store Keeper |
| `hostel_seats` | `admin_console` | shipping | hostels, rooms, seats, occupancy, transfers, reservations | Admin, Warden |

The registry in code is `app.core.tenancy.entitlements`. A module code that is not in that enum
does not exist. Status `reserved` means the slot is named so later work has a place to land;
`validate_activation` refuses to sell it until routes exist.

**Timetable shape is not a module.** Period count, Saturday working, exam-week grids and
department overrides are variation: typed settings resolved down the scope chain
(`INSTITUTION_MODEL.md` §4). Selling "timetable customization" as a module would fork the
academic engine.

### Plans

A plan is a sale preset. It expands into module codes **once, at activation**. Routers never
branch on the plan name. A later deploy that adds a module does not grant it to tenants who
already bought the plan; an operator activates that module, or applies the plan again.

| Plan | Adds, on top of the plan above | What the buyer gets today |
|---|---|---|
| **Campus Core** | `attendance_core`, `admin_console`, `examinations` | Sessions, timetable, people, the operator console. Examinations is deferred until it ships. No boards, no bus, no student phone, no watchman |
| **Smart Campus** | `smartboard`, `media_push` | Campus Core plus the classroom board and the features that exist only because a board is in the room |
| **Campus Enterprise** | every module in the catalog | Smart Campus plus notifications, student app, transport, syllabus, leaves, resources, and — when they ship — examinations and the watchman app |

Anything in a higher plan can also be sold alone, provided its `requires` set is present.
`transport` has no dependency: a fleet-only customer is a valid sale and is not a Campus Core
tenant, because they have no academic graph.

`smartboard` is not a product by itself. A board cannot render without sections, a timetable
grid and faculty allocations. That is a dependency, not a second small app.

### What "off" means

Disabling a row in `institution_modules` hides that module's routes. It does not delete the
module's tables. Turning the module back on returns the same rows. Tenant decommission is a
separate, explicit operation. A module toggle is not a data-loss event.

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

Definitions ship with the deploy; activation changes per sale:

```
  code: module registry (ships with the deploy)
    Module.SMARTBOARD   requires attendance_core, apps [SmartBoard]
            │
            │  joined with
            ▼
  DB: institution_modules                        (changes per sale)
    mrcet | smartboard | enabled
    mrcet | admin      | enabled
    acme  | transport  | enabled
            │
            ▼  resolved once per request, cached at t:{tenant}:entitlements
  AuthContext.modules = {attendance_core, smartboard}
            │
            ├──▶ include_router(..., require_module("x"))    one line per module
            └──▶ GET /api/v1/tenant/bootstrap  → clients hide surfaces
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

Three gates, three different failure modes. Each one fails closed.

```
Client (Firebase ID token)
  |
  v
+--------------------------------------------------------------+
| 1  verify token      -> claims { uid, tenant_id, role }      |
| 2  load user         -> by firebase_uid (no email fallback)  |
| 3  tenant check      -> claim.tenant_id == institution_id    |
| 4  tenant status     -> institutions.status == 'active'      |
|                      |   (or a pre-live state: provisioning /    |
|                      |    configuring / validating - the school  |
|                      |    is still building itself and must be  |
|                      |    able to sign in to configure. The     |
|                      |    three off states - suspended,         |
|                      |    exiting, archived - are refused.)     |
| 5  entitlements      -> ctx.modules = {...}                  |
| 6  DB scope          -> SET LOCAL app.current_institution_id |
+--------------------------------------------------------------+
  |    any failure above -> 403, no query issued
  v
+--------------------------------------------------------------+
| TenantRepository                                             |
|   SELECT          inject institution_id == ctx.tenant_id     |
|   INSERT/UPDATE   stamp institution_id, reject mismatches    |
|   no tenant ctx   raise, unless @platform_level              |
+--------------------------------------------------------------+
  |    a missed WHERE fails here (exception or empty result)
  v
+--------------------------------------------------------------+
| PostgreSQL  FORCE ROW LEVEL SECURITY   (app_rw, non-owner)   |
|   USING      institution_id = current_setting(...)           |
|   WITH CHECK institution_id = current_setting(...)           |
+--------------------------------------------------------------+
       a missing INSERT column is rejected by the database
```

| Gate | Catches | Fails by |
|---|---|---|
| Claims check | a token for the wrong school | 403 before any query |
| `TenantRepository` | a forgotten `WHERE` among the 434 query sites | exception or empty result |
| RLS `WITH CHECK` | a forgotten `institution_id` on write | database rejects the row |

RLS is not the primary boundary; it is the net that catches bugs, which is why it lands in Phase 3.

Data-access chokepoint:

```python
class TenantRepository:
    # reads: with_loader_criteria injects institution_id == ctx.tenant_id
    # writes: before_flush stamps institution_id, rejects mismatches
    # no tenant in context and not @platform_level → raise TenantContextMissing
```

`@platform_level` is an explicit opt-out, enumerated in the route manifest, and audited.

### 6.1 Target code layout

```
backend/app/core/tenancy/
    context.py        # TenantContext contextvar + fail-closed accessor
    manifest.py       # every route classified: tenant|platform|public|device|ticket
    entitlements.py   # Module enum, requires-graph, resolver, cache
    repository.py     # TenantRepository: scope reads, stamp writes
    errors.py         # TenantContextMissing, TenantMismatch, ModuleNotEnabled

backend/alembic/versions/
    xxxx_institution_modules.py
    xxxx_institution_columns.py   # backfill + NOT NULL + composite indexes
    xxxx_force_rls.py             # app_rw role, FORCE, WITH CHECK

backend/tests/tenancy/
    test_cross_tenant.py          # tenant A token + tenant B ids -> 404
    test_route_manifest.py        # unclassified route fails the build
    test_entitlements.py          # module off -> 403 on the whole surface
```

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

## 8. Addressing and domains

### 8.1 The rule

> A hostname may look up a tenant before login. Only the token may authorize one after login.

A hostname is an explicit, unique mapping in `institution_domains`, not a guess. A user who logs in
at the wrong school's address gets `403 TENANT_MISMATCH`, never another school's data.

### 8.2 Hostname model

| Purpose | Pattern | Example | Ops cost |
|---|---|---|---|
| Admin console (default) | `{slug}.intelliattend.app` | **`mrcet.intelliattend.app`** | zero — wildcard DNS + wildcard TLS |
| API (all clients) | `api.intelliattend.app` | one host, always | zero |
| Vanity domain (paid) | whatever the school owns | `attendance.mrcet.ac.in` | on-demand TLS + verification |
| Mobile / boards / bus units | `api.intelliattend.app` | fixed | zero |

Reserved labels, never usable as slugs: `api`, `www`, `app`, `admin`, `staging`, `api-staging`,
`status`, `mail`.

### 8.3 Per client surface

| Client | Finds its tenant by | Why |
|---|---|---|
| AdminPanel (web) | hostname → `GET /api/v1/tenant/resolve`, then login | branded URL; the browser has a host |
| Faculty / Student / Parent / Watchman | explicit school code at first launch, remembered | mobile apps have no useful host; no email-domain inference (I4) |
| SmartBoard | provisioning: `board_profiles` row + Firebase account | a board on a school LAN must not depend on DNS or renew certificates |
| BusUnit | device credential scoped to `institution_id` | same reason |

**Never give boards or bus devices per-tenant hostnames.** School networks have flaky DNS and the
devices cannot repair themselves; one stable API host is the only workable option.

### 8.4 Resolution flow (admin web)

```
Browser: mrcet.intelliattend.app
   |
   v
GET /api/v1/tenant/resolve        (public, no PII, rate-limited)
   |  Host header -> institution_domains -> tenant
   v
{ tenant_id, name, logo, modules, timezone }     <- branding only
   |
   v
Firebase login  ->  token with tenant_id claim
   |
   v
API: claim.tenant_id == user.institution_id ?    <- authorization
```

### 8.5 Schema

```sql
ALTER TABLE institutions
  ADD COLUMN slug VARCHAR(40) NOT NULL UNIQUE;

CREATE TABLE institution_domains (
  id             TEXT PRIMARY KEY,
  institution_id TEXT NOT NULL REFERENCES institutions(id) ON DELETE CASCADE,
  domain         TEXT NOT NULL UNIQUE,           -- lowercase, no scheme, no port
  is_primary     BOOLEAN NOT NULL DEFAULT FALSE,
  verified_at    TIMESTAMPTZ NULL,
  tls_status     TEXT NOT NULL DEFAULT 'pending', -- pending | issued | failed
  created_at     TIMESTAMPTZ NOT NULL
);
```

The default `{slug}.intelliattend.app` row is written automatically at tenant creation; vanity
domains are inserted as `unverified` until the TXT check passes.

### 8.6 Edge configuration (Caddy)

- One wildcard site for `*.intelliattend.app` — a single certificate covers every future school.
- `on_demand_tls` with an `ask` endpoint backed by `institution_domains`, so a vanity domain only
  receives a certificate after TXT verification.
- CORS must move from the static `CORS_ORIGINS` list to an origin regex covering
  `https://*.intelliattend.app` plus verified vanity domains. The static list breaks at school #2.

### 8.7 Links

OTP, password-reset and notification links are generated against the tenant's primary domain, not
`PUBLIC_BASE_URL`. `PUBLIC_BASE_URL` remains the canonical API host only.

### 8.8 Onboarding

```
super-admin creates tenant -> slug issued -> nothing to do      (wildcard covers it)

tenant buys vanity domain  -> school adds CNAME -> we verify TXT
                           -> tls_status = issued (on demand)
```

### 8.9 Gotchas

1. **Wildcard TLS requires DNS-01.** HTTP-01 cannot issue `*.intelliattend.app`; configure a DNS
   provider plugin (Cloudflare is already the planned DNS for staging).
2. **Email deliverability becomes per-school.** Start with a platform sender and tenant-branded
   links; plan per-tenant SPF/DKIM as a `notifications` module config key (D4).
3. **The Host header is client-controlled.** `/tenant/resolve` must exact-match the domains table
   and return branding only — no user data and no authorization decision.

---

## 9. Phase plan

| Phase | Work | Exit criteria |
|---|---|---|
| **0 — Contract** | This document; route inventory; manifest skeleton | Reviewed and merged |
| **1 — Foundation** | Schema completion (23 parent-FK models reviewed, 5 transport tables fixed); `institution_id NOT NULL`; composite indexes; backfill `mrcet`; delete all heuristic tenant resolution; `institutions` becomes real (slug, timezone, isolation_mode, status); `institution_domains` seeded with the default `{slug}.intelliattend.app`; naming standard applied — `intelliattend_<env>` database and owner/app role split (D9) | Single-tenant production behaviour unchanged; `mrcet` is a proper tenant and resolves at `mrcet.intelliattend.app` |
| **2 — Enforcement** | `TenantRepository` / tenant context; fail-closed default; route manifest; Firebase claims; delete email/roll fallbacks | Cross-tenant test suite green; every route classified |
| **3 — Backstop** | `app_rw` non-owner role; `FORCE ROW LEVEL SECURITY`; `SET LOCAL` per transaction; `WITH CHECK`; staging soak | Deliberate leak test blocked by the database |
| **4 — Infra** | Redis prefixes; WS room tenancy; per-tenant jobs with failure isolation; tenant timezone | Two tenants run side-by-side with no cross-talk |
| **5 — Entitlements** | Module manifest, `institution_modules`, `require_module`, `/tenant/bootstrap` | A tenant can be onboarded with a strict module subset |
| **6 — Platform** | Onboarding API, suspend/archive/decommission, quotas, per-tenant credentials, domain + TLS onboarding | School #2 onboarded through the API only, resolving at its own address |
| **7 — Modules** | Transport and perimeter brought to tenant standard | Each add-on module passes the same suite |

```
Phase 0  contract        ──────────────▶ reviewed and merged
Phase 1  schema          ──────────────▶ mrcet becomes a real tenant
Phase 2  enforcement     ──────────────▶ cross-tenant suite green
Phase 3  RLS backstop    ──────────────▶ leak blocked by the database
Phase 4  infra tenancy   ──────────────▶ two tenants coexist on staging
Phase 5  entitlements    ──────────────▶ subset onboarding works
Phase 6  platform        ──────────────▶ school #2 onboarded via API only
Phase 7  modules         ──────────────▶ transport and perimeter at par
```

Phase 5 is deliberately small and additive. The catalog and `institution_modules` can land
before Phase 3. Route gating waits until a request actually carries the module set.

---

## 10. Open decisions

1. **Board-only provisioning** — in-product wizard or fully ops-assisted?
2. **Admin-only attendance capture** — faculty mobile app, or no capture at all?
3. **Commercial model** — decided: three plans (`campus_core`, `smart_campus`, `campus_enterprise`) plus à la carte modules. Expiry (`expires_at`) is in the table; billing is not. Open only: who is allowed to apply a plan.
4. **Design partner** — which school is tenant #2, and what is its real module mix?
5. **Transport timing** — this quarter or later? It needs its own migration track.
6. **`mrcet`** — stays tenant #1 in the pool, or becomes `isolation_mode='dedicated'`?
7. **Vanity domains** — sell them individually, or include them in Campus Enterprise?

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
10. ~~`institutions.status` is never enforced, so suspension is not real today.~~
    **Fixed.** The auth choke point reads it, the vocabulary is seven states
    (`app/core/tenant_lifecycle.py`), and every move between them is declared.
    `suspended`, `exiting` and `archived` deny sign-in; the three pre-live
    states permit it, because a school still building itself has to be able
    to log in and configure.
11. `CORS_ORIGINS` is a static list — it must become an origin regex covering
    `https://*.intelliattend.app` plus verified vanity domains before school #2.
12. `PUBLIC_BASE_URL` is a single global value used to build links; it must become the canonical API
    host, with user-facing links built from the tenant's primary domain (§8.7).
13. Wildcard TLS for `*.intelliattend.app` requires a DNS-01 solver; HTTP-01 cannot issue it.
14. `institutions.domain` is nullable and non-unique — it cannot serve as the tenant address; the
    `slug` + `institution_domains` model in §8.5 replaces it.
15. A single role owns every table and is also the runtime user, so `FORCE ROW LEVEL SECURITY`
    cannot be proven. Split owner and app before Phase 3 (D9, Appendix B.2).
16. The production database is named `intelliattend_school`, and a stray empty `intelliattend`
    database sits beside it on the same cluster. The name encodes one tenant (D9).
17. The 29 RLS policies from migration `0037` are **boolean gates**, not tenant filters: they test
    `current_setting('app.current_user_role', true) <> ''`, and nothing ever sets that variable
    because the session listener is disabled. A non-owner role therefore sees **zero rows** on all
    29 tables. Production works only because the runtime role owns the tables and so bypasses RLS.
    Do not point `DATABASE_URL` at `intelliattend_app` until Phase 3 ships tenant-scoped policies
    plus per-session `SET LOCAL` (measured 2026-11-08: owner sees 8 slot definitions / 15 sections /
    10,865 enrollments; `intelliattend_app` sees 0 of each).

---

## Appendix B — Naming standard

### B.1 Databases

| Environment | Database | Owner |
|---|---|---|
| Production | `intelliattend_prod` | `intelliattend_owner` |
| Staging | `intelliattend_staging` | `intelliattend_owner` |
| Local development | `intelliattend_dev` | `intelliattend_owner` |
| Automated tests | `intelliattend_test` | `intelliattend_owner` |

Rules: lowercase snake_case, ASCII only, environment always present, one database per environment,
and no tenant name ever appears in a database name.

The suffix is a safety device, not decoration: a seed or migration script pointed at the wrong host
fails with `database "intelliattend_dev" does not exist` instead of running against production.

### B.2 Roles

| Role | Used by | Privileges |
|---|---|---|
| `intelliattend_owner` | Alembic, migrations, schema changes | owns tables; `CREATE/ALTER/DROP`; never used at runtime |
| `intelliattend_app` | the API | `SELECT/INSERT/UPDATE/DELETE`; subject to RLS; no DDL; no `BYPASSRLS` |
| `intelliattend_readonly` | BI and support queries | `SELECT` only |
| `intelliattend_backup` | `pg_dump` | `SELECT` plus sequence access |

> **The runtime switch to `intelliattend_app` is gated on Phase 3.** The 29 RLS-enabled tables
> return zero rows to any non-owner while `app.current_user_role` is unset, because migration
> `0037`'s policies are boolean gates rather than tenant filters (hazard 17). Until Phase 3 ships
> tenant-scoped policies and per-session `SET LOCAL`, the API connects as the owner.

```ini
# application (.env) — interim, until Phase 3
DATABASE_URL=postgresql+asyncpg://intelliattend_owner:<pw>@<host>:5432/intelliattend_<env>

# after Phase 3: the API connects as the non-owner app role
# DATABASE_URL=postgresql+asyncpg://intelliattend_app:<pw>@<host>:5432/intelliattend_<env>
```

```bash
# migrations only (environment variable overrides .env)
DATABASE_URL=postgresql+asyncpg://intelliattend_owner:<pw>@<host>:5432/intelliattend_<env> \
  python -m alembic upgrade head
```

`ALTER DEFAULT PRIVILEGES FOR ROLE intelliattend_owner` grants `intelliattend_app` DML on tables
created by later migrations, so a new table does not need a manual grant.

### B.3 Identifiers

| Thing | Rule | Example |
|---|---|---|
| `institutions.id` | opaque, immutable, never reused | `01JBX…` (ULID) |
| `institutions.slug` | `^[a-z][a-z0-9-]{2,31}$`, reserved labels excluded (D8) | `mrcet` |
| `institutions.name` | free text, display only | `Malla Reddy College of Engineering & Technology` |
| table names | plural snake_case | `attendance_sessions` |
| column names | singular snake_case | `institution_id` |
| Redis keys | `t:{institution_id}:{domain}:{key}` | `t:01JBX…:session:abc` |
| dump files | `intelliattend_{env}_{YYYYMMDD_HHMMSS}.dump` | `intelliattend_prod_20261108_031243.dump` |

### B.4 Configuration variables

One name per concept: `DATABASE_URL`, `REDIS_URL`, `PUBLIC_BASE_URL`, `CORS_ORIGINS`. No
`os.environ` reads outside `app/core/config.py`, and no second name for an existing setting.

### B.5 Production cut-over (one deploy window, about a minute)

```sql
-- API container stopped, no active connections
ALTER DATABASE intelliattend_school RENAME TO intelliattend_prod;
DROP DATABASE intelliattend;                              -- empty leftover
ALTER ROLE intelliattend RENAME TO intelliattend_owner;   -- ownership follows the OID
ALTER ROLE intelliattend_owner NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
```

Then create `intelliattend_app`, `_readonly` and `_backup`, grant per B.2, keep `DATABASE_URL` on
`intelliattend_owner` for now, restart, and confirm `GET /api/v1/health/db` reports
`{"database":"intelliattend_prod","user":"intelliattend_owner"}`. A rename is a catalog change; the
173 MB of data is not rewritten. Flipping the runtime user to `intelliattend_app` is a Phase 3
change, not part of the rename (hazard 17).

### B.6 Local state already applied (2026-11-08)

Database `intelliattend_dev`, owned by `intelliattend_owner`; all four roles exist with the
privileges in B.2. The API currently connects as `intelliattend_owner` and Alembic runs as the
owner at revision `0042`. Verified: `intelliattend_app` cannot create or alter tables, and
`intelliattend_readonly` cannot write.

Also verified, and the reason the runtime role is still the owner: with the app role, 29 tables
returned zero rows (`slot_definitions`, `sections`, `enrollments`, `attendance_sessions`, …).
`slot_definitions` is empty for the app role and has 8 rows for the owner. This is hazard 17, not a
data-loss event — `pg_stat_user_tables` confirms 8 live tuples throughout.

### B.7 Tenant consolidation (applied locally 2026-11-08)

The MRCET pilot was split across two institution rows. `mrcet` held the departments, programs,
sections, rooms, boards and the 4th-year cohort; `mrcet_001` held the 2nd/3rd-year cohorts plus
every attendance session. Neither was a complete tenant: 52,037 attendance records had a `mrcet`
student attached to a session whose faculty belonged to `mrcet_001`.

`backend/scripts/consolidate_tenant.py` performs the merge and is a dry run unless `--execute` is
passed. It reassigns every tenant-scoped row, derives `attendance_sessions`, `board_configs` and
`users` rows that had no tenant, deletes the inert test tenants, and aborts unless these invariants
hold: exactly one institution, no NULL or foreign `institution_id`, no attendance record whose
student and session disagree, and no student attached to another tenant's section.

```bash
DATABASE_URL=postgresql://intelliattend_owner:<pw>@localhost:5432/intelliattend_dev \
  python -m scripts.consolidate_tenant \
    --source mrcet_001 --target mrcet \
    --delete-test-tenants \
    --target-name "Malla Reddy College of Engineering & Technology" \
    --execute
```

The script refuses a non-development database unless `--allow-non-dev` is passed.

Applied result on `intelliattend_dev`: one institution (`mrcet`, code `MRCET`, domain
`mrcet.ac.in`), 2,679 users all in `mrcet`, **1,045 live students** (2nd 349 / 3rd 349 / 4th 347),
0 cross-tenant records, 21 test tenants removed, 0 rows with a NULL tenant. The 1,140 soft-deleted
students from the other eight departments were kept as soft-deleted rows, not purged.

### B.8 Tenant registry and academic metadata (applied locally 2026-11-08)

`institutions` is now a real registry row, not just a name: `slug` (`mrcet`, format-checked),
`timezone` (`Asia/Kolkata`) and `isolation_mode` (`pool`, `dedicated` reserved) join `code`,
`status` and `name`. `institution_domains` holds every hostname: the primary
`mrcet.intelliattend.app` and the legacy `mrcet.ac.in` as an unverified vanity domain.
`institutions.domain` remains for compatibility and is no longer the source of truth.

Migration `0043_tenant_metadata` adds those fields and the domain table. The local copy was sitting
on the `0042` branch point, so `0045_merge_heads` also merges the previously unapplied transport
branch (`0043_transport` → `0044_tap_events`); `alembic upgrade head` has one target again. Those
transport tables still have no `institution_id` (hazard 5).

`backend/scripts/repair_academic_metadata.py` corrected deterministic drift and refuses to commit
unless the invariants hold. Applied on the copy:

| Defect | Rows fixed |
|---|---|
| `student_profiles.enrollment_year` held a graduation year | 634 |
| Live students with NULL program/department despite a section | 5 |
| Sessions with `2026` / `Fall` or empty term | 12 |
| `courses.regulation_code` NULL or `R24A` where the code says R22/R24 | 123 |
| `timetable_slots.slot_definition_id` NULL with an exact time match | 152 |
| `rooms.floor` NULL where the room number encodes the floor | 3 |

What still needs source data or a later phase, and must not be invented:

- `calendar_days` (renamed from `institution_holidays` in `0048`) is empty. The 2026-27 MRCET
  calendar is required before holiday-aware attendance is meaningful.
- 11 of 20 rooms have no coordinates; 708 of 1,045 live students have no date of birth, gender,
  personal email or parent details. That is source data, not a migration.
- `institution_modules` and the code-side module registry are Phase 5. Without them there is no
  entitlement metadata to gate `transport`, `syllabus` or add-ons.
- 42 tables still have no `institution_id`, including `sections`, `programs`, `enrollments`,
  `student_profiles`, `attendance_records`, `timetable_slots` and `board_profiles`. They reach a
  tenant only through a parent FK. This is the Phase 1 schema-completion work (I1).
- `notification_preferences` and `whatsapp_group_mappings` are empty; `attendance_audit`,
  `attendance_decisions`, `audit_logs` and `security_events` have no rows.
- 10 timetable slots do not match the grid by exact start/end time, and 100 sessions have no
  `slot_id`. Three courses (`LIB`, `OVE`, `TUT`) intentionally keep a NULL regulation.

