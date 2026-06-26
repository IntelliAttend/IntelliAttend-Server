# Server Implementation Specification

## 1. Fan-Out Algorithm (Exact Sequence)

```
fan_out(notification, db)
  │
  ├── 1. resolve_target_spec(target_spec, institution_id, db)
  │     Input:   {"scope": "section", "refs": ["uuid1"]}
  │     Process: Query enrollments for section → list of user_ids
  │     Output:  ["user_1", "user_2", ..., "user_N"]
  │     Failure: Empty list → log warning, set audience_count=0, return 0
  │
  ├── 2. create_audience_snapshot(notification, user_ids, db)
  │     Process: INSERT notification_audience (count=N, hash=SHA256(sorted_ids))
  │     Note:    Full member list NOT stored here (except P1)
  │
  ├── 3. create_metric_row(notification, db)
  │     Process: INSERT notification_metrics (sent_count=N)
  │
  ├── 4. [P1 only] store_audience_members(notification, user_ids, db)
  │     Process: INSERT N rows into notification_audience_members
  │
  ├── 5. For each user_id in parallel:
  │     ├── Generate event_id (UUIDv4)
  │     ├── INSERT stored_notification (... event_id, user_id, ...)
  │     └── asyncio.create_task(dispatch_to_user(user_id, notification, event_id))
  │
  ├── 6. db.flush()
  │
  ├── 7. await asyncio.gather(*ws_tasks, return_exceptions=True)
  │     Note: WS failures are logged and swallowed — never fail fan-out for WS
  │
  ├── 8. UPDATE notification_metrics SET ws_delivered = N
  │
  ├── 9. [P1/P2 only] dispatch_fcm(notification, user_ids, db)
  │     ├── SELECT active device tokens for user_ids
  │     ├── send_to_tokens(tokens, notification)
  │     ├── Deactivate invalid tokens (UnregisteredError / InvalidArgumentError)
  │     └── UPDATE notification_metrics SET fcm_sent, fcm_delivered
  │
  └── 10. UPDATE notifications SET status = 'ACTIVE', audience_count = N
```

## 2. Attendance Notification Sequence

```
v2_attendance_scan endpoint
  │
  ├── StudentScanService.process_scan(...)
  │     └── Returns scan_result dict
  │
  ├── [evidence write to Firestore / PostgreSQL]
  │
  ├── asyncio.create_task(fire_attendance_notification(student_id, session_id, scan_result))
  │     │
  │     ├── (BACKGROUND, non-blocking)
  │     ├── Create DB session via get_session_factory()
  │     ├── Check idempotency: SETNX attendance_notif:{user}:{session}:{status}
  │     │     └── If EXISTS → return (skip duplicate)
  │     ├── Resolve institution_id from user DB row
  │     ├── Based on status:
  │     │     ├── "present"       → notify_attendance_marked()
  │     │     ├── "pending_audit" → notify_attendance_pending_audit()
  │     │     └── "rejected"      → notify_attendance_rejected()
  │     └── Each notify_*:
  │           ├── Resolve course_name from Redis active_session:{id} or session:{id}
  │           ├── INSERT stored_notification (... event_id, data: {session_id, course_name, timestamp})
  │           ├── Build WS payload via build_notification_payload()
  │           └── manager.broadcast_to_user(student_id, payload)
  │
  └── Return scan response to client
```

## 3. FCM Dispatch Algorithm

```
_dispatch_fcm_to_users(notification, user_ids, db)
  │
  ├── SELECT * FROM device_tokens WHERE user_id IN (user_ids) AND active = true
  │     Output: list of DeviceToken objects
  │
  ├── Extract tokens: [dt.token for dt in device_rows]
  │
  ├── If empty tokens → return (0, 0)
  │
  ├── send_to_tokens(tokens, notification)
  │     ├── For each token in parallel:
  │     │     ├── Build messaging.Message with notification + data payload
  │     │     ├── Route from NOTIFICATION_TYPE_ROUTES dict
  │     │     └── messaging.send(message) via run_in_executor
  │     ├── Returns (delivered_count, failed_count, invalid_tokens[])
  │     └── Exceptions:
  │           ├── UnregisteredError → mark token invalid
  │           ├── InvalidArgumentError → mark token invalid
  │           └── FirebaseError → log, count as failed, do NOT deactivate
  │
  ├── For each invalid token: SET device_tokens.active = false
  │
  └── UPDATE notification_metrics: fcm_sent += len(tokens), fcm_delivered += delivered
```

## 4. Delivery Rules Implementation

```python
FCM_DELIVERY_RULES = {
    "P1": True,
    "P2": True,
    "P3": False,
}
```

Only P1 and P2 trigger FCM. P3 is WS-only.

## 5. Idempotency

### Attendance Receipt Idempotency

Key format: `attendance_notif:{student_id}:{session_id}:{status}`

- `SETNX` with 24h TTL
- First call wins
- Subsequent calls with same key → `check_idempotency()` returns True → skip notification
- Protects against: client retry, duplicate scan result processing, scheduler retry

### API Idempotency

- Notification creation: client-provided `Idempotency-Key` header
- Stored in Redis for 24h
- Response cached for repeat requests

## 6. Tenant Isolation Enforcement

Every query that touches notification tables must include:

```python
.where(NotificationModel.institution_id == notification.institution_id)
```

Rules:

- Admin can only see notifications in their institution
- User can only see their own StoredNotifications
- Audience resolution scoped to institution's sections/users
- Device tokens scoped by user_id (implicit tenant via user's institution)

## 7. Retry Policy

| Operation | Retry | Max Attempts | Backoff |
|---|---|---|---|
| FCM send | No retry at server level. Firebase SDK handles internal retry. | 1 server attempt | N/A |
| WS dispatch | No retry. Best-effort. | 1 attempt | N/A |
| Fan-out (DIS→ACT) | System scheduler retries DISPATCHING notifications | 3 | Exponential 30s/60s/120s |
| StoredNotification insert | Within transaction — rolled back on failure | 1 | N/A |

## 8. Key Files

| File | Purpose |
|---|---|
| `app/services/notification/notification_fanout_service.py` | Target resolution, audience snapshot, inbox persist, parallel WS+FCM dispatch |
| `app/services/notification/dispatch_websocket.py` | WS dispatch with universal event contract |
| `app/services/notification/dispatch_fcm.py` | FCM token + topic sending, error handling |
| `app/services/notification/notifiers/attendance_notifier.py` | Operational notification helper (P3, WS-only, idempotent) |
| `app/services/system/broadcast_helper.py` | Event payload builders, notification payload builder |
| `app/services/system/websocket_manager.py` | Connection manager, room-based broadcast, Redis Pub/Sub backplane |
| `app/api/v1/user_notifications.py` | REST API for CRUD, inbox, preferences, metrics |
| `app/api/v1/device_token.py` | FCM token registration |
| `app/api/v2/attendance.py` | Scan endpoint with notification hook |
