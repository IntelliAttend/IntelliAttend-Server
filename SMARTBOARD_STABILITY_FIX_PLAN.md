# SmartBoard Stability Fix Plan — Context, Root Cause, Implementation Checklist

> **Purpose:** Persistent context + implementation plan so no diagnosis or fix is lost.
> **Owner:** IntelliAttend engineering
> **Created:** 2026-09-25
> **Repos involved:** `IntelliAttend-Server` (FastAPI, production `school-main`), `IntelliAttend-SmartBoard` (Flutter desktop app).
> **Production server:** `root@68.183.83.100` (`Intelliattend-Titan-Server`), API container `intelliattend-api-prod` (port 8000, uvicorn `--workers 4 --ws-ping-interval 0`), Redis `intelliattend-redis-prod`, PostgreSQL 16 `intelliattend_school`.

---

## 1. Executive summary of the incident

Two user-visible failures on SmartBoards:

1. **"Hardware authentication credentials rejected by authority server."**
   - Client-side message (`IntelliAttend-SmartBoard/lib/core/errors/auth_exceptions.dart:20`), thrown in `token_manager.dart:166` when **Firebase Identity Toolkit** rejects the board's stored `board_email`/`board_password` during hard re-auth (used when refresh-token rotation fails).
   - Firebase audit (project `intelliattend-a2564`): 44 board accounts, **0 disabled**. But 5 accounts have **never signed in** (`IASB-W7XCE`, `IASB-LWSSH`, `IASB-HG8JX`, `IASB-DD2NP`, `IASB-4L2TU`); the first 3 are `status='active'` in `board_profiles` with zero heartbeats. Their stored password never matched Firebase → this exact error.

2. **"Session expired or not yet created. Please generate a new PIN."**
   - Server message: `session_engine.py:148` (HTTP 410) / `session_engine.py:209` + `board.py:1086` (404 "Session not found").
   - The server **already closed/deleted the session** before the board submitted attendance or ended it, so the board shows this error and retries every ~15 s (42× terminate 404 + 22× submit 404 seen on 2026-09-24).

**It is NOT a storage/memory problem.** Redis 2.25 MB / 512 MB, 221 keys, no eviction. 2,603 sessions all CLOSED, 135 in last 4 days.

---

## 2. Root cause #1 — session auto-termination of live classes

Chain (evidence from production logs + DB on 2026-09-24):

1. SmartBoard skips HTTP heartbeat when WS is connected (`heartbeat_service.dart:184-206`, `if (_wsConnected) … return;`). Only the HTTP heartbeat writes the `board_heartbeats` table.
2. Server stale-board monitor `board_runtime.py::check_stale_boards()` judges liveness **only** from `board_heartbeats.last_heartbeat_at`, threshold `STALE_THRESHOLD_SECONDS = 2100` (35 min), runs ~every 30 min, and **force-terminates** any bound session (`session_engine.end_session(force=True)`).
3. Board WS connections are unstable: every board drops + reconnects every ~15–45 s (code 1005 = abnormal close). Counts in ~20 h: LL1XE 232/241, HDDF4 230/257, QWNXU 206/207, WF3F6 202/228, PM41W 195/230, DXJKG 182/216. Result: only 6–179 DB heartbeats per board over 3 days (a healthy 15-s cadence would be ~10,000).
4. Consequence: any session lasting >35 min on a WS-connected board gets auto-killed. Confirmed `submitted_at IS NULL` force-closes:
   - `3f826f…` room_4101 — 54 min
   - `d3ca6b…` room_4108 — 57 min
   - `ffc957…` room_4215 / board `IASB-3WJ3H` — killed **54 s** after creation (`stale board=IASB-3WJ3H auto-terminated … (no heartbeat 2100s)`)
   - plus 9 more sessions since 2026-09-18.
5. After the kill, board submit/terminate → 404 "Session not found" → board shows the "Session expired / generate a new PIN" error.

Contributing server config flaw:
- **Dockerfile CMD runs uvicorn with `--ws-ping-interval 0`** → server sends no WS ping frames → half-open/dead WS connections are never detected or closed server-side.

Contributing bug:
- **Redis WRONGTYPE (160× on 2026-09-24):** `unified_ws.py:472,532` call `runtime_state_store.get(f"session:{session_id}")` (string GET) on keys written as **HSET** (`session:{id}`) → `WRONGTYPE`; board WS resolve fails to read expected_count. Fix = use `get_session_state(session_id)` (hgetall). Note `session:state:{section_id}` and `session:auth:{session_id}` ARE strings and must keep using `get()`.

---

## 3. Root cause #2 — Firebase credential rejection + token expiry

- Refresh-token rotation fails → fallback hard re-auth with stored `board_email`/`board_password` → Firebase rejects → "credentials rejected".
- `AuthInterceptor.onRequest` swallows `InvalidCredentialsException` (logs, proceeds without auth) → board never recovers on its own; needs operator login.
- Mass board swap on **2026-09-21** (~30 deactivated, new boards registered into same rooms) is where old-password/new-account mismatches were born.
- **191 × `WS AUTH FAILED: Token expired`** on 2026-09-24 (189 with the same token, ~109 s past expiry, retried every ~2 s) — board reconnect path presented a token the refresh loop failed to rotate (clock-skew `TimeSyncService` + WS flapping).

---

## 4. Implementation checklist (todos)

### Server code fixes (primary)
- [x] Write this plan document.
- [x] **FIX 1 — Stale-board monitor must not kill live sessions.**
  - File: `backend/app/services/board_runtime.py::check_stale_boards()`.
  - Added `_board_is_alive()` helper: before terminating, checks Redis `presence:board:{board_id}` (TTL 300, refreshed on WS ping) OR `board:heartbeat:{board_id}` (TTL 2700, HTTP heartbeat). If alive → skip termination (log INFO). Truly dead boards still terminate after keys expire.
  - Verification: `ruff check` pass; mypy adds 0 new errors; `_board_is_alive` logic unit-tested.
- [x] **FIX 2 — WS presence TTL refresh on ping.**
  - Status: **already implemented + deployed** (`unified_ws.py:728-735` refreshes `presence:board:{board_id}` TTL 300 on every `ping`). Verified — no code change needed.
- [x] **FIX 3 — Re-enable server WS pings.**
  - File: `backend/Dockerfile:35` — `--ws-ping-interval 0` → `--ws-ping-interval 10 --ws-ping-timeout 30`.
- [x] **FIX 4 — Redis WRONGTYPE.**
  - File: `backend/app/api/v1/unified_ws.py:472,532` — `runtime_state_store.get(f"session:{session_id}")` → `runtime_state_store.get_session_state(session_id)` (hgetall). Only removed lines in the diff are these two — no collateral changes.
  - `get(f"session:state:{...}")` (line 441) and `get(f"session:auth:{...}")` (session.py:501) left as-is (STRING keys).
- [x] **FIX 5 — `/metrics` auth (monitoring blind spot).**
  - `backend/main.py::MetricsAuthMiddleware` now supports exact IPs AND CIDR ranges via new `_ip_allowed()` static helper. `_ip_allowed` logic unit-tested (8 cases).
  - `backend/.env.example` documents `METRICS_ALLOWED_IPS=172.18.0.0/16,172.17.0.0/16`.
  - `monitoring/prometheus/prometheus.yml` target → `intelliattend-api-prod:8000` (docker bridge DNS).
- [x] **FIX 6 — (verify) `join_session` WS handler.**
  - Already implemented locally (uncommitted) + present in deployed code. Now formatted and part of this change set.

### SmartBoard code (secondary)
- [x] Reviewed — **no SmartBoard code change required for the primary fix.** `_cleanup()` correctly calls `HeartbeatService.setWsConnected(false)` on disconnect, so boards resume HTTP heartbeats when WS drops. WS reconnect churn (code 1005) is network-level (school Wi-Fi ↔ DigitalOcean) and is neutralized by FIX 1 + FIX 3 server-side.
- [ ] Optional hardening (deferred): increase `pongTimeout` / add reconnect jitter if churn persists after deploy.

### Ops / data remediation
- [x] **Prevention guardrail (server code):** `BoardAdminService.delete_board()` now takes `purge_firebase: bool = False`. Firebase account is KEPT by default (soft-delete only → restorable via `reset_board_password`); `purge_firebase=True` is required to actually delete the Firebase account (bricks the device). v2 admin router `DELETE /boards/{id}` accepts `?purge_firebase=true` with a warning log.
- [x] **Staleness alert:** `check_stale_boards()` now logs a WARNING for every silent board (age in seconds + last heartbeat), even with no bound session — catches login-screen-stuck boards early.
- [x] **Fleet audit script:** `backend/scripts/audit_board_firebase.py` — verifies every active board's Firebase account exists / enabled / email matches; exit 1 on active mismatches, 2 on deactivated-only. Run `python scripts/audit_board_firebase.py`.
- [x] **SmartBoard client message:** `token_manager.dart` now distinguishes `EMAIL_NOT_FOUND`/`USER_NOT_FOUND`/`USER_DISABLED` → "Board login account no longer exists or is disabled. Please re-register this board with administration." (`dart analyze` clean).
- [x] **Ops rule documented:** `AGENTS.md` — "SmartBoard lifecycle ops rule": never purge Firebase on delete; use `set_board_active(False)` → `deregister_board()` → `reset_board_password()` → `delete_board(purge_firebase=False)` in that order.
- [ ] Re-provision the 5 never-signed-in board accounts (`W7XCE`, `LWSSH`, `HG8JX`, `DD2NP`, `4L2TU`); deactivate dead boards so they stop claiming rooms. Run the audit script first.
- [ ] Re-key/rotate passwords for the 2026-09-21 swapped boards to match stored board passwords.
- [ ] Verify boards are powered on (no heartbeats since 2026-09-24 15:48 IST as of 2026-09-25 09:46 IST).

### Verification / deploy
- [x] `ruff check` passes on all changed files; `ruff format` applied; `py_compile` OK; mypy adds 0 new errors (25 pre-existing baseline untouched).
- [x] New unit tests added: `backend/tests/test_smartboard_stability_fixes.py` — **14/14 pass in CI** (3 CI jobs red on the base branch are pre-existing: baseline mypy errors since 2026-09-14, timezone-regression tests since 2026-09-21, CodeQL toolcache download error).
- [x] **Deployed to production 2026-09-25:** feature → PR #66 → `school-dev` → PR #67 → `school-main` → `deploy-do.yml` success (guard passed, deploy job success).
- [x] **Post-deploy prod steps done:** `METRICS_ALLOWED_IPS=172.18.0.0/16,172.17.0.0/16` applied via `docker compose -p intelliattend-prod up -d --no-deps api` (docker restart does NOT re-read .env); Prometheus reloaded.
- [x] **Prometheus target regression fixed** (PR #68/#69): Prometheus runs with host networking and cannot resolve the compose DNS name; repo `prometheus.yml` target is `172.17.0.1:8000` (permitted by the CIDR allowlist). **Prometheus target UP.**
- [x] **Fleet audit run (2026-09-25):** 426 boards — **0 active problems**; 395 deactivated boards flagged (historical churn, no action needed).
- [x] **SmartBoard client PR #63 merged** to `school-main` (explicit re-register message) → Auto-Deploy builds installer; boards pick it up on next auto-update.
- [x] Post-deploy verification: 0 WRONGTYPE, 0 stale auto-terminations since deploy. (No boards dialing in at verification time, Fri ~11:00 IST — likely powered off.)
- [ ] Remaining ops (team/on-site): 3 active-but-silent boards (`W7XCE` room_4213, `LWSSH` room_4210, `HG8JX` room_4009B) have never-signed-in Firebase accounts — enter credentials on-device, `reset_board_password`, or `set_board_active(False)` to retire. Also confirm boards power on (none connected since 2026-09-24 15:48 IST).

---

## 5. Key files & line references

- Server:
  - `backend/app/services/board_runtime.py:20,89-148` — stale monitor.
  - `backend/app/api/v1/unified_ws.py:472,532,728-735,749-789` — WRONGTYPE callers + presence refresh + join_session.
  - `backend/app/api/v1/board.py:337-480` — heartbeat endpoint, `board:heartbeat:{id}` TTL 2700.
  - `backend/app/services/runtime_state_store.py:44-70,407-429` — `get_session_state` (hgetall) vs `get` (string).
  - `backend/app/services/session_engine.py:137-191,200-309` — `transition()` 410, `end_session()` 404.
  - `backend/Dockerfile:35` — uvicorn CMD `--ws-ping-interval 0`.
- SmartBoard:
  - `lib/core/errors/auth_exceptions.dart:17-25` — "credentials rejected" message.
  - `lib/core/auth/token_manager.dart:152-168` — hard re-auth.
  - `lib/services/heartbeat_service.dart:182-207` — WS-connected heartbeat skip.
  - `lib/services/websocket_service.dart:388-525,1012-1028` — reconnect + pong watchdog.

## 6. Metrics to watch after fix

1. `WRONGTYPE` log count → should drop to 0.
2. `BoardManager: stale board … auto-terminated` → should no longer fire for boards with fresh Redis presence.
3. `WS AUTH FAILED: Token expired` → should drop.
4. `/metrics` scrape 200 OK.
5. Sessions with `submitted_at IS NULL` while status CLOSED → should stop appearing for normal classes.