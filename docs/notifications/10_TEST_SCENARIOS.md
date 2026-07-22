# Test Scenarios — Given / When / Then

## Student Team

### TEST-NOTIF-STUDENT-001 — Basic WS Delivery

```
Given:  Student is connected via WebSocket
When:   Server dispatches attendance_marked notification
Then:   Inbox item is created with correct title, body, data.session_id
        Badge count increments by 1
        In-app banner is displayed
```

### TEST-NOTIF-STUDENT-002 — WS + FCM Dedup

```
Given:  Student receives WS notification with event_id = "E1"
When:   FCM notification with same event_id = "E1" arrives
Then:   Second notification is discarded
        Badge count does NOT increment
        No duplicate inbox item created
```

### TEST-NOTIF-STUDENT-003 — FCM Only (App Killed)

```
Given:  App is killed (no WebSocket connection)
When:   Server dispatches attendance_marked notification via FCM
Then:   FCM data payload is received by OS
        System notification is displayed
        On app open, inbox item exists
        Event ID is cached in dedup store
```

### TEST-NOTIF-STUDENT-004 — Dedup Cache Persists Restart

```
Given:  Dedup cache contains event_ids in local storage
When:   App restarts
Then:   Cache is loaded from storage
        Duplicate WS event_id is discarded
        Cache does not contain event_ids older than 24h
```

### TEST-NOTIF-STUDENT-005 — Dedup Cache Limit

```
Given:  Dedup cache has 1000 entries
When:   New notification arrives
Then:   Oldest entry is evicted
        New event_id is added
        Cache size remains 1000
```

### TEST-NOTIF-STUDENT-006 — Badge Sync on Open

```
Given:  Badge shows count = 5
When:   App opens to foreground
Then:   GET /user/notifications is called
        Badge updates to match server unread_count
```

### TEST-NOTIF-STUDENT-007 — Deep Link to Attendance Detail

```
Given:  Notification with data.session_id = "sess_123"
When:   User taps notification
Then:   App navigates to AttendanceDetailScreen("sess_123")
        No intermediate screen
```

### TEST-NOTIF-STUDENT-008 — Deep Link Without session_id

```
Given:  Notification with data = {} (no session_id)
When:   User taps notification
Then:   App navigates to AttendanceListScreen (default)
```

### TEST-NOTIF-STUDENT-009 — Pending Audit Progression

```
Given:  Student scanned offline → status = pending_audit
When:   Notification received
Then:   Title = "Attendance Under Review"
        Body includes "awaiting verification"
        Icon = ⏳ clock
```

```
Later, when audit passes:
Then:   New notification received
        Title = "Attendance Marked"
        Icon = ✅ checkmark
```

```
Later, when audit fails:
Then:   New notification received
        Title = "Attendance Not Recorded"
        Icon = ❌
```

### TEST-NOTIF-STUDENT-010 — Rejected Notification

```
Given:  Scan rejected (outside geofence)
When:   Notification received
Then:   Title = "Attendance Not Recorded"
        Body includes rejection reason
        Icon = ❌
```

### TEST-NOTIF-STUDENT-011 — Inbox Pagination

```
Given:  50+ inbox items
When:   User scrolls to bottom
Then:   Next page loads automatically
        No duplicate items across pages
```

---

## Faculty Team

### TEST-NOTIF-FACULTY-001 — Session Started

```
Given:  Faculty is connected via WebSocket
When:   SmartBoard activates session
Then:   Faculty receives session_started notification
        Deep link targets Live Monitor Screen
        data.session_id is present
```

### TEST-NOTIF-FACULTY-002 — Session Closed

```
Given:  Session is active
When:   SmartBoard disconnects OR faculty ends session
Then:   Faculty receives session_closed notification
        data.present_count + data.absent_count = data.expected_count
        Deep link targets Attendance Summary Screen
```

### TEST-NOTIF-FACULTY-003 — Session Notification Lost (App Killed)

```
Given:  App was killed during session
When:   Faculty reopens app
Then:   WebSocket reconnects
        Inbox sync retrieves missed session notifications
        No duplicate notifications
```

---

## SmartBoard Team

### TEST-BOARD-P1-001 — Emergency Takeover

```
Given:  Board showing attendance screen
When:   P1 emergency notification arrives
Then:   Full-screen emergency overlay displayed immediately
        All scan functionality blocked
        Alarm sound plays
```

### TEST-BOARD-P1-002 — Emergency Acknowledge

```
Given:  Emergency overlay displayed
When:   Faculty taps "Acknowledge"
Then:   PATCH /user/notifications/{id}/acknowledge is called
        Overlay dismissed
        Previous screen restored
        Emergency remains in notification tray (resolved state)
```

### TEST-BOARD-P1-003 — Multiple Emergencies

```
Given:  Emergency 1 active (Fire - Block A)
When:   Emergency 2 arrives (Lockdown - Block C)
Then:   Active count shows "2"
        Swipeable between emergencies
        Acknowledging E1 does NOT dismiss E2
        Both must be acknowledged independently
```

### TEST-BOARD-P1-004 — Reboot During Emergency

```
Given:  Fire alert active on board
When:   Board reboots
Then:   On boot: local storage checked for notification:p1:active
        Emergency overlay displayed within 5 seconds
        WebSocket reconnects
        Server confirms emergency still active (or clears if resolved)
```

### TEST-BOARD-P1-005 — Emergency Cleared Server-Side

```
Given:  Board displaying emergency overlay
When:   Server marks emergency as ARHIVED
Then:   On next heartbeat or notification, board receives update
        Board clears emergency overlay
        Returns to normal attendance screen
```

### TEST-BOARD-P1-006 — P2 Does Not Block

```
Given:  Board showing attendance screen
When:   P2 notification arrives
Then:   Non-blocking card displayed at top
        Attendance scanning is NOT interrupted
        Card auto-dismisses after 10s
```

### TEST-BOARD-P1-007 — P3 Silent

```
Given:  Board showing attendance screen
When:   P3 notification arrives
Then:   No visual change
        Notification logged in tray (indicator dot)
```

---

## Server Team

### TEST-NOTIF-SERVER-001 — Attendance Marked Notification

```
Given:  Student scan succeeds (status = "present")
When:   fire_attendance_notification completes
Then:   StoredNotification exists for user
        WS event dispatched to user:{student_id}
        Redis key attendance_notif:{student}:{session}:present set with 24h TTL
```

### TEST-NOTIF-SERVER-002 — Idempotency Prevents Duplicate

```
Given:  Redis key attendance_notif:{student}:{session}:present exists
When:   fire_attendance_notification called again with same params
Then:   No StoredNotification created
        No WS dispatched
        Function returns early
```

### TEST-NOTIF-SERVER-003 — Fan-Out All Channels

```
Given:  P1 broadcast notification created
When:   Admin triggers dispatch
Then:   Audience snapshot created
        StoredNotification for each user created
        WS dispatched to all users
        FCM sent to all users with active tokens
        Status transitions DISPATCHING → ACTIVE
```

### TEST-NOTIF-SERVER-004 — Illegal State Transition

```
Given:  Notification status = ARCHIVED
When:   Admin attempts to set status = ACTIVE
Then:   Server returns 422 with error_code = ILLEGAL_TRANSITION_ARCHIVED
        Status unchanged
```

### TEST-NOTIF-SERVER-005 — Rate Limit

```
Given:  Admin sent 10 notifications in 60 seconds
When:   Admin attempts 11th notification
Then:   Server returns 429 with Retry-After header
```

### TEST-NOTIF-SERVER-006 — Device Token Registration

```
Given:  User has active token "T1" for platform "android"
When:   User registers new token "T2" for platform "android"
Then:   Token "T1" is deactivated (active = false)
        Token "T2" is active
```

### TEST-NOTIF-SERVER-007 — Invalid FCM Token Deactivation

```
Given:  Device token "T_bad" exists and active = true
When:   FCM send returns UnregisteredError for "T_bad"
Then:   Token "T_bad" is deactivated (active = false)
        Future FCM sends exclude "T_bad"
```

### TEST-NOTIF-SERVER-008 — Tenant Isolation

```
Given:  Institution A has notification N_A
When:   Admin from Institution B calls GET /notifications/N_A
Then:   Server returns 404 (notification not visible across tenants)
```

### TEST-NOTIF-SERVER-009 — Scheduled Notification

```
Given:  Notification created with scheduled_at = future
When:   System scheduler runs
Then:   Status transitions SCHEDULED → DISPATCHING at scheduled time
        Fan-out proceeds normally
```

### TEST-NOTIF-SERVER-010 — Audience Hash Integrity

```
Given:  Notification with audience of 100 users
When:   Fan-out completes
Then:   notification_audience.snapshot_hash matches SHA256 of sorted user IDs
        notification_audience.total_count = 100
```

### TEST-NOTIF-SERVER-011 — Asynchronous Delivery

```
Given:  Scan request received
When:   scan_result processed
Then:   Response returned to client immediately
        Notification fires as asyncio.create_task (non-blocking)
        Scan response time does NOT include notification latency
```

### TEST-NOTIF-SERVER-012 — Notification Metrics Incremented

```
Given:  P1 broadcast fanned out to 10 users
When:   All 10 users read the notification
Then:   notification_metrics.read_count = 10
        GET /notifications/{id}/metrics returns correct counts
```

### TEST-NOTIF-SERVER-013 — Empty Audience

```
Given:  Notification with target_spec resolving to 0 users
When:   Fan-out runs
Then:   audience_count = 0
        Status transitions to ACTIVE (no users to dispatch to)
        No StoredNotifications created
        No WS/FCM sent
```

### TEST-NOTIF-SERVER-014 — PG Write Failure During Attendance Notification

```
Given:  PostgreSQL is unavailable
When:   fire_attendance_notification runs
Then:   Exception caught and logged
        Attendance scan result unaffected (response already returned)
        No notification sent
        No retry
```
