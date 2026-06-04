# IntelliAttend Faculty Workflow: Dynamic Subject Mapping

This document provides the technical and conceptual blueprint for how Faculty (Professors) interact with the IntelliAttend system, specifically focusing on the multi-class/multi-year architecture.

## 🌟 1. The Core Concept
A single faculty member is rarely assigned to one class. Our architecture follows a **Relational Cohort Mapping** model:
`Faculty Member -> Assigned Slots -> (Subject + Section + Year + Room)`.

This ensures that the app is dynamic, scalable, and personalized to the professor's daily schedule.

---

## 📱 2. The Mobile "Walk-In" Experience

### **State 1: Schedule Discovery**
When the professor opens the app, the dashboard performs a **Smart Look-ahead**.
*   **API:** `GET /api/v1/faculty/schedule`
*   **Logic:** The server identifies the current day and time.
*   **UI Result:**
    *   **Priority 1 (Current Class):** If a class is scheduled *now* (or within 15 mins), it pulses at the top with a "Start Session" button.
    *   **Priority 2 (Upcoming):** Other classes for the day are listed chronologically.
    *   **Priority 3 (Completed):** Classes already taught are greyed out.

### **State 2: Manual Selection (The Cohort View)**
If a professor is teaching an "Extra Class" or covering for a colleague:
*   **API:** `GET /api/v1/faculty/cohorts`
*   **UI Result:** A clean list of all unique Subject/Section groups the professor is authorized to teach.
*   **Selection:** Professor taps a cohort -> App finds the most appropriate Room -> Redirects to "Start Session".

### **State 3: Session Initiation (Instant Activation)**
Once a class is selected:
*   **API:** `POST /api/v1/faculty/start_session`
*   **Action:** Server immediately creates an **`ACTIVE`** session.
*   **Result:** A 6-digit OTP appears on the mobile app. 
*   **Student Impact:** Students see the "Swipe to Scan" slider **instantly**.
*   **Finalization:** The professor enters the PIN on the **SmartBoard** to finalize the audit trail and enable QR display.

---

## 🛠️ 3. Database Relations (Connecting the Dots)

To make this infinitely scalable, we use three primary collections:

### **A. `timetable_slots` (The Plan)**
This collection connects the Professor to the Time.
```json
{
  "slot_id": "mon_10am_aiml_a",
  "faculty_id": "faculty_kannaiah",
  "subject_id": "R22A6602",
  "section_id": "ci_2025_a",
  "day": "Monday",
  "start_time": "10:00",
  "end_time": "11:00"
}
```

### **B. `sections` (The Cohort)**
This defines who the students are.
```json
{
  "section_id": "ci_2025_a",
  "section_name": "CSE_AIML_A",
  "year": 3,
  "semester": "II-Sem"
}
```

### **C. `sessions` (The Live Event)**
When a faculty taps "Start", a session is born.
```json
{
  "session_id": "live_998877",
  "slot_id": "mon_10am_aiml_a",
  "status": "active",
  "subject_code": "ML101",
  "expected_count": 66
}
```

---

## 📊 4. Admin Dashboard Analytics (The "Filter" View)

Admin developers must implement a **Subject-Centric Filter**.
1.  **Global View:** Total attendance across all departments.
2.  **Faculty Filter:** Select "Dr. Kannaiah".
3.  **Subject Filter:** The dashboard then asks: *"Which of Dr. Kannaiah's classes do you want to see?"*
    *   Dropdown: [Machine Learning - 3rd Year A] | [Data Structures - 2nd Year B]
4.  **Instant Transformation:** Upon selection, all metrics (defaulter list, attendance graphs, punctuality) refresh to show data **only** for that specific cohort.

---

## 🔒 5. Zero-Trust Verification Logic
The system enforces security at the point of scan:
1.  **Student Scans QR:** Request includes `session_id`.
2.  **Server Check:**
    *   Is the student in the same `section_id` as the session?
    *   Is the `faculty_id` authorized for this `subject_id`?
3.  **Rejection:** If a student from 4th Year tries to scan a 2nd Year class, the system rejects it immediately with `error_code: COHORT_MISMATCH`.

---

## 🚀 6. Next Implementation Steps for Developers
1.  **Faculty Mobile:** Use `SlotDetail` schema to build the pulsing "Start Class" card.
2.  **Admin Portal:** Build the "Assigned Cohorts" table in the Faculty Profile management view.
3.  **WebSocket:** Ensure the SmartBoard listens for the `SESSION_STARTED` event triggered by the faculty mobile app.
