# Faculty Mobile — Manual Attendance Marking Feature

**Audience**: Faculty Mobile App Team (Flutter)  
**Author**: Server Team  
**Date**: 2026-06-11  
**Status**: Ready for implementation

---

## What is this feature?

The faculty can tap a student's name on their phone to manually mark them as present. This is for cases where the student's QR scan failed, their phone battery died, or they were physically present but couldn't scan.

When the faculty taps **Mark**, the server broadcasts the same `ATTENDANCE_MARKED` event that a QR scan would — so the **SmartBoard seat turns green** automatically. The board doesn't know (or care) whether it was QR or manual.

---

## The Complete Flow

```
Faculty App                            Server                           SmartBoard
    │                                    │                                │
    │  1. Faculty taps student icon      │                                │
    │  2. Taps "Mark Present"            │                                │
    │──────────────────────────────────► │                                │
    │   POST /api/v1/faculty/attendance/manual                            │
    │   { session_id, student_id, notes? }                                │
    │                                    │                                │
    │                                    │  3. Verify session ownership   │
    │                                    │  4. Check for duplicates       │
    │                                    │  5. Write to PostgreSQL:        │
    │                                    │     student_attendance/        │
    │                                    │     manual_faculty_audit/      │
    │                                    │                                │
    │◄────────────────────────────────── │                                │
    │   { success: true, attendance_id } │                                │
    │                                    │                                │
    │                                    │  6. WebSocket broadcast        │
    │                                    │     ATTENDANCE_MARKED          │
    │                                    │     to room "session_{sid}"    │
    │                                    │───────────────┬────────────────│
    │◄───────────────────────────────────│               │                │
    │   (Faculty app also receives       │               │                │
    │    the WS event via its session     │               │                │
    │    WebSocket connection)            │               │                │
    │                                                 │                  │
    │                                                 │  7. Board finds   │
    │                                                 │     student_email │
    │                                                 │     in seat map   │
    │                                                 │  8. Turns seat    │
    │                                                 │     GREY → GREEN  │
```

---

## API Endpoint

### POST /api/v1/faculty/attendance/manual

**Headers:**

| Header | Value | Required |
|---|---|---|
| `Authorization` | `Bearer <faculty_jwt>` | Yes |
| `Content-Type` | `application/json` | Yes |
| `X-Device-ID` | Faculty's registered device ID | Optional (for audit) |

**Request Body:**

```json
{
  "session_id": "abc123-def456",
  "student_id": "john.doe@university.edu",
  "notes": "Phone battery died, student was present in class"
}
```

| Field | Type | Required | Description |
|---|---|---|---|
| `session_id` | string | Yes | The active session ID (visible on the faculty live status screen) |
| `student_id` | string | Yes | **Must be the student's email address** (lowercase, trimmed). This is critical — the SmartBoard seat map is keyed by email. |
| `notes` | string | No | Optional remark that gets stored in the audit trail |

**Response (200 OK):**

```json
{
  "success": true,
  "message": "Student john.doe@university.edu marked as present (manual faculty)",
  "attendance_id": "john.doe@university.edu_abc123-def456",
  "status": "present"
}
```

**Error Responses:**

| Status | Scenario | Body |
|---|---|---|
| 409 | Student already marked | `{ "error_code": "DUPLICATE_ATTENDANCE", "message": "Attendance already marked for this student in this session", "existing_marked_by": "qr_scan" }` |
| 403 | Not faculty's session | `{ "error_code": "FORBIDDEN", "message": "You do not own this session." }` |
| 404 | Session not found | `{ "error_code": "SESSION_NOT_FOUND", "message": "Session not found" }` |

---

## What the Faculty Sees (UI Flow)

### Step 1: Live Monitoring Screen

The faculty already has a **Live Monitoring** screen showing the session status. This screen should show:

```
┌──────────────────────────────────────┐
│  📊 Live Attendance - CS301         │
│  Session: abc123-def456             │
│  Present: 45 / 60                   │
│                                      │
│  ┌─────┬─────┬─────┬─────┬─────┐   │
│  │ Stu1│ Stu2│ Stu3│ Stu4│ Stu5│   │
│  │  🟢  │  ⬜  │  🟢  │  ⬜  │  🟢  │   │
│  ├─────┼─────┼─────┼─────┼─────┤   │
│  │ Stu6│ Stu7│ Stu8│ ... │     │   │
│  │  ⬜  │  🟢  │  ⬜  │     │     │   │
│  └─────┴─────┴─────┴─────┴─────┘   │
│                                      │
│  🟢 = Present   ⬜ = Absent          │
│                                      │
│  [End Session]                       │
└──────────────────────────────────────┘
```

### Step 2: Tap on an Absent Student

When the faculty taps a **grey (absent)** student, show a bottom sheet or dialog:

```
┌──────────────────────────────────────┐
│  📋 John Doe                         │
│  2021CSB1101                         │
│  Seat: 07                            │
│                                      │
│  Status: Absent                      │
│                                      │
│  ┌──────────────────────────────┐   │
│  │  Notes (optional):            │   │
│  │  [Phone battery died]         │   │
│  └──────────────────────────────┘   │
│                                      │
│  ┌──────────────────────────────┐   │
│  │     ✅ MARK PRESENT           │   │
│  └──────────────────────────────┘   │
│                                      │
│  ┌──────────────────────────────┐   │
│  │         Cancel               │   │
│  └──────────────────────────────┘   │
└──────────────────────────────────────┘
```

### Step 3: Success Feedback

After tapping "Mark Present", the API is called. On success:

- Show a brief toast/snackbar: **"John Doe marked as present"**
- The student's dot on the grid immediately turns **green**
- The "Present" count increments
- The SmartBoard seat also turns **green** (via WebSocket — no extra work needed)

### What NOT to show

- Do NOT show a "manual" vs "QR" distinction on the UI. The student is just "present" — the method is irrelevant to the faculty.
- Do NOT differentiate present students by source. A green dot is a green dot.

---

## WebSocket Events (Faculty App Listens)

The faculty app is already connected to the session WebSocket at:

```
ws://<host>/api/v1/ws/session/{session_id}?token=<jwt>
```

### Event: `full_state_sync` (on connect)

Sent when the faculty app connects or reconnects:

```json
{
  "type": "full_state_sync",
  "session_id": "abc123-def456",
  "total_present": 12,
  "total_students": 60,
  "present_students": [
    {
      "student_id": "john.doe@university.edu",
      "student_email": "john.doe@university.edu",
      "student_name": "John Doe",
      "status": "PRESENT",
      "recorded_at": "2026-06-11T10:30:00Z"
    }
  ]
}
```

**What to do**: Rebuild your full grid state. Every student in `present_students` should show as green.

### Event: `ATTENDANCE_MARKED` (real-time)

Sent every time a student is marked present (QR OR manual OR board RFID):

```json
{
  "type": "ATTENDANCE_MARKED",
  "student_id": "john.doe@university.edu",
  "student_email": "john.doe@university.edu",
  "student_name": "John Doe",
  "status": "PRESENT",
  "trust_score": 100,
  "marked_by": "manual_faculty",
  "recorded_at": "2026-06-11T10:30:00Z"
}
```

| Field | What it means for the faculty app |
|---|---|
| `student_id` | The student identifier — use for matching |
| `student_email` | **Canonical seat-map key**. Always prefer this. |
| `student_name` | Display name |
| `status` | `PRESENT` — turn the student's dot green |
| `marked_by` | Informational only: `"qr_scan"`, `"manual_faculty"`, or `"smartboard_rfid"` |
| `trust_score` | 0–100. For manual marks this is always 100. |

**What to do**: Find the student in your grid by matching `student_email` and turn their indicator green. Increment your present counter.

---

## Listing Students for a Session

To show the student roster with their current status, use the **sync** endpoint:

### GET /api/v1/faculty/sync

Returns the faculty's schedule + student rosters. The faculty app already calls this.

In the response, each session's section has a `students` array:

```json
{
  "sessions": [
    {
      "session_id": "abc123-def456",
      "section_id": "CS-A-2021",
      "subject_name": "Data Structures",
      "students": [
        {
          "roll_number": "2021CSB1101",
          "name": "John Doe",
          "email": "john.doe@university.edu",
          "status": "present"
        },
        {
          "roll_number": "2021CSB1102",
          "name": "Jane Smith",
          "email": "jane.smith@university.edu",
          "status": "absent"
        }
      ]
    }
  ]
}
```

The `status` field tells you the current attendance state for each student. Use `email` as the stable identifier because that's what the WebSocket events use.

---

## Audit Trail

Faculty can view the manual-marking audit log:

### GET /api/v1/faculty/attendance/manual/{session_id}/log

```json
{
  "session_id": "abc123-def456",
  "entries": [
    {
      "audit_id": "manual_john.doe@university.edu_abc123-def456",
      "session_id": "abc123-def456",
      "student_id": "john.doe@university.edu",
      "faculty_id": "faculty@university.edu",
      "marked_at": "2026-06-11T10:30:00Z",
      "notes": "Phone battery died",
      "ip_address": "192.168.1.100",
      "device_info": "iPhone15,3"
    }
  ],
  "total": 1
}
```

This is for an **Admin / Faculty Settings** screen, not the main live view. You can add a small "View Manual Marks" button on the session summary screen if desired.

---

## What the SmartBoard does (for your understanding)

The board:
1. Connects to its own WebSocket at `/api/v1/ws/board?session_id=X&token=Y`
2. Listens for the same `ATTENDANCE_MARKED` events
3. Has a seat map keyed by `student_email`
4. On receiving any `ATTENDANCE_MARKED`, it finds the seat by email and paints it green

**You do NOT need to tell the SmartBoard anything.** Your manual mark triggers the same event. The board handles it automatically.

---

## Implementation Checklist for Faculty Mobile

### Must Do

- [ ] Add **Mark Present** action when tapping an absent student in the live grid
- [ ] Send `POST /api/v1/faculty/attendance/manual` with `session_id`, `student_id` (email), optional `notes`
- [ ] Handle 409 (duplicate) gracefully — show "Already marked" toast
- [ ] On success — show green indicator immediately + increment counter
- [ ] Listen for `ATTENDANCE_MARKED` on WebSocket and update grid in real time
- [ ] Listen for `full_state_sync` on WebSocket connect and rebuild grid
- [ ] Use `student_email` from WebSocket events to match students in the grid

### Should Do

- [ ] Add optional notes text field in the "Mark Present" dialog
- [ ] Show "View Manual Marks" entry point for the audit log
- [ ] Log seat-map misses (when a WS event has an email not in the roster) for debugging

### Don't Do

- [ ] Don't show separate "Manual" vs "QR" badges on student indicators
- [ ] Don't add a separate "Mark Present" button for already-green students
- [ ] Don't try to notify the SmartBoard directly — the server handles that

---

## Testing Checklist

1. **Start a session** from the faculty app
2. **Open the live monitoring screen** — all students show grey
3. **Tap a grey student** → bottom sheet appears with their name, roll number, seat
4. **Tap "Mark Present"** → API returns 200 → student turns green → present count increments
5. **Check the SmartBoard** — that student's seat also turns green
6. **Tap "Mark Present" again** on the same student → API returns 409 → toast "Already marked"
7. **Connect another faculty device** to the same session → it receives `full_state_sync` with the correct present count
8. **Ask a student to QR scan** → faculty app receives `ATTENDANCE_MARKED` with `marked_by: "qr_scan"` → seat turns green (same as manual)
