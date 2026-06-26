# Event Contract Specification

## Wire Format — WebSocket Notification Event

```json
{
  "event_id": "550e8400-e29b-41d4-a716-446655440000",
  "event_type": "notification",
  "version": 1,
  "institution_id": "inst_mrcet_001",
  "timestamp": "2026-06-22T10:30:00.000000+00:00",
  "payload": {
    "notification_id": "660e8400-e29b-41d4-a716-446655440001",
    "version": 1,
    "priority": "P1",
    "notification_type": "attendance",
    "severity": null,
    "title": "Attendance Marked",
    "body": "Your attendance for Data Structures has been recorded.",
    "requires_acknowledgement": false,
    "data": {
      "session_id": "sess_abc123",
      "course_name": "Data Structures"
    }
  }
}
```

## Wire Format — FCM Notification Data Payload

```json
{
  "notification": {
    "title": "Attendance Marked",
    "body": "Your attendance for Data Structures has been recorded."
  },
  "data": {
    "notification_id": "660e8400-e29b-41d4-a716-446655440001",
    "priority": "P3",
    "notification_type": "attendance",
    "source_type": "system",
    "requires_acknowledgement": "false",
    "event_type": "notification",
    "route": "attendance_analytics",
    "screen": "attendance_analytics",
    "event_id": "550e8400-e29b-41d4-a716-446655440000"
  }
}
```

## Field Specifications

### Top-Level Fields

| Field | Type | Required | Description |
|---|---|---|---|
| `event_id` | UUIDv4 string | ✅ | Unique event identifier. Client dedup key. |
| `event_type` | string | ✅ | Always `"notification"` |
| `version` | integer | ✅ | Event schema version. Currently `1`. |
| `institution_id` | string | ✅ | Tenant identifier for multi-tenant routing. |
| `timestamp` | ISO-8601 string | ✅ | Server time of event generation. |
| `payload` | object | ✅ | Notification-specific data (see below). |

### Payload Fields

| Field | Type | Required | Description |
|---|---|---|---|
| `notification_id` | UUIDv4 string | ✅ | Server notification identifier. Used for read/ack/dismiss APIs. |
| `version` | integer | ✅ | Notification version. |
| `priority` | `P1`/`P2`/`P3` | ✅ | Delivery priority. |
| `notification_type` | string | ✅ | Category: `broadcast`, `emergency`, `attendance`, `academic`, `placement`, `system`, `chat` |
| `severity` | integer or null | ❌ | Severity level for sorting/filtering. |
| `title` | string | ✅ | Notification title. |
| `body` | string | ✅ | Notification body. |
| `requires_acknowledgement` | boolean | ✅ | Whether user must explicitly acknowledge. |
| `data` | object | ❌ | Free-form metadata for deep linking. Contents vary by notification_type. |

### `data` Object by notification_type

| notification_type | Guaranteed Fields | Example |
|---|---|---|
| `attendance` | `session_id`, `course_name`, `timestamp` | `{"session_id": "sess_abc", "course_name": "DS", "timestamp": 1234567890.0}` |
| `broadcast` | none | `{}` |
| `emergency` | `emergency_type`, `location` | `{"emergency_type": "fire", "location": "Block A"}` |
| `placement` | `placement_drive_id`, `company` | `{"placement_drive_id": "pd_123", "company": "TCS"}` |

## Versioning Rule

Breaking changes to the event contract require:

1. Increment `version` field in payload
2. Migration plan for all clients to support both old and new versions
3. Client compatibility review and sign-off
4. Deprecation period of at least 2 weeks for old version

**No silent contract changes allowed.** Any change to field names, types, optional→required, or removal must follow the versioning rule above.

## Backward-Compatible Changes (No Version Bump)

- Adding new optional fields to `payload.data`
- Adding new enum values to `notification_type`
- Adding new enum values to `priority`
