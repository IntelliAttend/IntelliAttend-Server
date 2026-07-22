# Operations Runbook

## 1. Monitoring

### Key Metrics

| Metric | Source | Alert Threshold |
|---|---|---|
| `notification.fanout.latency_ms` | Application log (fan_out duration) | > 5000ms |
| `notification.fcm.delivery_rate` | `fcm_delivered / fcm_sent` per notification | < 80% |
| `notification.ws.delivery_rate` | `ws_delivered / sent_count` per notification | < 90% |
| `notification.rate_limit.hits` | 429 responses per admin | > 5/min |
| `notification.state_machine.errors` | 422 responses | > 0 |
| `notification.processing_time` | Total fan-out time | > 10s |

### Log Patterns

| Event | Log Line | Severity |
|---|---|---|
| Fan-out start | `"Fanned out notification {id} to {N} users"` | INFO |
| Fan-out failure | `"Fan-out failed for notification {id}"` | ERROR |
| FCM delivery | `"FCM: {N} delivered, {M} failed ({K} invalid) for notification {id}"` | INFO |
| FCM token invalid | `"FCM token unregistered, will deactivate: {token_prefix}"` | INFO |
| WS dispatch failure | `"WS dispatch failed for user={uid} notification={nid}"` | WARNING |
| Illegal state transition | `"Illegal transition {from} -> {to}"` | WARNING |
| Rate limit exceeded | `"Rate limit exceeded for admin={admin_id}"` | WARNING |
| Idempotency skip | `"Skipping duplicate attendance notification for key={key}"` | DEBUG |
| Attendance notif sent | `"attendance_marked notification sent to user={uid} session={sid}"` | INFO |

### Dashboards

Build a notification dashboard showing:

1. **Delivery funnel** — sent_count → ws_delivered → fcm_sent → fcm_delivered → read_count
2. **Error rate** — failed transitions, FCM errors, WS failures
3. **Latency** — P99 fan-out time
4. **Volume** — notifications per hour by type (broadcast vs operational)
5. **Token health** — active vs inactive token count

## 2. Debugging Failed Deliveries

### Step 1: Check Notification Status

```bash
# Get notification status
curl -H "Authorization: Bearer {token}" \
  "https://{server}/api/v1/notifications/{notification_id}"
```

Check `status` field. If `DISPATCHING`, the scheduler retry has not completed.

### Step 2: Check Metrics

```bash
curl -H "Authorization: Bearer {token}" \
  "https://{server}/api/v1/notifications/{notification_id}/metrics"
```

| Discrepancy | Likely Cause |
|---|---|
| `sent_count > 0` but `ws_delivered = 0` | WS dispatch loop failed (check logs for WS errors) |
| `fcm_sent > 0` but `fcm_delivered = 0` | All tokens invalid or FCM service error (check FCM logs) |
| `fcm_sent = 0` | No active device tokens for target users (ask users to re-register) |
| `read_count = 0` | Users have not opened the notification. Check if deep link is working. |

### Step 3: Check Logs

```bash
# Search for notification ID in logs
grep "{notification_id}" /var/log/intelliattend/app.log

# Check for FCM errors
grep "FCM.*failed" /var/log/intelliattend/app.log

# Check for WS errors  
grep "WS dispatch failed" /var/log/intelliattend/app.log
```

### Step 4: Check Redis

```bash
# Check idempotency key (attendance notifications)
redis-cli GET "attendance_notif:{user_id}:{session_id}:{status}"

# Check rate limit key
redis-cli GET "rate_limit:notification_send:{admin_id}"

# Check active session metadata
redis-cli GET "active_session:{session_id}"
```

### Step 5: Check Database

```sql
-- Check StoredNotification for user
SELECT * FROM stored_notifications WHERE user_id = '{user_id}'
  ORDER BY created_at DESC LIMIT 10;

-- Check notification audience
SELECT * FROM notification_audience WHERE notification_id = '{id}';

-- Check device tokens for user
SELECT * FROM device_tokens WHERE user_id = '{user_id}' AND active = true;
```

## 3. Common Operations

### Force-Expire Notification

```bash
curl -X PATCH -H "Authorization: Bearer {token}" \
  -H "Content-Type: application/json" \
  -d '{"status": "EXPIRED"}' \
  "https://{server}/api/v1/notifications/{id}/status"
```

### Force-Archive Stuck Notification

If status is stuck at DISPATCHING (max retries exceeded):

```bash
curl -X PATCH -H "Authorization: Bearer {token}" \
  -H "Content-Type: application/json" \
  -d '{"status": "ARCHIVED"}' \
  "https://{server}/api/v1/notifications/{id}/status"
```

Then investigate root cause and re-create.

### Resend Notification

Create a new notification with the same content. The old one is archived.
There is no "resend" endpoint — create new + archive old.

### Force-Refresh User Token Registration

If user reports not receiving FCM notifications:

1. Ask user to go to Settings → Notifications → Re-register device
2. This calls `POST /api/v1/device/register-token` with fresh token
3. Verify: `SELECT * FROM device_tokens WHERE user_id = '{uid}' AND active = true;`

## 4. Alerting

### PagerDuty / OpsGenie Alerts

| Condition | Severity | Action |
|---|---|---|
| FCM delivery rate < 80% over 5 min | CRITICAL | Check Firebase Console, check Firebase credentials |
| Fan-out latency > 10s over 5 min | WARNING | Check PostgreSQL connection pool, check Redis |
| Rate limit exceeded > 10/min | WARNING | Check for misconfigured admin scripts |
| Redis connection lost | CRITICAL | Check Redis service (`systemctl status redis`) |
| PostgreSQL connection lost | CRITICAL | Check PostgreSQL service |

## 5. Firebase Console

Access: https://console.firebase.google.com

Key screens:

- **Cloud Messaging → Reports** — delivery statistics per notification
- **Cloud Messaging → Logs** — individual message delivery status
- **Project Settings → Service Accounts** — Firebase Admin SDK credentials

## 6. Deployment Checklist

Before deploying notification-related changes:

- [ ] Run all TEST-NOTIF-* test scenarios
- [ ] Check FCM delivery rate on staging
- [ ] Verify WS connection/disconnection handling
- [ ] Verify token registration flow
- [ ] Check rate limit is working
- [ ] Verify tenant isolation (cross-tenant access returns 404)
- [ ] Check state machine transitions (no 422 regressions)
- [ ] Run idempotency test (duplicate scan → single notification)
