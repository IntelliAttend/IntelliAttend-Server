# Backend Security Remediation — 2026-12-17

Scope: QE-007 tenant isolation (allocations/rooms/departments), QE-002 WebSocket tickets,
QE-012 board firmware uploads, Firebase token revocation. Frontend repos were not modified;
required coordinated client changes are listed under "Deployment / client contract".

## 1. Tenant scoping rules (trusted context source)

- The ONLY trusted tenant identity is `AuthContext.institution_id`, resolved by
  `authorize()` from the authenticated user row (+ tenant-claim check in
  `resolve_tenant_context`). Client-supplied `institution_id` (body or query)
  **never** widens scope: allocation/room/department routers derive the tenant
  from `ctx`, reject mismatches with `403 TENANT_MISMATCH`, and deny tenant-less
  principals (platform admins have no tenant) with `403 TENANT_REQUIRED`.
- Reads/mutations go through `scope_select()` (fail-closed when no TenantContext)
  plus the router-derived tenant on writes. Cross-tenant ids therefore return the
  same 404 as nonexistent ids (no existence leak).
- Creates stamp the trusted tenant (`AllocationService.create_allocation(data,
  institution_id=…)`, `RoomService.create_room(…, institution_id=…)`,
  `DepartmentService.create_department(…, institution_id=…)`; the old hard-coded
  `"mrcet"` department fallback is gone). The allocation **count** query is now
  scoped exactly like the items query.
- Referenced rows must belong to the caller's tenant: allocation faculty/course/
  section/regulation and room department are validated with scoped queries on
  create (and faculty/department on update) → `*_NOT_FOUND` (404).
- Accounts module already scoped via `_tenant(ctx)` — verified, unchanged.
- Known residual (pre-existing, not changed here): room/department **primary keys
  are global strings** (e.g. generated `ENG-101`), so two tenants cannot reuse the
  same id; a cross-tenant PK collision surfaces as an integrity error. Namespacing
  ids per tenant is a schema/data migration — tracked as follow-up, not done here.

## 2. WebSocket ticket contract (QE-002)

New module: `app/core/websocket_tickets.py`. Endpoints:
`POST /api/v1/websocket/ticket` (all clients) and `POST /api/v1/board/websocket/ticket`
(board-only, now gated like the main endpoint).

Request: authenticated Bearer call (never log the ticket). Body (optional):
`{"session_id": str|null, "purpose": "web"|"board"|null}`.
Default purpose: `board` for board/smartboard/SMARTBOARD_DISPATCH principals
(legacy Flutter flow), else `web`.

Response: `{"ticket", "url": "<WS_BASE_URL>/ws?ticket=…", "expires_in": 120,
"purpose", "role"}`.

Ticketpayload (Redis, TTL 120s): `{v:2, user_id, uid, role (caller's REAL role),
tenant_id ("" for platform), purpose, session_id, exp, board_id (board only)}`.
Single-use via `GETDEL` at redemption. Redemption (`/ws`, legacy section endpoint,
board + session endpoints) validates expiry + purpose, re-resolves the principal
from the DB, and requires role+tenant to still match — fail closed (1008) otherwise.
Legacy pre-v2 board tickets are accepted only as board-purpose (migration window).

**Bearer tokens in WebSocket URLs are no longer accepted anywhere**
(main `/ws` and legacy `/api/v1/websocket/section/{id}` are ticket-only;
board/session endpoints already were).

### Required coordinated client changes (NOT done in this change)
- **AdminPanel:** in `websocketService._acquireTicket`, POST body must become
  `{session_id, purpose: "web"}`, and production must set `VITE_WS_AUTH=ticket`
  **in the same coordinated rollout** as this backend deploy. Until then the
  panel's default (token-in-URL) will be rejected by the new backend — deploy
  backend + panel together, or keep panel on the old backend first.
- **Mobile (Parent/Faculty apps):** legacy section endpoint now needs a
  `purpose:"web"` ticket (role student) minted the same way; old token-in-URL
  clients must update before this backend ships to their environment.
- **SmartBoard Flutter:** no change needed (tickets already used; defaults to
  board purpose for board principals).

## 3. Firmware upload validation (QE-012)

`BoardUpdateService.upload_update` now enforces, server-side, for BOTH the
admin (`POST /api/v1/board/upload-update`) and CI (`/ci-upload`) paths:
- size: streamed read capped at 50 MiB (`413 FIRMWARE_TOO_LARGE`), non-empty;
- type: filename must end `.exe` **and** content must be a PE binary
  (`MZ` + `PE\0\0` at `e_lfanew`) — extension/MIME alone never trusted;
- version: strict token `^\d+(\.\d+){1,3}(\+\d+)?$` (≤32 chars) before it is
  used in any filename; resolved path must stay inside the updates dir;
- writes are atomic (temp file in-dir + `os.replace`) for both the updates dir
  and the static copy; if the manifest DB write fails, installed files are
  removed (no orphan serveable firmware);
- `GET /download-update/{filename}` is traversal-safe (basename-only installer
  pattern + resolved-parent check).

Note: Authenticode signature verification is still NOT performed (no cert
chain/tooling in-repo) — PE structure + SHA-256 manifest + admin/CI-key auth
remain; true signature verification is a follow-up requiring product tooling.

## 4. Firebase revocation policy (Finding D)

- `authorize()`'s `_verify_firebase_token` now always performs a
  `check_revoked=True` verification (previously no call site did). Signature/
  expiry still verified on every call (SDK cert cache); the revocation network
  check result is cached **positively only**, keyed by SHA-256(token), for
  `FIREBASE_REVOCATION_CACHE_SECONDS` (default 60, clamped 0–300; 0 disables).
  Revoked/unavailable results are never cached. Worst-case added revocation
  lag = TTL; the DB `permission_revoked_at` stamp in `authorize()` still
  revokes tenant users immediately on top of this.
- Fail-closed: revocation endpoint unavailable → `503` (token NOT accepted);
  revoked → `403`; malformed/expired → `401`.
- Login (`auth_service` ×2) and device optional-auth also pass
  `check_revoked=True` directly (infrequent paths, no cache).
- Watch-out: expect +~1 Google call per token per TTL window per worker;
  monitor auth latency/429s after deploy and tune the env TTL if needed.

## 5. Tests executed (local, ../.venv, sqlite in-memory — no staging/prod)

- NEW `tests/tenancy/test_tenant_write_isolation.py` (7) — trusted stamping,
  forged-id rejection, A↛B list/get/update/delete/GPS, foreign references,
  missing-context denial, router 403s.
- NEW `tests/test_websocket_tickets.py` (8) — role/purpose preservation,
  gates, expiry/malformed, legacy-board-only, redemption + replay + role-change
  + tenant-mismatch (mocked Redis/DB user repo).
- NEW `tests/test_board_firmware_validation.py` (7) — PE accept/reject,
  misleading extension, oversize, version injection, atomic write, cleanup on
  manifest failure, download traversal.
- NEW `tests/core/test_firebase_revocation.py` (5) — checked-once-then-cached,
  revoked→403 uncached, unavailable→503, malformed/expired→401 (mocked SDK).
- Targeted run: **27 passed**.
- Regression run (`tests/tenancy tests/core tests/test_board_attendance_paths.py
  tests/governance tests/accounts`): **exit 0 — 343 passed, 19 skipped**
  (PostgreSQL/fakeredis-gated), 0 failures.
- `ruff check` on all touched files: **clean** (one pre-existing `main.py`
  import-sort finding on HEAD, untouched).

## 6. Deployment & staging verification still required

1. Deploy order: backend (this change) **with** AdminPanel `purpose:"web"` +
   `VITE_WS_AUTH=ticket` and updated mobile clients — or stage backend first
   where web/mobile WS is not yet cut over. Rollback = previous backend image
   (ticket payloads are additive; old tickets expire in 120s).
2. Staging (synthetic tenants): cross-tenant allocation/room/department API
   probes (TC-031/048/051/094 equivalents), web-admin + board ticket connect
   flows, firmware upload valid/invalid, revoked-token login rejection.
3. No schema migration is required for this change.
