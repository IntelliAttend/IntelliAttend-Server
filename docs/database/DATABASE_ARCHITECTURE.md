# IntelliAttend Database Architecture (Firestore)

This document provides a comprehensive technical reference for the IntelliAttend Firestore database schema, security implementation, and relational mapping.

## 🏗️ 1. The Spatial Authentication Philosophy

IntelliAttend is not just a database; it is a **Spatial Authentication System**. Because we are dealing with real-time geolocation, hardware MAC addresses, and cryptographic attendance handshakes, the architecture must strictly follow these engineering principles:

*   **No Data Duplication:** We separate entities into distinct collections (Tables) and connect them using unique IDs (`subject_id`, `faculty_id`).
*   **Time is Absolute:** We never use "AM/PM" or loose periods. Every time value is stored in a strict 24-hour format (e.g., `14:50`) enabling instant server-side mathematical comparisons (`if current_time >= start_time`).
*   **Flat over Nested:** The weekly timetable grid is completely flattened into individual "Slot" documents within the `timetable_slots` collection to enable sub-millisecond querying.

### **The Real-Time Validation Loop**
Because of the flat schema, backend validation is lightweight. When a faculty member generates a QR code, the server performs a fast spatial and temporal lookup:
`SELECT * FROM timetable_slots WHERE classroom_id == "room_4210" AND day_of_week == "Tuesday" AND start_time <= "11:25" AND end_time >= "11:25"`
The system verifies the matching document, validates the faculty's authorization, checks the hardware identity, and generates a cryptographic, time-rotating QR code.

---

## 🛡️ 2. Security-First Design Principles
IntelliAttend follows a **"Zero-Knowledge"** pattern for sensitive identifiers. We never store plain-text hardware IDs, passwords, or infrastructure secrets.

### **Salting & Hashing Protocol**
*   **Mechanism:** SHA-256 with a unique system salt (`DEVICE_FINGERPRINT_SALT`).
*   **Protected Fields:** `device_id`, `BSSID` (WiFi MAC), `BLE UUID`.
*   **Passwords:** PBKDF2-SHA256 (via `passlib`).

---

## 📂 3. Core Collections (The Foundation & Entities)

### **`classrooms` (The "Where" - Infrastructure Anchors)**
Physical room data and trust anchors.
*   **Doc ID:** Room ID (e.g., `room_4114`)
*   **Fields:**
    *   `room_number`: string
    *   `building`: string
    *   `capacity`: int
    *   `smartboard_id`: string (Used to block proxy QR codes)
    *   `coordinates`: `{ latitude: float, longitude: float }`
    *   `trusted_wifi_aps`: array of `{ bssid_hash: string, ssid: string }`

### **`faculty` (The "Who" - Authority)**
The professors authorized to unlock rooms.
*   **Doc ID:** Faculty ID (e.g., `faculty_dr_m_gayatri`)
*   **Fields:**
    *   `name`: string
    *   `department_id`: string
    *   `biometric_hash`: string (Future-proofing for secure login)

### **`subjects` (The "What")**
The course definitions.
*   **Doc ID:** Subject Code (e.g., `R22A0517`)
*   **Fields:**
    *   `subject_name`: string
    *   `type`: string (`Theory` | `Laboratory`)

### **`students` (The "Who" - Users)**
Detailed student information representing the user base.
*   **Doc ID:** Roll Number (e.g., `23N31A6645` - Ultimate Primary Key)
*   **Fields:**
    *   `name`: string
    *   `section_id`: string -> **Links to `sections`**
    *   `device_fingerprint`: string (Logs phone UUID to prevent login sharing)

### **`users` (Identity & Auth)**
*   **Doc ID:** User ID (e.g., `23N31A6645_user`)
*   **Fields:**
    *   `email`: string (Unique)
    *   `role`: string (`student` | `faculty` | `admin`)
    *   `password_hash`: string (Hashed)

---

## 📅 4. The Junction Engine (Timetable Slots)

### **`timetable_slots`**
The flattened representation of the physical schedule. One document = one grid cell.
*   **Doc ID:** `slot_{section_id}_{day}_{slot_number}` (e.g., `slot_ci_2025_b_tue_3`)
*   **Fields:**
    *   `day_of_week`: string (`Tuesday`)
    *   `start_time`: string (`11:20` - Absolute 24hr)
    *   `end_time`: string (`12:10` - Absolute 24hr)
    *   `section_id`: string (`ci_2025_b`)
    *   `classroom_id`: string (`room_4210`)
    *   `subject_id`: string (`R22A0513`)
    *   `faculty_ids`: array of strings (e.g., `["faculty_ms_p_swapna"]` - supports multiple for labs)
    *   `is_lab`: boolean (Flags multi-slot or multi-faculty sessions)

---

## ⚡ 5. Real-Time Collections

### **`ActiveSessions`**
Used for real-time WebSocket distribution of rolling QR codes.
*   **Updated every 5 seconds** by the `TokenRotationScheduler`.
*   **SmartBoards** listen to this collection to update their displayed QR.

### **`student_attendance`**
The live stream of incoming attendance submissions.
*   **Fields:** `status` (present/suspicious), `trust_score`, `trust_flags`, `location_metadata`.

---

## 🛠️ 6. Maintenance & Migrations
*   **Salt Updates:** If the `DEVICE_FINGERPRINT_SALT` is changed, all `device_registry` and `classrooms` trust anchors must be re-calculated.
*   **Archiving:** Attendance records are archived to BigQuery after each semester to keep Firestore fast.
