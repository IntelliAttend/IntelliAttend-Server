# Notification State Machines

## 1. NotificationMaster States

```
    ┌─────────┐
    │  DRAFT  │
    └────┬────┘
         │
    ┌────▼──────┐
    │ SCHEDULED │
    └────┬──────┘
         │
    ┌─────▼───────┐
    │ DISPATCHING │
    └─────┬───────┘
          │
    ┌─────▼────┐
    │  ACTIVE  │
    └─────┬────┘
          │
    ┌─────▼──────┐
    │  EXPIRED   │
    └─────┬──────┘
          │
    ┌─────▼───────┐
    │  ARCHIVED   │
    └─────────────┘
```

### Allowed Transitions

| From | To | Condition | Trigger |
|---|---|---|---|
| DRAFT | SCHEDULED | `scheduled_at` is set | `POST /notifications/{id}/status` |
| DRAFT | DISPATCHING | Immediate send requested | `POST /notifications/{id}/status` |
| DRAFT | ARCHIVED | Admin cancels draft | `POST /notifications/{id}/status` |
| SCHEDULED | DISPATCHING | Scheduled time reached. Or admin force-sends early. | System scheduler or `POST /notifications/{id}/status` |
| SCHEDULED | ARCHIVED | Admin cancels before dispatch | `POST /notifications/{id}/status` |
| DISPATCHING | ACTIVE | Fan-out completes successfully | System (fan_out function) |
| ACTIVE | EXPIRED | `expires_at` reached. Or admin expires early. | System scheduler or `POST /notifications/{id}/status` |
| EXPIRED | ARCHIVED | Admin archives | `POST /notifications/{id}/status` |

### Illegal Transitions (Return 422)

| From | To | Error Code |
|---|---|---|
| DRAFT | ACTIVE | ILLEGAL_TRANSITION_DRAFT_ACTIVE |
| DRAFT | EXPIRED | ILLEGAL_TRANSITION_DRAFT_EXPIRED |
| SCHEDULED | ACTIVE | ILLEGAL_TRANSITION_SCHEDULED_ACTIVE |
| SCHEDULED | EXPIRED | ILLEGAL_TRANSITION_SCHEDULED_EXPIRED |
| DISPATCHING | DRAFT | ILLEGAL_TRANSITION_DISPATCHING_DRAFT |
| DISPATCHING | SCHEDULED | ILLEGAL_TRANSITION_DISPATCHING_SCHEDULED |
| ACTIVE | DRAFT | ILLEGAL_TRANSITION_ACTIVE_DRAFT |
| ACTIVE | SCHEDULED | ILLEGAL_TRANSITION_ACTIVE_SCHEDULED |
| ACTIVE | DISPATCHING | ILLEGAL_TRANSITION_ACTIVE_DISPATCHING |
| EXPIRED | DRAFT | ILLEGAL_TRANSITION_EXPIRED_DRAFT |
| EXPIRED | ACTIVE | ILLEGAL_TRANSITION_EXPIRED_ACTIVE |
| EXPIRED | DISPATCHING | ILLEGAL_TRANSITION_EXPIRED_DISPATCHING |
| ARCHIVED | Any | ILLEGAL_TRANSITION_ARCHIVED |

### Partially-Applied Transition Recovery

If a transition fails mid-way (e.g., fan-out starts DISPATCHING→ACTIVE but DB write fails after some StoredNotifications are created):

1. Status remains DISPATCHING
2. System retries fan-out on next scheduler tick
3. StoredNotifications already created are NOT re-created (no `event_id` collision because each fan-out call generates new UUIDs)
4. Manual override: admin can force ARCHIVE via `POST /notifications/{id}/status`

## 2. StoredNotification Lifecycle

```
Created (event_id assigned)
  │
  ├── read() → marked as read
  │
  ├── acknowledge() → acknowledged + acknowledged_at set
  │
  └── dismiss() → dismissed + dismissed_at set
```

| Field | Set By | When |
|---|---|---|
| `read` | `PATCH /user/notifications/{id}/read` | On first read |
| `acknowledged` | `PATCH /user/notifications/{id}/acknowledge` | On user acknowledge |
| `acknowledged_at` | Same as above | UTC timestamp |
| `dismissed` | `PATCH /user/notifications/{id}/dismiss` | On user dismiss |
| `dismissed_at` | Same as above | UTC timestamp |

Once acknowledged or dismissed, the StoredNotification is immutable for those fields (idempotent PATCH returns 200 without side effects).

## 3. DeviceToken States

```
Active
  │
  └── FCM returns UnregisteredError → active = false
  │
  └── FCM returns InvalidArgumentError → active = false
  │
  └── Re-register (same platform) → old token active = false, new token active = true
```

Inactive tokens are excluded from FCM fan-out. They are NOT deleted (audit trail).
