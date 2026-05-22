# Faculty App Wrong Ignition Endpoint

## Impact

`POST /api/v1/ignition/ignite` returns **404** instead of 200.

The faculty app is calling a URL path that does not exist on the server.

## Root Cause

The server registers the ignition router under prefix `/api/v1/session` (line 315 of `main.py`):

```python
app.include_router(ignition.router, prefix="/api/v1/session", tags=["Session Ignition"])
```

So the full ignition path is:

```
POST /api/v1/session/ignite     ← correct
```

But the faculty app is calling:

```
POST /api/v1/ignition/ignite    ← WRONG — does not match any route → 404
```

## Verified by Server Logs

```
15:27:31 → POST https://api-dev.balaseetharamanjaneyulu.com/api/v1/ignition/ignite
15:27:31 → ⬅️ 404 | 9.18ms
```

9ms response — too fast for real processing, it is a route miss. Compare with the SmartBoard preflight which took 6.5s when it reached the correct route.

## Fix

Change the faculty app's request URL from:

```
POST /api/v1/ignition/ignite
```

to:

```
POST /api/v1/session/ignite
```

## Alternative (No Code Change)

If the faculty app cannot be modified, the server can add a route alias. But fixing the URL in the app is preferred — a redirect adds one extra round-trip.
