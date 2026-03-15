# IntelliAttend Session Lifecycle & State Management

This document defines how IntelliAttend handles the transition of a class from a scheduled slot to a live attendance session and finally to a historical record.

## 🔄 1. The 4 States of a Class

Every class defined in the `timetable_slots` collection moves through these logical states based on **Time** and **Faculty Action**.

| State | Condition | UI Visualization |
| :--- | :--- | :--- |
| **UPCOMING** | Time is before Slot Start. No session created. | Grey / Outline Card |
| **STARTABLE** | Within 10 mins of Slot Start. Faculty can start. | Pulsing Blue Card |
| **LIVE** | Faculty clicked "Start". Session status is `active`. | Green / Glowing Card |
| **COMPLETED** | Faculty clicked "End" OR Time > Slot End + 15m. | Solid White / Checkmark |
| **MISSED** | Time > Slot End and no session was ever started. | Red / Dimmed Card |

---

## 🛠️ 2. Database Relation: The "Bridge"

To connect the Dots between a "Schedule" and a "Real Event", we use the `slot_id`.

### **Collection: `timetable_slots` (The Plan)**
- `slot_id`: Unique ID (e.g., `ci_a_mon_10am`)
- `start_time`: `10:00`
- `end_time`: `11:00`
- `subject_id`: `ML_101`

### **Collection: `sessions` (The Reality)**
- `session_id`: Unique Event ID
- `slot_id`: `ci_a_mon_10am` (Pointers back to the Plan)
- `status`: `active` \| `completed`
- `actual_start`: Timestamp
- `actual_end`: Timestamp

---

## 📡 3. The Lifecycle Flow

### **Phase A: Discovery (Mobile Launch)**
When the student app opens, it calls the `GET /api/v1/student/sync` endpoint.
1.  The server fetches **all slots** for that student's section for today.
2.  The server fetches **all sessions** created for those slots today.
3.  **The Logic:**
    - If `slot` has no `session` -> Category: **Upcoming**.
    - If `slot` has `session` with status `active` -> Category: **LIVE**.
    - If `slot` has `session` with status `completed` -> Category: **History**.

### **Phase B: Activation (Faculty Action)**
1.  Faculty sees a **Startable** slot on their dashboard.
2.  Faculty taps "Start Session".
3.  **Backend Action:**
    - Create a document in `sessions` with `status: active`.
    - Create a **Live Sync Document** in `ActiveSessions` (ephemeral).
    - Session is now **LIVE** for all students in that section.

### **Phase C: Finalization (Automatic or Manual)**
1.  Faculty taps "End Session" OR the `SessionJanitor` (background task) detects the time is 11:15 AM (Slot ended at 11:00).
2.  **Backend Action:**
    - Move `sessions.status` to `completed`.
    - **DELETE** the `ActiveSessions` document (Stop QR rotation).
    - Trigger `WarehouseService` to calculate final attendance % for that class.

---

## 📱 4. Mobile Team: Implementation Guidelines

### **State-Based UI**
Do not hard-code "Active" or "Inactive". Use the `state` field returned by the server:
- `UPCOMING`: Show "Starts at HH:MM".
- `LIVE`: Show "Join Now" button + QR Scanner.
- `COMPLETED`: Show "Attendance Marked" or "Absent".

### **The "Janitor" Logic**
If a student is on the "Scanning" screen and the server ends the session (State change to `COMPLETED`), the WebSocket will send a `SESSION_CLOSED` event. The app **must** immediately close the scanner and return to the dashboard to prevent crashes.

---

## 🔒 5. Zero-Trust Verification
A session is only valid if:
1.  The `actual_start` is within a reasonable window of the `scheduled_start`.
2.  The `classroom_id` in the session matches the `classroom_id` in the slot.
3.  The faculty member starting the session is the one assigned to that subject.
