# Session Log — 2026-05-22

## L1 In-Memory Cache + Redis Budget Optimization

**Goal:** Reduce Redis command budget consumption (500k monthly limit, free tier Upstash).

**Problem:** Each student scan does HGETALL on `session:{id}`. 60 scans = 60 HGETALLs, 59 wasted.

**Solution:** Two-layer Micro-TTL cache:
- **L1 RAM cache:** `dict[session_id → (expiry, data)]` with 15s TTL. First scan hits Redis, next 59 read from RAM.
- **Pub/Sub invalidator:** `end_active_session()` publishes on `session:events`; every instance's listener purges L1 instantly.
- **Impact:** 59/60 HGETALLs eliminated per class (98%). Daily: ~8,400 commands (down from ~13,120). Monthly: ~184,800 of 500k budget (63% headroom).

**Files:** `backend/app/core/session_cache.py` (new), `backend/app/services/active_sessions_service.py`, `backend/main.py`

---

## WebSocket Redis Backplane (Cross-Instance Broadcast)

**Problem:** Cloud Run multi-instance: Instance A processes scan, Instance B holds SmartBoard WS. In-memory broadcast misses the board.

**Solution:** Redis Pub/Sub backplane on `ws:room:*` and `ws:global:*` channels. `broadcast_to_room()` publishes to Redis; every instance's backplane listener re-broadcasts to local sockets. Falls back to direct broadcast if Redis is unavailable.

**Files:** `backend/app/services/websocket_manager.py` (rewritten), `backend/main.py`

---

## WebSocket Auth: Ticket Pattern (Security)

**Problem:** `wss://...?token=<JWT>` leaks JWTs into Cloud Run access logs (plain text).

**Solution:** Single-use ticket pattern:
1. `POST /api/v1/websocket/ticket` with `Authorization: Bearer <JWT>` → returns `tkt_<32hex>`, 10s TTL
2. Open WS with `?ticket=tkt_...` — server consumes via atomic `GETDEL` (no race window)
3. Logs show only expired opaque hex strings

**Files:** `backend/app/api/v1/websocket.py` (rewritten)

---

## Ad-Hoc Session Board Mapping

**Problem:** `board:session:{board_id}` Redis key was only set for pre-created sessions, not ad-hoc ones. Heartbeat returned `null` session context for boards using ad-hoc sessions.

**Fix:** Added `board_id` parameter to `_post_activation_work()` in `ignition_service.py`. Sets `board:session:{board_id}` with 2h TTL after gather completes.

**Files:** `backend/app/services/ignition_service.py`

---

## Pub/Sub Listener Resilience

**Fix:** Wrapped both `_pubsub_listener` (L1 cache invalidator) and `_redis_backplane_listener` (WS backplane) in `while True / try-except / asyncio.sleep(5)` retry loops. Redis connection drops no longer permanently kill background listeners.

**Files:** `backend/app/core/session_cache.py`, `backend/app/services/websocket_manager.py`

---

## Test Mock Alignment

**Fix:** Changed `test_rate_limit.py` `SESSION_RULES` from `dict[bytes, bytes]` to `dict[str, str]` — matches production `decode_responses=True`. Removed duplicate definition.

**Files:** `backend/tests/test_rate_limit.py`

---

## Documentation

- `docs/architecture/L1_CACHE_ARCHITECTURE.md` (new) — full L1 cache design doc
- `docs/architecture/WEBSOCKET_BACKPLANE.md` (new) — backplane + ticket pattern doc
- `docs/architecture/REAL_TIME_TELEMETRY.md` (updated) — reflects Redis backplane, ticket auth, new data contracts
- `SESSION_LOG.md` (this file) — session log
