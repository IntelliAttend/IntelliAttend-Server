# Notification System Architecture

## Dual-Channel Delivery

```
Notification Source
  → Notification Service
    → Fan-Out Engine
      → WebSocket Delivery    [realtime, best-effort]
      → FCM Delivery          [offline, P1/P2 only]
        → Client Inbox
          → User Interaction
```

**WebSocket** — real-time delivery when app is foregrounded. Best-effort: if the socket is disconnected, the message is lost. Client syncs missing notifications via REST on reconnect.

**FCM** — offline delivery for P1/P2 only. P3 is WS-only. FCM does not guarantee ordering. FCM data payload includes `event_id` for dedup.

## Notification Categories

### Category A — Broadcast Notifications

| Property | Value |
|---|---|
| Storage | `NotificationMaster`, `NotificationAudience`, `NotificationMetrics` |
| Delivery | WS + FCM (P1/P2), WS-only (P3) |
| Target | 1 — N users (sections, departments, institution) |
| Created by | Admin, System |
| Examples | Holiday, Exam Notice, Placement Drive, Emergency, Admin Announcement |
| Idempotency | None (admin creates once) |

### Category B — Operational Notifications

| Property | Value |
|---|---|
| Storage | `StoredNotification` only |
| Delivery | WS only |
| Target | 1 user |
| Created by | System (triggered by user action) |
| Examples | Attendance Marked, Attendance Rejected, Attendance Pending Audit, Session Started, Session Closed |
| Idempotency | Redis SETNX `attendance_notif:{user}:{session}:{status}` for 24h |

## Database Tables

| Table | Purpose | FK Chain |
|---|---|---|
| `notifications` | Broadcast notification master | `institution_id` → institutions |
| `notification_audience` | Audience snapshot (count + hash) | `notification_id` → notifications |
| `notification_audience_members` | Full member list (P1 only) | `notification_id` → notifications |
| `notification_deliveries` | Per-user delivery state | `notification_id` → notifications |
| `notification_metrics` | WS/FCM/read/ack/dismiss counters | `notification_id` → notifications |
| `notification_preferences` | Per-user channel opt-in | `user_id` → users |
| `stored_notifications` | User inbox rows | `user_id` → users, `notification_id` → notifications (nullable) |
| `device_tokens` | FCM token registry | `user_id` → users |

## Tenant Isolation

Every notification query filters by `institution_id`. No bare `Notification.id` queries exist. All audience operations are scoped to the notification's institution.

## Delivery Rules

| Priority | WS | FCM | SmartBoard | Requires Ack |
|---|---|---|---|---|
| P1 | ✅ | ✅ | ✅ | ✅ |
| P2 | ✅ | ✅ | ❌ | ❌ |
| P3 | ✅ | ❌ | ❌ | ❌ |

## Non-Goals (Must Never)

- Notification delivery blocks attendance scan response
- Notification creation blocks session activation
- FCM send blocks WS dispatch (runs in parallel via `asyncio.gather`)
- SmartBoard notification rendering blocks scan processing
