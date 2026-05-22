# SmartBoard `_buildUri` Query String Encoding Bug

## Impact

`GET /api/v1/board/preflight?slot_id=SLOT_...` returns **404** instead of 200.

All other SmartBoard endpoints work because they pass no query parameters.

## Root Cause

`lib/services/api_service.dart` — `_buildUri()` method at line 64:

```dart
static Future<Uri> _buildUri(String path) async {
    final base = await _resolveBaseUrl();
    final baseUri = Uri.parse(base);
    final cleanPath = '/${path.replaceAll(RegExp(r'/+'), '/')}'
        .replaceFirst(RegExp(r'^//+'), '/');
    return baseUri.replace(path: cleanPath);   // <--- BUG
}
```

When `path = "api/v1/board/preflight?slot_id=SLOT_CSE-AIML-A_2025_Tuesday_P6"`, the query string is embedded inside the `path` argument. Dart's `Uri.replace(path:)` treats its argument as a pure **path component** — it percent-encodes the reserved `?` character as `%3F`.

**What the SmartBoard actually sends over the wire:**

```
GET /api/v1/board/preflight%3Fslot_id%3DSLOT_CSE-AIML-A_2025_Tuesday_P6 HTTP/1.1
```

The `?` is gone — the **entire thing is the path**. The server receives an empty query string and a path that does not match any registered route, so FastAPI returns **404 Not Found**.

**What the server should receive:**

```
GET /api/v1/board/preflight?slot_id=SLOT_CSE-AIML-A_2025_Tuesday_P6 HTTP/1.1
```

## Why Other Endpoints Work

Only `getPreFlight()` passes a query string through `_request()`:

| Call | Path | Status |
|---|---|---|
| `sendHeartbeat()` | `api/v1/device/heartbeat` | 200 ✓ |
| `syncReadyCheck()` | `api/v1/board/ready` | — (no such server route) |
| `syncTime()` | `api/v1/time` | 200 ✓ |
| `getPreFlight()` | `api/v1/board/preflight?slot_id=...` | **404 ✗** |

## Fix

Split the path and query string before calling `Uri.replace()`:

```dart
static Future<Uri> _buildUri(String path) async {
    final base = await _resolveBaseUrl();
    final baseUri = Uri.parse(base);
    final queryIdx = path.indexOf('?');
    String cleanPath;
    String? query;
    if (queryIdx >= 0) {
      cleanPath = '/${path.substring(0, queryIdx).replaceAll(RegExp(r'/+'), '/')}'
          .replaceFirst(RegExp(r'^//+'), '/');
      query = path.substring(queryIdx + 1);
    } else {
      cleanPath = '/${path.replaceAll(RegExp(r'/+'), '/')}'
          .replaceFirst(RegExp(r'^//+'), '/');
    }
    return baseUri.replace(path: cleanPath, query: query);
}
```

`Uri.replace(query: null)` is safe — it leaves the query component unchanged (also null).

## Verification

After the fix, the board should see `200` on preflight with a response body containing:

```json
{
  "status": "ready",
  "server_timestamp": ...,
  "pre_allocated_session_id": "..."
}
```
