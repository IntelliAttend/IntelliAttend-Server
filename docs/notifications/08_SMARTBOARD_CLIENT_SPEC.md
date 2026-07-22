# SmartBoard Client Specification

## 1. Responsibilities

The SmartBoard application MUST:

- Maintain persistent WebSocket connection to `wss://{server}/ws`
- Subscribe to `board:{board_id}` room
- Render notifications according to priority
- Persist P1 (emergency) notifications locally
- Survive reboot and restore emergency state
- Never block attendance scan processing during notification display

## 2. WebSocket Connection

### Connect

```
wss://{server}/ws?token={board_jwt}
```

Subscribe to `board:{board_id}` after authentication.

### Reconnect

On disconnect: exponential backoff (1s, 2s, 4s, 8s, max 30s). Continue indefinitely.

### Heartbeat

Server sends periodic ping. Board must respond with pong. If no ping for 60s, treat as disconnected and reconnect.

## 3. Priority Handling

Board display behavior depends on priority level **and** current screen state:

| Board State | P1 (Emergency) | P2 | P3 |
|---|---|---|---|
| **Active class session** | Full-screen takeover, override | Hidden (tray only) | Hidden (tray only) |
| **Idle (between classes)** | Full-screen takeover | Show as card overlay | Hidden (tray only) |
| **Break mode** | Full-screen takeover | Show as card overlay | Show as card or tray |

### P1 — Emergency (Full-Screen Takeover, All States)

```
┌─────────────────────────────────────┐
│          🚨  EMERGENCY              │
│                                     │
│          FIRE ALARM                 │
│          Block A - Floor 3          │
│                                     │
│          ⚠️  PRECAUTIONS            │
│          • Evacuate immediately     │
│          • Use nearest exit         │
│          • Do not use elevators     │
│          • Assemble at ground       │
│                                     │
│          ┌─────────────────┐        │
│          │   ACKNOWLEDGE   │        │
│          └─────────────────┘        │
└─────────────────────────────────────┘
```

Behavior:

- **Overrides any active session** — even if a class is running, P1 replaces the screen
- Block all scan functionality during takeover
- Play alarm sound (looping, until acknowledged)
- **Alarm duration:** Loop until faculty/admin acknowledges via SmartBoard or server marks notification as acknowledged.
- Display emergency type, location, **instructions**, and **precautions** from payload
- Local persistence (see §5)
- After acknowledgment: return to previous screen, keep notification badge visible

**Emergency payload data fields:**

```json
"data": {
  "emergency_type": "fire | lockdown | medical | evacuation | custom",
  "location": "Block A - Floor 3",
  "instructions": "Evacuate immediately via nearest exit",
  "precautions": "Do not use elevators. Follow floor warden.",
  "all_clear": false
}
```

When `all_clear: true` arrives, board clears the P1 overlay and returns to normal state.

### P2 — Class Transitions & Idle Screen

```
┌─────────────────────────────────┐
│ 📢  Exam Notice                 │
│     Final exams start Dec 10    │
│     ┌─────┐  ┌──────┐         │
│     │ View │  │ Dismiss│        │
│     └─────┘  └──────┘         │
└─────────────────────────────────┘
```

Behavior:

- **Displayed only when class completes** or board is on **idle screen**
- Does NOT show during active attendance sessions
- Display as overlay card at top of screen
- Does NOT block attendance scanning
- Auto-dismiss after 10s or on user dismiss
- Card can be re-opened from notification tray

### P3 — Break-Only Notifications

Behavior:

- **Displayed only during scheduled breaks** (lunch, short breaks between periods)
- Hidden during active sessions and idle transition periods
- Show as card overlay or notification tray entry
- Auto-dismiss after 5s
- Can be re-opened from notification tray

Board determines break mode from the timetable data received during hydration (`/board/hydrate`). Period gaps = break windows.

## 4. Multiple Emergency Handling

If a second P1 emergency arrives while first is active:

```
┌─────────────────────────────────────┐
│   🚨  EMERGENCY                     │
│                                     │
│   Active emergencies: 2             │
│   ─────────────────────────         │
│                                     │
│   1. 🔴 FIRE - Block A              │
│   2. 🟡 LOCKDOWN - Block C          │
│                                     │
│   Swipe to view details             │
└─────────────────────────────────────┘
```

- Stack emergencies by arrival time
- Show count of active emergencies
- Allow swiping between them
- Each must be acknowledged independently
- As each is acknowledged, remove from stack
- When last emergency is acknowledged, return to previous screen

## 5. Local Persistence (P1 Only)

### Storage Format

| Key | Value | TTL |
|---|---|---|
| `notification:p1:{event_id}` | Full JSON payload | 48h |
| `notification:p1:active` | JSON array of active P1 event_ids | 48h |

### On P1 Receive

1. Write full notification payload to `notification:p1:{event_id}`
2. Add `event_id` to `notification:p1:active` list
3. Display emergency takeover

### On P1 Acknowledge

1. Remove `event_id` from `notification:p1:active`
2. Keep `notification:p1:{event_id}` for audit (mark as `acknowledged: true`)
3. If `notification:p1:active` is empty → return to normal screen

### On Reboot

1. Read `notification:p1:active` from local storage
2. For each active `event_id`, reload payload from `notification:p1:{event_id}`
3. Re-display emergency takeover for all unacknowledged emergencies
4. Reconnect WebSocket
5. If server confirms emergency is resolved, clear local persistence

## 6. Notification Tray

Slide-in panel from right edge showing recent notifications:

| Priority | Color | Behavior |
|---|---|---|
| P1 | Red | Always visible, cannot be removed until acknowledged |
| P2 | Yellow | Visible, can be dismissed |
| P3 | Gray | Visible, can be dismissed |

## 7. Post-Reboot Sequence

```
Board powers on
  │
  ├── 1. Initialize display
  ├── 2. Check local storage for active P1 emergencies
  │     └── If found → display emergency takeover immediately
  ├── 3. Connect WebSocket
  ├── 4. Authenticate (board JWT)
  ├── 5. Subscribe to board:{board_id}
  ├── 6. Fetch current session state from server
  ├── 7. Fetch any missed notifications
  ├── 8. If no emergency → render normal attendance screen
  └── [Emergency cleared by server during step 6/7 → clear local persistence]
```

## 8. Ownership Boundary

| Component | Owner |
|---|---|
| Emergency overlay rendering | SmartBoard team |
| Alarm sound management | SmartBoard team |
| Local persistence read/write | SmartBoard team |
| Notification generation and delivery | Server team |
| Authorization and priority | Server team |
| Acknowledgment API | Server team |

## 9. Key Server APIs for SmartBoard

| Endpoint | Purpose |
|---|---|
| `POST /api/v1/notifications` | Create + dispatch notification (admin) |
| `GET /api/v1/notifications` | List notifications (admin scoped) |
| `GET /api/v1/notifications/{id}` | Fetch full notification details |
| `PATCH /api/v1/notifications/{id}/status` | Update notification status (state machine) |
| `GET /api/v1/user/notifications` | User inbox (paginated, unread_first) |
| `PATCH /api/v1/user/notifications/{id}/read` | Mark notification as read |
| `PATCH /api/v1/user/notifications/{id}/acknowledge` | Acknowledge emergency (P1) |
| `PATCH /api/v1/user/notifications/{id}/dismiss` | Dismiss notification |
| `GET /api/v1/notifications/{id}/metrics` | Delivery funnel metrics |
| `POST /api/v1/device/register-token` | Register FCM token for offline delivery |
| `GET /api/v1/notifications/preferences` | Get notification channel preferences |
| `PATCH /api/v1/notifications/preferences` | Update notification channel preferences |
