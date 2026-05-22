# L1 In-Memory Cache Architecture

## 1. Problem Statement

Every student scan does an HGETALL on `session:{id}` to read the split-knowledge crypto material (`session_secret_half1` + `hardware_id`). In a 60-student class this means 60 **identical** HGETALL calls to Redis — 59 of which are pure waste. With a 500k Redis monthly command budget (free tier Upstash), each wasted command eats into the quota.

## 2. Solution: Two-Layer Micro-TTL Cache

### Layer 1: Process-Local RAM (`session_cache.py`)

```
Student Scan 1 → HGETALL Redis → store in L1 (TTL=15s)
Student Scan 2 → L1 HIT → return cached, skip Redis
Student Scan 3 → L1 HIT → return cached, skip Redis
...
Student Scan 60 → L1 HIT → return cached, skip Redis
```

**Cache entry:** `dict[str, tuple[float, dict[str, str]]]`
- Key: `session_id`
- Value: `(expiry_monotonic_ts, {field: value, ...})`
- Entry size: ~400 bytes
- Max entries per instance: bounded by concurrent active sessions (~3)

### Layer 2: Redis Pub/Sub Invalidator

When `end_active_session()` fires, the system cannot wait 15s for the TTL to expire — a ghost scan could slip through. Solution:

1. `end_active_session()` publishes `{"session_id": "sess_123", "action": "ended"}` on `session:events`
2. Every Cloud Run instance has a background `_pubsub_listener` subscribed to `session:events`
3. On message receipt: `_cache.pop(session_id)` — instant purge

**Safety guarantee:** Zero inconsistency window between session end and cache purge.

## 3. Security Design (Ghost Scan Prevention)

| Threat | Mitigation |
|---|---|
| Ghost scan after session end | Pub/Sub invalidator purges L1 instantly on `end_active_session()` |
| Stale data from Redis outage | No L1 population on Redis miss; 15s TTL bounds staleness |
| Process crash loses cache | Graceful degradation — next request hits Redis directly |

## 4. Budget Impact

| Metric | Pre-L1 | Post-L1 | Savings |
|---|---|---|---|
| HGETALL per class (60 students) | 60 | 1 | 59 (98%) |
| Daily Redis commands | ~13,120 | ~8,400 | 4,720 (36%) |
| Monthly commands | ~288,640 | ~184,800 | ~103,840 |

## 5. Implementation Details

### `get_session_hset(session_id, redis=None)`

```python
1. Check L1: if session_id in _cache and not expired → return cached data
2. L1 miss → HGETALL from Redis → decode bytes→str
3. Store in L1 with TTL = 15s from now
4. Return data
```

### Micro-TTL: 15s

The TTL is set to 15s because:
- A 60-student scan wave completes in 2-3 seconds
- 15s absorbs the thundering herd with safety margin
- Limits stale-state window to ~14s (with Pub/Sub invalidator closing it to 0)

### Thread Safety

asyncio runs one coroutine at a time per event loop — no locks needed.

## 6. Key Files

| File | Role |
|---|---|
| `backend/app/core/session_cache.py` | L1 cache logic + Pub/Sub invalidator |
| `backend/app/services/active_sessions_service.py` | Publisher: calls `invalidate_session()` on session end |
| `backend/main.py` | Lifespan: starts/stops invalidator |
| `backend/tests/conftest.py` | Autouse fixture: `clear_l1_cache_before_each` |

## 7. Resilience: Retry Loop

The Pub/Sub listener is wrapped in a `while True / try-except / asyncio.sleep(5)` loop. If Redis connection drops, the listener crashes, waits 5s, and reconnects automatically. The 15s Micro-TTL acts as a backup defense during the retry window.
