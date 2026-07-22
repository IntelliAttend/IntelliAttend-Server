# SmartBoard Notification Display Contract (v1.0)

## Overview

SmartBoards receive real-time notifications/alerts from the server over the **same WebSocket connection** used for attendance sync. The server broadcasts notification events to the `board:{board_id}` room, and the board client must render them according to the `display_mode` field.

---

## 1. Notification Event Payload

All notifications arrive as a single WebSocket message with this envelope:

```json
{
  "event_id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
  "event_type": "notification",
  "version": 1,
  "institution_id": "inst_001",
  "timestamp": "2026-06-26T10:30:00.123456Z",
  "payload": {
    "notification_id": "n-abc123",
    "version": 1,
    "priority": "P1",
    "notification_type": "emergency",
    "display_mode": "full_screen",
    "severity": null,
    "title": "Emergency Evacuation",
    "body": "Fire reported in Block A. All occupants must evacuate immediately.",
    "requires_acknowledgement": true,
    "duration_seconds": 60,
    "data": {
      "smart_board_id": "IASB-4208",
      "source": "board_service",
      "display_mode": "full_screen",
      "duration_seconds": 60
    }
  }
}
```

### Field Reference

| Field | Type | Description |
|-------|------|-------------|
| `event_id` | UUID string | Unique event ID for dedup on reconnect |
| `event_type` | `"notification"` | Always "notification" — distinguish from attendance events |
| `payload.notification_id` | string | Persistent DB ID for this notification |
| `payload.priority` | `"P1"` \| `"P2"` \| `"P3"` | Priority tier |
| `payload.notification_type` | string | `emergency` \| `alert` \| `warning` \| `system` \| `attendance` \| `message` \| `info` |
| **`payload.display_mode`** | string | **Which render mode to use — see §2 below** |
| `payload.severity` | int \| null | Optional severity scale |
| `payload.title` | string \| null | Alert headline |
| `payload.body` | string \| null | Alert message body |
| `payload.requires_acknowledgement` | bool | Whether board must wait for explicit dismiss |
| `payload.duration_seconds` | int \| null | Display duration before dismiss is allowed (§3) |
| `payload.data` | object | Additional context (board_id, etc.) |

---

## 2. The Four Display Modes

The `display_mode` field tells the board exactly how to render the notification.

### 2.1 `full_screen` — Emergency

**When:** Admin selects "Emergency" in the panel.

**Rendering Requirements:**
- **Take over the entire display** — no other UI visible (no seat grid, no header, no clock)
- Background: solid color (red `#D32F2F` recommended) or full-screen dark overlay
- Title in large bold white text at center
- Body/message below the title
- No interactive elements during the **blocking period**
- After the blocking period expires, show a **dismiss button** (or "Acknowledge" button if `requires_acknowledgement: true`)
- Playing an audible alert (siren tone) is strongly recommended

**Behavior:**
```
[CONNECT] → Show full-screen overlay → [N seconds pass] → Show dismiss button → [User taps] → Return to normal UI
```

### 2.2 `overlay` — Alert / P1

**When:** Admin selects "Alert (P1)" in the panel.

**Rendering Requirements:**
- Render a **card/overlay on top of existing UI**
- **Blur the background** behind the card (use backdrop blur)
- **Block all touch events** on the blurred area during the blocking period
- Card position: centered, with title, body, and the threat/alert icon
- After the blocking period expires, show a **dismiss button** at the bottom of the card
- Card background: semi-transparent dark with a colored accent bar (red/orange)

**Behavior:**
```
[CONNECT] → Show blurred overlay card → [N seconds pass, touch blocked] → Show dismiss button → [User taps dismiss] → Card fades out, UI restored
```

### 2.3 `reminder` — Warning / P2

**When:** Admin selects "Warning (P2)" or "System (P2)" in the panel.

**Rendering Requirements:**
- Render a **dismissible card** on top of existing UI
- **No background blur** — the card slides in from the top or appears as a toast
- **No touch blocking** — user can interact with the UI behind it
- Card shows title, body, and a close/dismiss (×) button immediately
- Card auto-dismisses after a reasonable timeout (client-chosen, ~15 seconds) if not manually dismissed

**Behavior:**
```
[CONNECT] → Show reminder card (dismissible immediately) → [User taps ×] OR [15s timeout] → Card slides out
```

### 2.4 `default` — Info / P3

**When:** Admin selects any P3 type (Attendance, Message, Info).

**Rendering Requirements:**
- **Do NOT show on the main display** — only add to the notification panel/bell icon
- No overlay, no interruption of current UI
- The notification appears in a notification drawer (accessible via bell/icon tap)
- Title and body shown in a standard notification list item

**Behavior:**
```
[CONNECT] → Silently add to notification inbox → [User opens notification panel] → Display in list
```

---

## 3. Duration & Timer Behavior

### 3.1 Duration Field

The `duration_seconds` field specifies how long the board must block touch / show the notification before the dismiss action becomes available.

| display_mode | duration_seconds default | Behavior |
|---|---|---|
| `full_screen` | 60 (configurable by admin, min 10) | Full-screen for N seconds, then show dismiss |
| `overlay` | 60 (configurable by admin, min 10) | Blur overlay for N seconds, touch blocked, then show dismiss |
| `reminder` | Not sent / null | Immediately dismissible, client-chosen auto-dismiss ~15s |
| `default` | Not sent / null | No display behavior |

### 3.2 Timer Implementation

```typescript
// Pseudocode for overlay/blocking behavior
const BLOCK_DURATION_MS = (payload.duration_seconds ?? 60) * 1000;
let blocked = true;

// Block all touch for the duration
setTimeout(() => {
  blocked = false;
  renderDismissButton(); // Show the dismiss button
}, BLOCK_DURATION_MS);

// Show a countdown on the card (optional but recommended)
renderCountdown(BLOCK_DURATION_MS);

// On dismiss tap:
function onDismiss() {
  if (blocked) return; // Ignore touch during block period
  sendDismissAck(notification_id); // Send acknowledgment to server
  closeOverlay();
}
```

### 3.3 Timer Display (Recommended)

- Show a **circular countdown timer** on the notification card for `full_screen` and `overlay` modes
- When timer reaches 0, the countdown ring turns into a **dismiss/check icon**

---

## 4. Dismiss & Acknowledgement Flow

### 4.1 When User Taps Dismiss

The board should send an acknowledgement to the server:

```
PATCH  /api/v1/user/notifications/{notification_id}/acknowledge
Authorization: Bearer <board_access_token>
```

**Success response:**
```json
{ "status": "acknowledged" }
```

If `requires_acknowledgement` is `true` in the payload, the server tracks that this board acknowledged the alert. This is used for compliance/audit trails.

### 4.2 Dismiss Tracking

- When the user dismisses, the server increments `dismiss_count` in notification metrics
- If the board reconnects and receives the same `event_id`, it should **not** re-show a previously acknowledged notification
- Use a local set of dismissed `event_id` values keyed by `notification_id`:
```typescript
const dismissedIds = new Set<string>();
// On dismiss:
dismissedIds.add(payload.notification_id);
// On reconnect, check against this set before rendering
```

### 4.3 Reconnection Dedup

On WebSocket reconnect, the server may re-send the last notification event. The client must:
1. Check `event_id` — if already processed, skip
2. Check `notification_id` — if in `dismissedIds` set, skip and send the acknowledge call again

---

## 5. WebSocket Room & Message Flow

```
AdminPanel ──POST /api/v2/admin/smartboards/notify──→ Server
                                                      │
                                          BoardNotificationService
                                          (stores + broadcasts)
                                                      │
                                              ┌───────┴───────┐
                                              ▼               ▼
                                        Redis Pub/Sub     DB Store
                                     (cross-replica)   (StoredNotification)
                                              │               │
                                              ▼               ▼
                                   ConnectionManager.broadcast_to_board(board_id)
                                              │
                                              ▼
                                   board:{board_id} room
                                              │
                                              ▼
                                      SmartBoard WS Client
                                      (parse display_mode → render)
```

### Message Flow for Notification from Server to Board

1. Admin composes alert in AdminPanel (or server triggers system alert)
2. Server calls `BoardNotificationService.send_notification()` or `WebSocketDispatchService.dispatch_to_user()`
3. Service builds payload via `build_notification_payload()` with `display_mode` field
4. Service broadcasts to room `board:{board_id}` via `manager.broadcast_to_board()`
5. Board WS client receives the JSON message
6. Client checks `event_type == "notification"` and routes to notification handler
7. Client reads `payload.display_mode` to determine rendering
8. Client renders according to the mode (full_screen / overlay / reminder / default)

---

## 6. Priority Reference

| Admin Panel Option | `notification_type` | `priority` | `display_mode` | Board Behavior |
|---|---|---|---|---|
| Emergency | `emergency` | P1 | `full_screen` | Full-screen takeover, blocks touch N sec, then dismiss |
| Alert (P1) | `alert` | P1 | `overlay` | Blur card on top, blocks touch N sec, then dismiss |
| Warning (P2) | `warning` | P2 | `reminder` | Dismissible card, no blur, immediate dismiss |
| System (P2) | `system` | P2 | `reminder` | Dismissible card, no blur, immediate dismiss |
| Attendance (P3) | `attendance` | P3 | `default` | Notification panel only |
| Message (P3) | `message` | P3 | `default` | Notification panel only |
| Info (P3) | `info` | P3 | `default` | Notification panel only |

### `priority` vs `display_mode`

- `priority` tells the **server** how to handle delivery (P1 = stores full audience list for audit, P2/P3 = aggregated counts)
- `display_mode` tells the **board client** how to render (full_screen / overlay / reminder / default)
- Emergency and Alert are both P1 priority, but **render completely differently**

---

## 7. all_clear — Recovering from Emergency

After an emergency notification, the admin may send an **all-clear** to dismiss the emergency state from all boards.

This is a separate notification with `notification_type: "all_clear"` and `display_mode: "full_screen"` containing a clear message.

The board client should detect this and **restore normal UI**:

```typescript
if (payload.display_mode === 'full_screen' && payload.notification_type === 'all_clear') {
  // Remove full-screen emergency overlay
  // Show a brief "All Clear" toast/confirmation (3 seconds)
  // Return to normal attendance/seat-grid display
}
```

---

## 8. Notification Panel (P3 Inbox)

For `display_mode: "default"` (P3), the board must maintain a **notification inbox** accessible from the main UI:

- Bell icon in the header/badge area
- Badge shows unread count (number of P3 notifications received since last viewed)
- Tapping the bell opens a drawer/modal listing notifications
- Each item shows: title, body, timestamp (formatted from `timestamp` field)
- User can tap to mark as read (PATCH `/api/v1/user/notifications/{notification_id}/read`)

---

## 9. Testing Without a Backend

For development/testing, here's a sample WebSocket message you can send manually:

```json
{
  "event_id": "test-001",
  "event_type": "notification",
  "version": 1,
  "institution_id": "inst_test",
  "timestamp": "2026-06-26T10:30:00Z",
  "payload": {
    "notification_id": "n-test-001",
    "version": 1,
    "priority": "P1",
    "notification_type": "emergency",
    "display_mode": "full_screen",
    "title": "TEST: Emergency Evacuation",
    "body": "This is a test emergency message. The board should show this in full-screen mode.",
    "requires_acknowledgement": true,
    "duration_seconds": 10,
    "data": {
      "display_mode": "full_screen",
      "duration_seconds": 10
    }
  }
}
```

Test each display mode:
| Test Case | Change `display_mode` | Expected Behavior |
|-----------|----------------------|-------------------|
| Emergency | `full_screen` | Full red screen takeover, 10s block, then dismiss |
| Alert P1 | `overlay` | Blur overlay card, 10s block, then dismiss |
| Warning P2 | `reminder` | Dismissible card, no blocking |
| Info P3 | `default` | Notification panel entry only |
| All Clear | `full_screen` + `notification_type: "all_clear"` | Remove emergency, show toast |

---

## 10. Implementation Checklist for Board Team

- [ ] Connect to WebSocket and join `board:{board_id}` room
- [ ] Parse `event_type == "notification"` messages
- [ ] Route to notification handler based on `display_mode`
- [ ] Implement `full_screen` — full-screen takeover with red background, centered title/body, timer, dismiss button
- [ ] Implement `overlay` — blur backdrop card, touch blocking, timer, dismiss button
- [ ] Implement `reminder` — dismissible card, no blocking, auto-dismiss after ~15s
- [ ] Implement `default` — notification panel/bell inbox, no UI interruption
- [ ] Implement circular countdown timer for blocking modes
- [ ] Implement dismiss acknowledgement API call (`PATCH .../acknowledge`)
- [ ] Implement local dedup set for `event_id` / `notification_id`
- [ ] Implement `all_clear` recovery
- [ ] Reconnection: re-acknowledge dismissed notifications on reconnect
- [ ] Notification panel badge count with unread tracking
