# IntelliAttend Database Architecture (Firestore)

This document provides a comprehensive technical reference for the IntelliAttend Firestore database schema, security implementation, and relational mapping.

## 🛡️ 1. Security-First Design Principles
IntelliAttend follows a **"Zero-Knowledge"** pattern for sensitive identifiers. We never store plain-text hardware IDs, passwords, or infrastructure secrets.

### **Salting & Hashing Protocol**
*   **Mechanism:** SHA-256 with a unique system salt (`DEVICE_FINGERPRINT_SALT`).
*   **Protected Fields:** `device_id`, `BSSID` (WiFi MAC), `BLE UUID`.
*   **Passwords:** PBKDF2-SHA256 (via `passlib`).

---

## 📂 2. Core Collections

### **`users` (Identity & Auth)**
The primary collection for authentication and RBAC.
*   **Doc ID:** User ID (e.g., `23N31A6645_user` or `faculty_kannaiah`)
*   **Fields:**
    *   `email`: string (Unique)
    *   `role`: string (`student` | `faculty` | `admin`)
    *   `password_hash`: string (Hashed)
    *   `registered_device_fingerprint`: string (Hash of Device ID) -> **Links to `device_registry`**
    *   `biometrics_enabled`: boolean
    *   `roll_number`: string (For students)

### **`device_registry` (Hardware Binding)**
The master registry of all authorized physical phones.
*   **Doc ID:** `SHA256(device_id + salt)`
*   **Fields:**
    *   `current_owner`: string (Roll Number)
    *   `is_locked`: boolean (Prevents re-binding to other accounts)
    *   `last_seen`: timestamp
    *   `hardware_info_hash`: string (Hashed brand/model/os)

### **`students` (Academic Profiles)**
Detailed student information.
*   **Doc ID:** Roll Number (e.g., `23N31A6645`)
*   **Fields:**
    *   `name`: string
    *   `section_id`: string -> **Links to `sections`**
    *   `branch`: string
    *   `is_registered`: boolean
    *   `attendance_percentage`: float

### **`classrooms` (Infrastructure Anchors)**
Physical room data and trust anchors.
*   **Doc ID:** Room ID (e.g., `room_4114`)
*   **Fields:**
    *   `room_number`: string
    *   `building`: string
    *   `coordinates`: `{ latitude: float, longitude: float }`
    *   `trusted_wifi_aps`: array of `{ bssid_hash: string, ssid: string }`
    *   `trusted_ble_beacons`: array of `{ uuid_hash: string, major: int, minor: int }`

### **`otps` (Security PINs)**
Temporary tokens for verification.
*   **Doc ID:** `{user_id}_{purpose}` (e.g., `23n31a6645_password_reset`)
*   **Fields:**
    *   `otp`: string (6-digit PIN)
    *   `expiry`: timestamp (10-minute TTL)
    *   `used`: boolean
    *   `email`: string

---

## 🔗 3. Key Relationships (ER Diagram Logic)

| Source Collection | Field | Target Collection | Relationship |
| :--- | :--- | :--- | :--- |
| `users` | `registered_device_fingerprint` | `device_registry` | **1:1** (One user, one phone) |
| `users` | `roll_number` | `students` | **1:1** (Auth to Profile) |
| `students` | `section_id` | `sections` | **N:1** (Students in a Class) |
| `timetable_slots` | `classroom_id` | `classrooms` | **N:1** (Slot in a Room) |
| `student_attendance`| `session_id` | `sessions` | **N:1** (Records in a Class) |

---

## ⚡ 4. Real-Time Collections

### **`ActiveSessions`**
Used for real-time WebSocket distribution of rolling QR codes.
*   **Updated every 5 seconds** by the `TokenRotationScheduler`.
*   **SmartBoards** listen to this collection to update their displayed QR.

### **`student_attendance`**
The live stream of incoming attendance submissions.
*   **Fields:** `status` (present/suspicious), `trust_score`, `trust_flags`, `location_metadata`.

---

## 🛠️ 5. Maintenance & Migrations
*   **Salt Updates:** If the `DEVICE_FINGERPRINT_SALT` is changed in `.env`, all `device_registry` and `classrooms` trust anchors must be re-calculated.
*   **Archiving:** Attendance records are archived to BigQuery (simulated via `WarehouseService`) after each semester to keep Firestore fast.
