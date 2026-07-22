# API Specification

## Base URL

All endpoints are prefixed with `/api/v1`.

## Authentication

All endpoints require Firebase ID token in `Authorization: Bearer <token>` header.

## Standard Error Response

```json
{
  "detail": {
    "error_code": "ERROR_CODE",
    "message": "Human-readable description"
  }
}
```

HTTP status codes: 400 (validation), 401 (auth), 403 (forbidden), 404 (not found), 409 (conflict), 422 (state machine), 429 (rate limit), 500 (internal).

---

## 1. Create Notification

```
POST /api/v1/notifications
```

### Request Body

```json
{
  "title": "Holiday Notice",
  "body": "College will remain closed on Jan 26.",
  "priority": "P3",
  "notification_type": "broadcast",
  "source_type": "admin",
  "target_spec": {
    "scope": "section",
    "refs": ["section_uuid_1", "section_uuid_2"]
  },
  "severity": null,
  "requires_acknowledgement": false,
  "scheduled_at": null,
  "expires_at": "2026-01-27T00:00:00Z"
}
```

### Validation

| Field | Rules |
|---|---|
| `title` | Required, max 255 chars |
| `body` | Required, max 5000 chars |
| `priority` | Must be P1, P2, or P3 |
| `notification_type` | Must be in enum (broadcast, emergency, attendance, academic, placement, system, chat) |
| `source_type` | Must be in enum (admin, system, attendance, academic, placement, emergency) |
| `target_spec.scope` | Must be users, section, department, or institution |
| `target_spec.refs` | Required for users/section/department scope. Empty for institution. |
| `scheduled_at` | Optional. If set, future timestamp only. |
| `expires_at` | Optional. Must be after scheduled_at if both set. |

### Rate Limit

10 requests per minute per admin. Returns 429 with `Retry-After` header.

### Response 201

```json
{
  "id": "uuid",
  "status": "DRAFT",
  "created_at": "2026-01-26T10:00:00Z"
}
```

---

## 2. List Notifications (Admin)

```
GET /api/v1/notifications?page=1&per_page=20
```

Query params: `page` (default 1), `per_page` (default 20, max 100), `status`, `priority`, `notification_type`.

Response 200:

```json
{
  "items": [ ... ],
  "total": 42,
  "page": 1,
  "per_page": 20
}
```

---

## 3. Get Notification (Admin)

```
GET /api/v1/notifications/{id}
```

Response 200: Full notification object including `target_spec`, `audience_count`, `status`, timestamps.

---

## 4. Update Notification Status

```
PATCH /api/v1/notifications/{id}/status
```

### Request Body

```json
{
  "status": "ACTIVE"
}
```

422 if illegal transition (see `02_STATE_MACHINE.md`).

---

## 5. Get User Inbox

```
GET /api/v1/user/notifications?page=1&per_page=50&unread_first=true
```

Query params: `page`, `per_page`, `unread_first` (default true), `type` (filter by notification_type).

Response:

```json
{
  "items": [
    {
      "id": "uuid",
      "type": "attendance_marked",
      "priority": "P3",
      "title": "Attendance Marked",
      "body": "Your attendance for Data Structures has been recorded.",
      "read": false,
      "acknowledged": false,
      "dismissed": false,
      "event_id": "...",
      "data": { "session_id": "...", "course_name": "...", "timestamp": 1234567890.0 },
      "created_at": "2026-06-22T10:30:00Z"
    }
  ],
  "total": 12,
  "unread_count": 3,
  "page": 1,
  "per_page": 50
}
```

---

## 6. Mark Read

```
PATCH /api/v1/user/notifications/{id}/read
```

Response 200. Idempotent.

---

## 7. Acknowledge

```
PATCH /api/v1/user/notifications/{id}/acknowledge
```

Response 200. If `requires_acknowledgement` is true, this satisfies the requirement. Idempotent.

---

## 8. Dismiss

```
PATCH /api/v1/user/notifications/{id}/dismiss
```

Response 200. Idempotent.

---

## 9. Get/Update Preferences

```
GET /api/v1/notifications/preferences
PATCH /api/v1/notifications/preferences
```

Request body:

```json
{
  "push_enabled": true,
  "email_enabled": false,
  "quiet_hours_start": "22:00",
  "quiet_hours_end": "07:00"
}
```

---

## 10. Get Metrics

```
GET /api/v1/notifications/{id}/metrics
```

Response:

```json
{
  "sent_count": 1000,
  "ws_delivered": 980,
  "fcm_sent": 1000,
  "fcm_delivered": 950,
  "read_count": 600,
  "ack_count": 400,
  "dismiss_count": 50
}
```

---

## 11. Register FCM Token

```
POST /api/v1/device/register-token
```

Request:

```json
{
  "token": "fcm_token_string",
  "platform": "android"
}
```

Behavior:
- Upserts token (unique constraint on `token`)
- Deactivates old tokens for same user+platform
- Returns 200

---

## 12. State Machine Error Codes

| HTTP | Error Code | Description |
|---|---|---|
| 422 | ILLEGAL_TRANSITION_* | Status transition not allowed |
| 429 | RATE_LIMIT_EXCEEDED | Too many requests |
| 400 | INVALID_TARGET_SPEC | target_spec.scope not recognized |
| 400 | INVALID_PRIORITY | Must be P1/P2/P3 |
| 400 | INVALID_NOTIFICATION_TYPE | Not in allowed enum |
| 400 | INVALID_SOURCE_TYPE | Not in allowed enum |
| 404 | NOTIFICATION_NOT_FOUND | Notification id does not exist |
