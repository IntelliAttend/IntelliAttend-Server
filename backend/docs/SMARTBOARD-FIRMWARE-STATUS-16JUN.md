# SmartBoard Firmware — Live Status Report (16 June 2026)

## What We See on the Server

Physical board **IASB-4208** (Device ID: `24b7fc146fc07bb7`) is hitting the server
right now. Here is the exact log from the last 10 minutes:

| Time | Endpoint | Result | Auth Token |
|------|----------|--------|------------|
| 11:19:39 | `GET /board/ready` | **401** | Expired / missing |
| 11:20:03 | `GET /board/preflight?slot_id=SLOT_CSE-AIML-A_2025_Tuesday_P3` | **401** | Expired / missing |
| 11:20:41 | `GET /board/ready` | **401** | Expired / missing |
| 11:21:03 | `GET /board/preflight?slot_id=SLOT_CSE-AIML-A_2025_Tuesday_P3` | **401** | Expired / missing |
| 11:22:04 | `GET /board/ready` | **401** | Expired / missing |

The board keeps retrying every ~30-60 seconds but every authenticated endpoint
returns 401.

---

## Root Cause

The `Authorization: Bearer <token>` header sent by the board contains an expired
Firebase ID Token. The new server code (`get_current_user()` + `role_checker()`)
correctly rejects it — exactly like it would for a phone with an expired token.

This is **not** a server issue. The server is working correctly. The board is
still sending the old firmware's stale token.

---

## What Needs to Be Done

The `TokenManager` code (which you confirmed is complete) must be **deployed to
the physical board**. Specifically:

1. **Ensure `TokenManager().getValidToken()` is called before every request** —
   both in the Dio stack (`AuthInterceptor.onRequest()`) and the http.Client stack
   (`ApiService._authHeaders()`).

2. **Verify the 401 replay interceptor** (`AuthInterceptor.onError()`) is active
   and triggers `getValidToken(forceRefresh: true)` on 401.

3. **Verify the heartbeat force-refresh** — every 3rd heartbeat calls
   `getValidToken(forceRefresh: true)`.

4. **Confirm the board is using the freshly built binary** — the old firmware
   may still be cached on the device.

---

## How to Verify

After deploying the update, the server logs will change from:

```
User: anonymous | Device: 24b7fc... → 401
```

to:

```
User: board_4211_b@mrcet.ac.in | Device: 24b7fc... → 200
```

The `User:` field will show the board's email (from the Firebase token) instead
of `anonymous`. That is the confirmation that the `TokenManager` is working.

---

## Summary

| Item | Status |
|------|--------|
| Server auth code | ✅ Correct — rejects expired tokens |
| TokenManager code | ✅ Written and compiles clean |
| TokenManager deployed to IASB-4208 | ❌ Not yet — old firmware still running |
| Physical board working (200 OK) | ❌ Blocked until firmware update is deployed |
