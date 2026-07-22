# IntelliAttend Notification System — Implementation Plan

> Last updated: 2026-06-22
> Phase: 1 (Core: Model + API + WebSocket delivery)
> Architecture score target: 9.7/10

---

## Architecture Overview

### Tenant Isolation

Every table has `institution_id` FK → `institutions.id`. Every query filters by `institution_id`. This maps to the `tenant_id` concept described in design — using the existing `institution_id` pattern already in the codebase.

```
One college  →  Many colleges  →  University group
    ↓                ↓                   ↓
institution_id  institution_id     institution_id
```

No cross-tenant leak possible. Even with manual API calls, you get zero rows for other tenants.

### Notification State Machine

```
DRAFT
  ↓
SCHEDULED
  ↓
DISPATCHING
  ↓
ACTIVE
  ↓
EXPIRED
  ↓
ARCHIVED
```

- **DRAFT**: Admin composing, not yet sent
- **SCHEDULED**: Future-dated, waiting for dispatch
- **DISPATCHING**: Currently being fanned out to users
- **ACTIVE**: Delivered and live
- **EXPIRED**: Past `expires_at` or manually expired
- **ARCHIVED**: Old, hidden from normal views

### Audience Snapshot (Audit, Not Delivery)

`notification_audience` stores `total_count` + `snapshot_hash` (SHA-256 of resolved user IDs). NO `resolved_user_ids` array for large notifications.

For **P1 Emergency, Legal audit, Compliance events** only:
`notification_audience_members` table with one row per user.

Design principle: 99% of notifications don't need full user-ID snapshots. Only emergencies and compliance events do.

### Event Idempotency — Universal Event Contract

Every dispatch carries:

```json
{
  "event_id": "<uuid>",
  "event_type": "notification",
  "version": 1,
  "institution_id": "...",
  "timestamp": "...",
  "payload": { ... }
}
```

Clients store `last_processed_event_id` to deduplicate. The `event_id` is also stored in `stored_notifications.event_id` for server-side dedup.

This same envelope will be reused later for:
- `attendance_marked`
- `attendance_session_started`
- `faculty_message`
- `placement_alert`
- `exam_alert`
- `emergency_alert`

### Delivery Rows — Lazy Creation

`notification_deliveries` created on:
- First interaction (read / dismiss / acknowledge)
- Successful WebSocket acknowledgement
- Successful FCM acknowledgement

NOT pre-created for all users at dispatch time. This avoids 50k+ rows per notification.

### SmartBoard P1 Persistence (Phase 3)

Board firmware persists P1 notifications locally. On restart, re-enters takeover. `all_clear` clears local state. Emergency state survives power loss, app crash, network loss.

---

## Data Models (All PostgreSQL, All Multi-Tenant)

### `notifications` — Master table (what admin creates)

| Column | Type | Notes |
|--------|------|-------|
| `id` | `String(36) PK` | UUID |
| `institution_id` | `String(20) FK→institutions` | **Tenant isolation. Every query uses this.** |
| `version` | `Integer, default=1` | Increments on edit |
| `source_type` | `String(20)` | `admin`, `system`, `attendance`, `academic`, `placement`, `emergency` |
| `notification_type` | `String(20)` | `broadcast`, `emergency`, `attendance`, `academic`, `placement`, `system`, `chat` |
| `priority` | `String(3)` | `P1`, `P2`, `P3` |
| `severity` | `Integer, nullable` | 1 (highest) → 6 (lowest). Only meaningful for P1 |
| `status` | `String(20), default=DRAFT` | State machine: `DRAFT → SCHEDULED → DISPATCHING → ACTIVE → EXPIRED → ARCHIVED` |
| `title` | `String(255), nullable` | |
| `body` | `Text, nullable` | |
| `target_spec` | `JSON, nullable` | `{"scope":"section","refs":["uuid"]}` — the intent |
| `audience_count` | `Integer, nullable` | Frozen at dispatch time |
| `audience_hash` | `String(64), nullable` | SHA-256 of resolved user IDs |
| `requires_acknowledgement` | `Boolean, default=false` | True for P1 fire/lockdown |
| `created_by` | `String(128), nullable` | User ID |
| `created_at` | `DateTime` | |
| `updated_at` | `DateTime` | |
| `scheduled_at` | `DateTime, nullable` | For timed delivery |
| `expires_at` | `DateTime, nullable` | Auto-expire after |

### `notification_deliveries` — Per-user delivery tracking (lazy)

| Column | Type | Notes |
|--------|------|-------|
| `id` | `String(36) PK` | UUID |
| `institution_id` | `String(20) FK→institutions` | Tenant isolation |
| `notification_id` | `String(36) FK→notifications` | |
| `user_id` | `String(128) FK→users` | |
| `channels` | `JSON, nullable` | Channels targeted: `["ws","fcm","board"]` |
| `ws_status` | `String(10), default=pending` | `pending`, `delivered`, `failed` |
| `fcm_status` | `String(10), default=pending` | `pending`, `delivered`, `failed` |
| `board_status` | `String(10), default=pending` | `pending`, `delivered`, `failed` |
| `acknowledged` | `Boolean, default=false` | |
| `acknowledged_at` | `DateTime, nullable` | |
| `read` | `Boolean, default=false` | |
| `read_at` | `DateTime, nullable` | |
| `dismissed` | `Boolean, default=false` | |
| `dismissed_at` | `DateTime, nullable` | |
| `first_delivered_at` | `DateTime, nullable` | When WS/FCM ack received |
| `error` | `Text, nullable` | Failure detail |
| `created_at` | `DateTime` | |

### `notification_preferences` — Per-user channel opt-in

| Column | Type | Notes |
|--------|------|-------|
| `id` | `String(36) PK` | UUID |
| `user_id` | `String(128) FK→users` | |
| `institution_id` | `String(20) FK→institutions` | |
| `channel` | `String(10)` | `ws`, `fcm`, `email` |
| `priority_min` | `String(3), default=P3` | Minimum priority to deliver on this channel |
| `enabled` | `Boolean, default=true` | |
| `created_at` | `DateTime` | |
| *Unique* | `(user_id, channel)` | One preference per channel per user |

P1 always overrides preferences.

### `notification_audience` — Audit snapshot (1 row per notification)

| Column | Type |
|--------|------|
| `notification_id` | `String(36) PK FK→notifications` |
| `institution_id` | `String(20) FK→institutions` |
| `target_spec` | `JSON, nullable` | Original spec |
| `total_count` | `Integer` | Number of resolved users |
| `snapshot_hash` | `String(64), nullable` | SHA-256 of resolved user IDs |
| `snapshot_taken_at` | `DateTime` | |

### `notification_audience_members` — Full member list (P1/Emergency/Compliance only)

| Column | Type |
|--------|------|
| `notification_id` | `String(36) FK→notifications` |
| `user_id` | `String(128) FK→users` |
| `institution_id` | `String(20) FK→institutions` |
| *Composite PK* | `(notification_id, user_id)` |

### `stored_notifications` — Extended inbox (backward compat)

Existing columns preserved. New columns added:

| New Column | Type | Notes |
|-----------|------|-------|
| `notification_id` | `String(36) FK→notifications, nullable` | Link to master |
| `priority` | `String(3), nullable` | P1/P2/P3 |
| `notification_type` | `String(20), nullable` | |
| `severity` | `Integer, nullable` | |
| `requires_acknowledgement` | `Boolean, default=false` | |
| `acknowledged` | `Boolean, default=false` | |
| `acknowledged_at` | `DateTime, nullable` | |
| `event_id` | `String(36), nullable, indexed` | For idempotency |

---

## Implementation Phases

### Phase 1 (NOW) — Core: Model + API + WebSocket

**Goal**: Admin → Send notification → Student receives instantly

| Step | Files | What |
|------|-------|------|
| 1 | `models/notification_master.py` | NotificationMaster model |
| 2 | `models/notification_delivery.py` | NotificationDelivery model |
| 3 | `models/notification_preference.py` | NotificationPreference model |
| 4 | `models/notification_audience.py` | NotificationAudience + NotificationAudienceMember |
| 5 | `models/notification.py` | Extend StoredNotification (columns only) |
| 6 | `models/__init__.py` | Export new models |
| 7 | `schemas/notification_schema.py` | All Pydantic request/response schemas |
| 8 | `services/notification/__init__.py` | Package init |
| 9 | `services/notification/dispatch_websocket.py` | WS dispatch (universal event contract) |
| 10 | `services/notification/notification_fanout_service.py` | Target resolution → audience snapshot → dispatch orchestration |
| 11 | `services/system/broadcast_helper.py` | Add `build_notification_payload()` |
| 12 | `api/v1/user_notifications.py` | Full API router (CRUD + interact) |
| 13 | `main.py` | Uncomment import + router |

**Verification**: `python -m pytest` + lint

### Phase 2 — FCM + Preferences + Read Receipts

| Step | What |
|------|------|
| 1 | `services/notification/dispatch_fcm.py` | FCM topic dispatch (tenant-namespaced) |
| 2 | Preference filtering in fan-out service |
| 3 | Delivery analytics (sent/delivered/read/dismissed rates) |

### Phase 3 — SmartBoard Emergency Takeover + Acknowledgements

| Step | What |
|------|------|
| 1 | `dispatch_board.py` | Board WS event + stored_notifications persist |
| 2 | Board P1 local persistence contract |
| 3 | P1 acknowledgement flow |
| 4 | `notification_audience_members` for P1 |

### Phase 4 — Scheduling + Expiry + Analytics

| Step | What |
|------|------|
| 1 | Scheduler service (Scheduled notifications) |
| 2 | Expiry job (cron: mark EXPIRED) |
| 3 | Analytics endpoints (delivery funnel) |
| 4 | Observability (metrics, traces) |

---

## API Endpoints (Phase 1)

All under `/api/v1/notifications`. Auth required. Scoped by `institution_id`.

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/notifications` | Create + dispatch notification |
| `GET` | `/notifications` | List notifications (admin: institution scope, user: own) |
| `GET` | `/notifications/{id}` | Get single notification detail |
| `PATCH` | `/notifications/{id}/status` | Update status (ACTIVE → EXPIRED, etc.) |
| `PATCH` | `/notifications/{id}/read` | Mark as read (creates delivery if absent) |
| `PATCH` | `/notifications/{id}/acknowledge` | Acknowledge receipt (for P1) |
| `PATCH` | `/notifications/{id}/dismiss` | Dismiss notification |
| `GET` | `/notifications/preferences` | Get user's preferences |
| `PATCH` | `/notifications/preferences` | Update user's preferences |

---

## Key Files Reference

### New Files

| File | Lines | Purpose |
|------|-------|---------|
| `backend/app/models/notification_master.py` | ~55 | NotificationMaster ORM model |
| `backend/app/models/notification_delivery.py` | ~55 | NotificationDelivery ORM model |
| `backend/app/models/notification_preference.py` | ~40 | NotificationPreference ORM model |
| `backend/app/models/notification_audience.py` | ~40 | NotificationAudience + NotificationAudienceMember |
| `backend/app/schemas/notification_schema.py` | ~120 | All Pydantic schemas |
| `backend/app/api/v1/user_notifications.py` | ~250 | API router |
| `backend/app/services/notification/__init__.py` | ~1 | Package init |
| `backend/app/services/notification/dispatch_websocket.py` | ~45 | WS dispatch service |
| `backend/app/services/notification/notification_fanout_service.py` | ~120 | Fan-out orchestration |

### Modified Files

| File | Changes |
|------|---------|
| `backend/app/models/notification.py` | Add 7 new columns (FK, priority, event_id, etc.) |
| `backend/app/models/__init__.py` | Add 5 new model imports |
| `backend/app/services/system/broadcast_helper.py` | Add `build_notification_payload()` function |
| `backend/app/main.py` | Uncomment user_notifications import + router |

---

## Coding Conventions

### Model Style
- **New models**: Use `Mapped[...]` + `mapped_column(...)` (SQLAlchemy 2.0 style, matching `User`, `Institution`)
- **Existing `StoredNotification`**: Keep `Column()` style for consistency within the file; just add new columns
- **Primary keys**: `String(36)` for UUIDs (matching existing pattern)
- **Foreign keys**: Match the referenced column type exactly
- **Timestamps**: `datetime.now(timezone.utc).replace(tzinfo=None)` pattern (naive UTC, matching codebase)
- **Enums**: `String` columns + `CheckConstraint` (matching `User.role` pattern)
- **Tenant isolation**: `institution_id` column on every model, not `tenant_id` (consistent with codebase)

### Import Pattern
```python
from sqlalchemy import String, Boolean, Integer, Text, DateTime, JSON, ForeignKey, CheckConstraint, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from datetime import datetime, timezone
from app.models.base import Base
```

### API Route Pattern
```python
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.core.database import get_db
from app.core.auth import get_current_user
from app.models.user import User
```

---

## Target Resolution Logic

The `target_spec` JSONB resolves differently based on scope:

```python
{"scope": "section", "refs": ["section-uuid-1", "section-uuid-2"]}
  → SELECT user_id FROM enrollments WHERE section_id IN (...)

{"scope": "department", "refs": ["dept-uuid-1"]}
  → SELECT section_id FROM sections WHERE department_id IN (...)
  → THEN resolve sections to user_ids

{"scope": "institution", "refs": []}
  → SELECT id FROM users WHERE institution_id = ? AND is_active = true

{"scope": "users", "refs": ["user-uuid-1", "user-uuid-2"]}
  → Use refs directly
```

For Phase 1, implement `section`, `users`, and `institution` scopes.
