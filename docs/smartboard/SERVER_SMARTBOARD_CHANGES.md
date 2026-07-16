# Server-Side SmartBoard Changes

**Date**: 2026-06-28  
**Audience**: SmartBoard Flutter Team  
**What**: All backend endpoints, contracts, and data changes implemented for the board app.

---

## Table of Contents

1. [Registration Flow](#1-registration-flow)
2. [Session State](#2-session-state)
3. [Heartbeat Config Block](#3-heartbeat-config-block)
4. [Update Status Reporting](#4-update-status-reporting)
5. [Admin API (Dashboard)](#5-admin-api-dashboard)
6. [WebSocket Session Endpoint](#6-websocket-session-endpoint)
7. [Preflight Response](#7-preflight-response)
8. [New Database Tables](#8-new-database-tables)
9. [Data Fix: Board Registration Flag](#9-data-fix-board-registration-flag)

---

## 1. Registration Flow

### 1.1 Login Response — New `message` field

`POST /api/v1/device/register/login`

The response now includes a `message` field:

```json
{
  "is_registered": false,
  "otp_required": true,
  "smart_board_id": "IASB-4208",
  "classroom_id": null,
  "otp": null,
  "message": "OTP sent to admin email"
}
```

The app can use `is_registered` or `message` to determine flow state.

### 1.2 Complete Registration — New fields

`POST /api/v1/device/register/complete`

Response now includes `building` and `department`:

```json
{
  "board_id": "IASB-4208",
  "hardware_id": "<sha256>",
  "classroom_id": "<uuid>",
  "room_name": "Room 204",
  "building": "Block B",
  "department": "Computer Science",
  "capacity": null,
  "custom_token": "<Firebase Custom Token>",
  "is_registered": true
}
```

The `custom_token` field is unchanged — the app exchanges it via `signInWithCustomToken`.

---

## 2. Session State

`GET /api/v1/session/current-state`

Response now includes these additional fields:

| Field | Type | Description |
|-------|------|-------------|
| `faculty_name` | string | Resolved faculty display name |
| `section_id` | string | Section UUID (previously returned as `section`) |
| `session_secret_half1` | string | First half of session secret (from Redis) |
| `websocket_token` | string | WebSocket auth token (from Redis) |
| `total_students` | int | Roster count (previously returned as `total`) |

Full response:
```json
{
  "state": "ACTIVE",
  "session_id": "uuid",
  "course_name": "Machine Learning",
  "faculty_name": "Dr. Sharma",
  "section_id": "sec-123",
  "room": "room-uuid",
  "present": 23,
  "absent": 5,
  "total_students": 60,
  "version": 5,
  "session_secret_half1": "base64-encoded-16-bytes",
  "websocket_token": "<token>"
}
```

`session_secret_half1` and `websocket_token` are sourced from Redis (`session:auth:{session_id}`). They are only available while the session is active; if absent, the fields will be `null`.

---

## 3. Heartbeat Config Block

`POST /api/v1/board/heartbeat`

The heartbeat response now includes a `config` block with feature flags, UI overrides, and forced update instructions:

```json
{
  "status": "ok",
  "server_time": "2026-06-28T12:00:00Z",
  "session": { ... },
  "config": {
    "config_version": 1,
    "issued_at": "2026-06-28T12:00:00Z",
    "flags": {
      "enable_analytics": false,
      "enable_documents": true,
      "enable_workspace": true,
      "enable_video_background": true,
      "kiosk_mode": "fullscreen",
      "qr_rotation_interval_ms": 5000,
      "debug_buttons_hidden": true
    },
    "ui": {
      "branding": { "title": "IntelliAttend SmartBoard" },
      "labels": { "welcome_text": "Welcome to Smart Class" }
    },
    "force_update": {
      "minimum_version": "5.5.0",
      "download_url": "https://.../IntelliAttendSmartBoard-5.5.0.msi",
      "sha256": "abc123...",
      "force": false,
      "rollout_percentage": 100,
      "release_notes": "Fixed QR crash on rapid scan",
      "published_at": "2026-06-28T12:00:00Z"
    }
  }
}
```

### Config Resolution

Config is resolved per-board with this priority (highest wins):

1. Board-level overrides (`board_configs` where `board_id = <your board>`)
2. Institution-level defaults (`board_configs` where `institution_id = <your institution>` and `board_id IS NULL`)
3. Hardcoded defaults (all feature flags enabled, no force update)

### Client Behavior

- Compare `config_version` against last applied value. If `<=` last applied, skip processing.
- When `force_update` is present and `minimum_version >` installed version, initiate download.
- If `force` is `true`, show a blocking overlay during install.
- Use `sha256` to verify file integrity before installing.
- Use `rollout_percentage` as a canary: hash board ID against percentage.

---

## 4. Update Status Reporting

`POST /api/v1/board/update-status`

Fire-and-forget endpoint. Board calls after an update attempt completes.

**Headers:** `Authorization: Bearer <Firebase ID Token>`

**Request:**
```json
{
  "current_version": "5.5.0",
  "previous_version": "5.4.0",
  "status": "completed",
  "stable_startups": 3,
  "rollback_count": 0,
  "timestamp": "2026-06-28T12:00:00Z"
}
```

**Status values:**
| Value | Meaning |
|-------|---------|
| `completed` | Update succeeded and version is stable |
| `failed` | Download or installation failed |
| `rolled_back` | New version crashed; board auto-reverted |

**Response:** `200 OK` — do not retry on failure; this is fire-and-forget.

---

## 5. Admin API (Dashboard)

### 5.1 Set Feature Flags

`POST /api/v1/admin/config/flags`

**Auth:** Admin or Super Admin role

```json
{
  "institution_id": "inst-uuid",
  "board_ids": ["IASB-4208"],
  "flags": {
    "enable_analytics": false,
    "debug_buttons_hidden": true
  }
}
```

If `board_ids` is omitted, the flags apply to the entire institution. If `board_ids` is provided, flags apply only to those boards (override institution defaults).

### 5.2 Force Update

`POST /api/v1/admin/config/force-update`

```json
{
  "institution_id": "inst-uuid",
  "board_ids": ["IASB-4208"],
  "update": {
    "minimum_version": "5.5.0",
    "download_url": "https://...",
    "sha256": "abc...",
    "force": false,
    "rollout_percentage": 100,
    "release_notes": "Fixed crash",
    "published_at": "2026-06-28T12:00:00Z"
  }
}
```

### 5.3 Version Dashboard

`GET /api/v1/admin/boards/versions`

Returns the latest update status for every board:

```json
[
  {
    "board_id": "IASB-4208",
    "current_version": "5.5.0",
    "status": "completed",
    "last_update_at": "2026-06-28T12:00:00Z",
    "rollback_count": 0,
    "stable_startups": 3
  }
]
```

---

## 6. WebSocket Session Endpoint

New dedicated endpoint for monitoring a specific session:

**`WS /api/v1/websocket/session/{session_id}?ticket=<ticket>`**

This works identically to the board WebSocket endpoint but is scoped to a single session. Clients receive `full_state_sync` on connect and `ATTENDANCE_MARKED` / `student_verified` / `attendance_updated` events.

**Auth:** Same ticket mechanism as `WS /api/v1/websocket/board/{board_id}` — obtain ticket from `POST /api/v1/websocket/ticket`.

---

## 7. Preflight Response

`GET /api/v1/board/preflight?slot_id=<slot-uuid>`

The `status` field is now `"armed"` (was `"ready"`):

```json
{
  "status": "armed",
  "session_id": "pre-allocated-session-id",
  "server_timestamp_ms": 1715112345678
}
```

---

## 8. New Database Tables

| Table | Purpose |
|-------|---------|
| `board_configs` | Feature flags, UI overrides, and force update instructions per board or per institution |
| `board_update_logs` | Version history for each board (update attempts, rollbacks, stable startups) |

Both tables are managed via Alembic migration `0010`. Run `alembic upgrade head` to apply.

---

## 9. Data Fix: Board Registration Flag

Board `IASB-4208` had `status = "active"` in the `board_profiles` table, which caused the server to skip the OTP registration flow (returning `is_registered: true`).

**Fix applied in migration `0011`:** Sets `status = 'reset'` for board IASB-4208. The server checks `status = "active"` to determine registration; with `status = "reset"`, the OTP flow will trigger on first boot. After completing registration, the status will be set back to `"active"`.

---

## Appendix: Verification Checklist

| ✅ | Endpoint | Notes |
|----|----------|-------|
| ✅ | `POST /api/v1/device/register/login` | Returns `message` field now |
| ✅ | `POST /api/v1/device/register/verify` | No change |
| ✅ | `POST /api/v1/device/register/complete` | Returns `building` + `department` |
| ✅ | `POST /api/v1/board/heartbeat` | Returns `config` block |
| ✅ | `POST /api/v1/board/update-status` | **New endpoint** |
| ✅ | `GET /api/v1/board/preflight` | Returns `"armed"` status |
| ✅ | `GET /api/v1/board/hydrate` | No change |
| ✅ | `GET /api/v1/session/current-state` | New fields added |
| ✅ | `WS /api/v1/websocket/session/{session_id}` | **New WS endpoint** |
| ✅ | `POST /api/v1/admin/config/flags` | **New admin endpoint** |
| ✅ | `POST /api/v1/admin/config/force-update` | **New admin endpoint** |
| ✅ | `GET /api/v1/admin/boards/versions` | **New admin endpoint** |
