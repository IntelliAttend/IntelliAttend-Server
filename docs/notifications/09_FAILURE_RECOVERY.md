# Failure Recovery Specification

## Scenario Matrix

### Scenario 1: WS Delivered, FCM Failed

| Property | Value |
|---|---|
| Trigger | FCM send raises FirebaseError (network, quota, auth) |
| Detection | `dispatch_fcm.py` logs warning. Metric counter NOT incremented. |
| User Impact | Notification visible if app was foregrounded. Missed if app was killed. |
| Recovery | Client-side: on next app open, sync inbox via `GET /user/notifications` |
| Server Action | None. FCM is best-effort. No retry. |
| ✅ Acceptable | Yes. WS is primary channel. FCM is secondary. |

---

### Scenario 2: WS Failed, FCM Delivered

| Property | Value |
|---|---|
| Trigger | WebSocket disconnected (app backgrounded, network change) |
| Detection | `dispatch_websocket.py` logs warning. WS counter NOT incremented. |
| User Impact | Notification delivered via FCM. System notification displayed. |
| Recovery | Client-side: on reconnect, dedup by `event_id` — notification already exists in inbox from FCM, WS event is discarded. |
| Server Action | None. WS is best-effort. |
| ✅ Acceptable | Yes. FCM covers offline delivery. |

---

### Scenario 3: Both WS and FCM Delivered

| Property | Value |
|---|---|
| Trigger | Client receives WS event (foreground) AND FCM data payload |
| Detection | Client-side. Dedup cache catches duplicate `event_id`. |
| User Impact | Single notification visible in inbox. No duplicate badge. |
| Recovery | Client: second `event_id` hit in dedup cache → discard. |
| Server Action | Correct behavior. No action needed. |
| ✅ Expected | This is the designed happy path for P1/P2. |

---

### Scenario 4: Both WS and FCM Failed

| Property | Value |
|---|---|
| Trigger | WS disconnected, FCM token expired, or FCM service unavailable |
| Detection | Server logs both failures. Metrics unchanged. |
| User Impact | Notification not delivered. User will not see it. |
| Recovery | Client-side: on next app open + WS reconnect, sync inbox via `GET /user/notifications`. Server returns full inbox including missed notifications. |
| Server Action | None. System notifications (attendance, session) are ephemeral. Broadcast notifications remain in DB for client sync. |
| ✅ Acceptable | Yes. Inbox sync on reconnect covers this. |

---

### Scenario 5: Redis Down During Idempotency Check

| Property | Value |
|---|---|
| Trigger | Redis connection failed during `fire_attendance_notification` |
| Detection | `_check_idempotency()` catches Exception, logs debug, returns False (allow) |
| User Impact | Potential duplicate notification if task retries |
| Server Action | Idempotency check is best-effort. If Redis is down, duplicate protection is relaxed. |
| Risk | Low. Attendance scan result determines notification type — same scan produces same result. Task retry would create identical notification. Client-side dedup handles this. |
| Recovery | When Redis recovers, old keys may be expired. Stale keys from recovery window are harmless (expire after 24h). |
| ✅ Acceptable | Yes. Client dedup is the safety net. |

---

### Scenario 6: Database Down During StoredNotification Insert

| Property | Value |
|---|---|
| Trigger | PostgreSQL connection lost during `db.add(stored)` + `db.flush()` |
| Detection | `fire_attendance_notification` exception → logged, caught |
| User Impact | Notification not persisted. WS may or may not have been sent (depends on where in sequence the failure occurred). |
| Server Action | None. Attendance notification is fire-and-forget. If DB write fails, notification is lost. |
| Risk | Low. Student still sees scan result in app (from scan response). Notification is supplementary. |
| Recovery | No retry for attendance notifications. For broadcast notifications, scheduler retries DISPATCHING→ACTIVE transition. |
| ❌ Limitation | Attendance notifications do not retry on DB failure. Acceptable for Phase 1. |

---

### Scenario 7: App Killed Before WS Notification Received

| Property | Value |
|---|---|
| Trigger | Student scans, scan completes, notification generated, app killed before WS pushes |
| User Impact | Notification not delivered (WS only, no FCM for P3) |
| Server Action | None. Attendance receipts are P3 WS-only. |
| Recovery | Student reopens app → WS reconnects → inbox sync via `GET /user/notifications` → missed notifications appear. |
| ✅ Acceptable | Yes. Documented behavior — attendance receipts are not guaranteed when app is killed. Inbox sync on reconnect covers it. |

---

### Scenario 8: SmartBoard Reboots During P1 Emergency

| Property | Value |
|---|---|
| Trigger | Power loss, crash, or reboot during active P1 emergency |
| Detection | Board restarts → reads `notification:p1:active` from local storage |
| User Impact | Board displays emergency takeover within seconds of reboot |
| Recovery | See `08_SMARTBOARD_CLIENT_SPEC.md §7` for exact recovery sequence |
| Server Action | None. Emergency remains active in server until acknowledged. |
| ✅ Acceptable | Yes. SmartBoard local persistence ensures emergency survives reboot. |

---

### Scenario 9: FCM Token Expired Mid-Send

| Property | Value |
|---|---|
| Trigger | Token rotated by OS, or user reinstalled app |
| Detection | FCM returns `UnregisteredError` |
| User Impact | FCM delivery fails silently for this user. WS still works if app is open. |
| Server Action | Token deactivated (`active = false`). Excluded from future FCM sends. |
| Recovery | Client: on next login or `onTokenRefresh`, call `POST /device/register-token` with new token. Server upserts and reactivates. |
| ✅ Acceptable | Yes. Standard FCM lifecycle. |

---

### Scenario 10: Rate Limit Exceeded

| Property | Value |
|---|---|
| Trigger | Admin creates >10 notifications per minute |
| Detection | Redis key `rate_limit:notification_send:{admin_id}` tracks count |
| User Impact | Admin receives 429 response with `Retry-After` header |
| Server Action | Request rejected. No partial state created. |
| Recovery | Admin waits 60s and retries. Or uses scheduled notifications to spread load. |
| ✅ Expected | Correct rate limiting behavior. |

---

### Scenario 11: Partial Fan-Out Failure

| Property | Value |
|---|---|
| Trigger | Fan-out creates StoredNotifications for 500/1000 users, then DB write fails for remaining 500 |
| Detection | Exception in fan-out loop. Status remains DISPATCHING. |
| User Impact | 500 users received notification. 500 users did not. |
| Server Action | Scheduler retries DISPATCHING notifications (up to 3 retries). Retry skips already-created StoredNotifications (no `event_id` collision — each retry generates new UUIDs, but user gets duplicate). |
| Risk | Medium. Duplicate notifications possible. Client dedup handles it. |
| Recovery | Retry completes on scheduler tick. Status transitions to ACTIVE. |
| ⚠️ Acceptable | Client dedup protects against duplicates. Scheduler retries ensure eventual delivery. |

---

### Scenario 12: Scheduler Skips Retry (Max Attempts Exceeded)

| Property | Value |
|---|---|
| Trigger | 3 retry attempts all fail |
| Detection | Logs show 3 consecutive failures. Status stuck at DISPATCHING. |
| User Impact | Notification partially delivered or not delivered at all |
| Recovery | Manual: admin sets status to ARCHIVED via API, investigates root cause, re-creates notification. |
| Server Action | Admin override. No automatic recovery after max retries. |
| ⚠️ Acceptable | Manual intervention required for rare edge case. |
