# Faculty Client Specification

## 1. Responsibilities

The faculty application MUST:

- Register FCM token on login and on `onTokenRefresh`
- Maintain WebSocket connection to server
- Subscribe to `faculty:{faculty_id}` room
- Process incoming session notification events
- Handle deep linking to live monitor screen
- Maintain notification inbox

## 2. Session Notifications

### Session Started

Triggered when:

- SmartBoard activates session (status → ACTIVE)
- OR faculty manually starts session from mobile

Payload:

```json
{
  "event_id": "uuid",
  "event_type": "notification",
  "version": 1,
  "institution_id": "...",
  "timestamp": "...",
  "payload": {
    "notification_id": "...",
    "priority": "P3",
    "notification_type": "broadcast",
    "title": "Attendance Session Started",
    "body": "Data Structures • Room 4208\nSmartBoard connected",
    "data": {
      "session_id": "sess_abc123",
      "course_name": "Data Structures",
      "room": "4208",
      "faculty_name": "Dr. Smith"
    }
  }
}
```

Guaranteed fields in `data`: `session_id`, `course_name`.

Optional fields: `room`, `faculty_name`, `expected_count`, `section_name`.

### Session Closed

Triggered when:

- SmartBoard disconnects and session ends
- OR faculty manually ends session
- OR session times out (inactivity threshold exceeded)

Payload:

```json
{
  "event_id": "uuid",
  "event_type": "notification",
  "version": 1,
  "institution_id": "...",
  "timestamp": "...",
  "payload": {
    "notification_id": "...",
    "priority": "P3",
    "notification_type": "broadcast",
    "title": "Attendance Session Closed",
    "body": "Data Structures • Room 4208\nPresent: 54  Absent: 6",
    "data": {
      "session_id": "sess_abc123",
      "course_name": "Data Structures",
      "room": "4208",
      "present_count": 54,
      "absent_count": 6,
      "expected_count": 60,
      "attendance_percentage": 90.0
    }
  }
}
```

Guaranteed fields: `session_id`, `course_name`, `present_count`, `absent_count`, `expected_count`.

Optional fields: `room`, `attendance_percentage`.

## 3. Notification Types

| Type | Priority | Delivery | Deep Link |
|---|---|---|---|
| Session Started | P3 | WS only | Live Monitor Screen |
| Session Closed | P3 | WS only | Attendance Summary |
| Low Attendance Warning | P2 | WS + FCM | Attendance Summary |
| Administrative | P1/P2/P3 | WS + FCM (P1/P2) | Notification Detail |
| Emergency | P1 | WS + FCM + SmartBoard | Emergency Screen |

## 4. Offline Behavior

If FCM arrives while app was killed:

1. Create inbox item from FCM data payload
2. Display system notification
3. On tap, navigate to deep link

If WS was disconnected:

1. On reconnect, fetch `GET /api/v1/user/notifications?unread_first=true`
2. Sync any missed notifications

## 5. Inbox Sections

| Section | Filter |
|---|---|
| Sessions | Session started/closed |
| Students | Attendance-related alerts |
| Admin | Broadcasts from admin |
| Emergency | P1 alerts |

## 6. Deep Linking

| Notification Type | Destination |
|---|---|
| Session Started | Live Monitor Screen with session_id |
| Session Closed | Attendance Summary Screen with session_id |
| Low Attendance Warning | Student Attendance Detail |
| Administrative | Notification Detail |
| Emergency | Emergency Screen |

## 7. WebSocket Rooms

- Subscribe to `faculty:{faculty_id}` on connect
- Also subscribe to `attendance:{session_id}` when viewing live monitor (for real-time count updates)

## 8. Post-Restart Recovery

Same as student spec (06_STUDENT_CLIENT_SPEC.md §9):
- Restore dedup cache
- Reconnect WS
- Sync inbox
- Update badge
