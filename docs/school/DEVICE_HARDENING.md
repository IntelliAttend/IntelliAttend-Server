# Device Provisioning & Binding — Hardening Plan

Date: 2026-07-31
Status: **In progress**
Owner: Device/Infrastructure

## Context

SmartBoard provisioning is fully functional end-to-end (case-insensitive board
IDs, atomic release pipeline, hardware binding, heartbeats). Functional does not
mean sound: a critical review of the auth chain, heartbeat path, and update
pipeline surfaced real correctness, security, and observability gaps. This doc
tracks them and the fix plan.

### Relevant flows (as-built)

1. **Ignition login** — `POST /api/v1/device/register/login`
   (`backend/app/api/v1/device.py:20`). The app signs into Firebase with
   `board_id` → `iasb-<id>@smartboard.intelliattend.com` + system password, sends
   the Firebase ID token in `Authorization`. Server resolves the board and issues
   a 15-minute `board_verification` JWT (`sub=board_id`) via
   `AccountableDeviceService.authenticate_board`
   (`backend/app/services/admin/accountable_device_service.py:23`).
2. **Hardware binding** — `POST /api/v1/device/register/complete`
   (`device.py:57`). Token holder binds a hardware fingerprint to the board.
   `complete_registration` sets `board_profiles.status="active"` **unconditionally**
   and even **auto-creates** a `BoardProfile` row if none exists.
 3. **Heartbeat** — `POST /api/v1/device/heartbeat` (`device.py:85`). Enforces the
    hardware binding: 401 on fingerprint mismatch.
 4. **OTP path — REMOVED.** The SmartBoard registers with **ID + password only**
    (Firebase sign-in → bearer JWT → `complete_registration`). There is no board
    OTP. The old `POST /api/v1/device/register/verify` +
    `verify_registration_otp` + `DeviceVerifyOTPRequest` were dead code and have
    been deleted. (Faculty onboarding and class-initiate OTP flows are unaffected.)

### Trust model (as-built)

- The **system password is the entire trust root**: shown in plaintext in
  AdminPanel, typed by IT at the device. A leaked password lets anyone bind their
  own hardware to a room's board.
- The verification token is a 15-minute **bearer JWT** — anyone holding it can
  complete binding without any further authentication.
- The Firebase `smartboard` role claim in the custom token is cosmetic — RBAC
  derives role from `users.role` (`backend/app/core/security.py:138`). This is
  correct and unchanged.

## Findings

| # | Severity | Finding | Evidence | Status |
|---|---|---|---|---|
| 1 | Critical | Stale Redis `board:hw:*` mismatch returns **401 without consulting the DB** — a legitimately rebound device is blocked up to 24h | `accountable_device_service.py` | **Implemented — cache advisory; DB authoritative (deploy pending)** |
| 2 | Critical | Deactivation is not enforced at the device layer — `complete_registration` sets `status="active"` unconditionally and auto-creates profiles; `authenticate_board` issues tokens to `inactive`/`deactivated` boards | `accountable_device_service.py`; `device.py` | **Implemented — 403s + tier-1 gate (deploy pending)** |
| 3 | Critical | Audit lies: `BOARD_REGISTRATION_COMPLETED` always logged `method="otp_verified"` (hardcoded); the OTP path was unused by the app and **unauthenticated** | `accountable_device_service.py` (old) | **Fixed — OTP path removed, audit truthful** |
| 4 | High | Trust root is a single plaintext password; no 2nd factor, no attestation | — | Accepted (documented decision) |
| 5 | High | Failed board logins are invisible (Firebase sign-in is client-side; zero server telemetry); provisioning has no credential self-test | `security_events` empty; `board_admin_service.provision_board` | **Fix in progress (self-test)** |
| 6 | Medium | Release pipeline sets `minimum == latest` + `force:true` → no canary, no staged rollout; AutoUpdater never downgrades → no fleet rollback | `.github/workflows/auto-deploy.yml`; `auto_updater.dart` | Phase 2 |
| 7 | Medium | Update outcomes are not reported to the server (`board_update_logs` empty); devices silently stay stale (S9Y01 sat on 5.5.0+12) | `board_update_logs`; live telemetry | Phase 2 |
| 8 | Medium | All installers are downloaded through the droplet VPS — single point of bandwidth failure | `board.py:1352` (static dir) | Phase 2 |

## Fix Plan — Phase 1 (server correctness, this pass)

### 1. Redis heartbeat cache must be advisory, not authoritative (DONE)

- `record_heartbeat`: cache **match** → fast path (unchanged). Cache **mismatch or
  miss** → fall through to the DB path, which is authoritative. Only a **DB**
  fingerprint mismatch returns 401. On success, refresh `board:hw:*` from the DB
  value.
- `_purge_board_redis` clears `board:hw:*`/presence/session keys on
  `BoardAdminService.delete_board`, `deregister_board`, `reset_board_password`.

### 2. Enforce deactivation at the device layer (DONE)

- `authenticate_board`: `403 BOARD_DISABLED` if `users.auth_status == "disabled"`,
  `not is_active`, or soft-deleted; `403 BOARD_DEACTIVATED` if the existing
  `BoardProfile.status` is `inactive`/`deactivated` (no token issued).
  `reset` boards stay eligible for a token (re-registration after password reset).
- `complete_registration`: `403` for disabled/deleted users and for
  `inactive`/`deactivated` profiles (no resurrection). On successful binding,
  set `users.auth_status = "active"` so a reset/deregistered board can re-register.
- `POST /register/login` now uses a tier-1 board gate (`_board_auth`:
  `get_authenticated_user` + explicit `role == "board"`) instead of
  `role_checker(["board"])`. This fixes the reset/re-register deadlock (a pending
  board was previously blocked before it could ever re-register) while
  service-layer checks keep disabled boards out.

### 3. Truthful audit + remove the dead OTP path (DONE)

- **Board OTP flow removed entirely**: `/register/verify` route, the
  `verify_registration_otp` service method, and the `DeviceVerifyOTPRequest`
  schema are deleted. Board registration is ID + password only.
- The verification JWT carries `method: "login_token"` from `authenticate_board`;
  `complete_registration` logs the real method (default `"token"`). No hardcoded
  `otp_verified`.

### 5. Provisioning-time credential self-test

- New `FIREBASE_WEB_API_KEY` setting. After `create_user` in `provision_board`,
  perform an Identity Toolkit `signInWithPassword` with the generated password.
  If the key is unset, log a warning and skip (self-test is best-effort, never
  blocks provisioning on missing config). On sign-in failure, fail provisioning
  with a clear error so IT can never ship a board that cannot log in.

### Tests

- `tests/test_registration_flow_simulation.py` (32 passing):
  - `test_a2` (inactive board) expects `403 BOARD_DEACTIVATED` (was: token issued).
  - `test_c4` (new): stale Redis cache + valid DB binding → heartbeat OK + cache
    corrected; `test_c3` DB mismatch → 401.
  - New: `test_a6/a7` disabled/deleted user → 403; `test_a8` token carries
    `method=login_token`; `test_b10/b11` deactivated/disabled complete → 403;
    `test_b12` reset board re-registers + reactivates; `test_b13` audit
    `method=login_token` (never `otp_verified`).

## Fix Plan — Phase 2 (update pipeline, deferred)

- **Staged rollout**: pipeline should publish `rollout_percentage` < 100 and
  `minimum_version` < `latest_version` (optional upgrade) by default, escalating
  to forced/100% only for hotfixes.
- **Update telemetry**: boards report update attempts/outcomes to the server
  (`board_update_logs`); surfaced in AdminPanel.
- **Download topology**: boards fetch the GitHub release asset directly (or CDN);
  keep the server proxy for AdminPanel only.

## Out of scope (accepted risks)

- Single-password trust root / no attestation (finding 4) — acceptable kiosk
  threat model; revisit if devices are exposed outside trusted rooms.
- Deactivated-board DB hygiene (`IASB-X6H0W` probe binding) — clean up in a
  separate maintenance pass.
