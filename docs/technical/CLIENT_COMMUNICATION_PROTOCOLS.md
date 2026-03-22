# 📡 Client-Server Communication Protocols

This document defines the independent operating protocols for the three primary clients in the IntelliAttend ecosystem: the **Student Mobile App**, the **Faculty Mobile App**, and the **SmartBoard Portal**.

---

## 📱 1. Student Mobile App Protocol
**Role**: Identity-bound attendance submission and out-pass management.

### A. Identity & Security (The Anchor)
*   **Authentication**: JWT (JSON Web Token) obtained via `POST /api/v1/auth/login`.
*   **Hardware Binding**: Must send a SHA-256 fingerprint (`device_fingerprint_hash`) with every sensitive request.
*   **Integrity**: Must provide a `Google Play Integrity` token for high-trust sessions.

### B. Core Workflow: Attendance Submission (Version 1)
1.  **Action**: Student scans the rotating QR code on the SmartBoard.
2.  **Request**: `POST /api/v1/attendance/submit`
3.  **Payload (The V1 Trust Packet)**:
    ```json
    {
      "student_id": "23N31A66XX",
      "session_id": "sess_9921",
      "qr_token": "IATT::base64_payload::signature",
      "gps_coords": { "lat": 17.1234, "lng": 78.5678, "acc": 12.5 },
      "timestamp": 1711014480000,
      "device_fingerprint_hash": "sha256_hash_here"
    }
    ```
4.  **Note**: In **Version 1**, Wi-Fi BSSIDs and BLE beacons are **not required** for validation. The server calculates trust based 100% on QR validity and GPS Geofencing.

---

## 🧑‍🏫 2. Faculty Mobile App Protocol
**Role**: Session orchestration and real-time attendance oversight.

### A. Core Workflow: Starting a Session
1.  **Action**: Faculty selects a subject from their schedule.
2.  **Request**: `POST /api/v1/session/create`
3.  **Payload**:
    ```json
    {
      "faculty_id": "fac_anusha_t",
      "course_id": "R22A6604",
      "slot_id": "slot_ci_2025_a_sat_1",
      "biometric_verified": true
    }
    ```
4.  **Response**: Receives a **6-digit OTP** (e.g., `582910`) and a `session_id`.

### B. Monitoring (Live Sync)
*   **Method**: The app listens to a specific Firestore document: `sessions/{session_id}`.
*   **UI Update**: As students check in, the `total_students_present` field in Firestore increments, and the Faculty App UI updates the counter instantly without polling.

---

## 🖥️ 3. SmartBoard Portal Protocol
**Role**: Visual attendance manifest and secure QR generation.

### A. Core Workflow: Linking the Room
1.  **Action**: Teacher enters the 6-digit OTP on the SmartBoard UI.
2.  **Request**: `POST /api/v1/session/verify-otp`
3.  **Payload**:
    ```json
    {
      "otp": "582910",
      "board_mac": "00:AA:BB:CC:DD:EE"
    }
    ```
4.  **Response**: Receives a `session_secret` (for QR generation) and an `access_token` for WebSockets.

### B. QR Generation (The Heartbeat)
*   **Logic**: Every 5 seconds, the SmartBoard runs a local HMAC-SHA256 algorithm:
    *   `token = HMAC_SHA256(session_secret, current_3.5s_epoch)`
*   **Independence**: The SmartBoard **does not** call the server to get new QR codes; it calculates them locally to ensure 0ms latency in the classroom.

### C. Live Roster (WebSocket)
*   **Action**: Connects to `ws://api.intelliattend.app/ws/board/{session_id}`.
*   **Event**: Receives `{ "event": "student_present", "name": "Alice" }` when a student is verified.
*   **Result**: The corresponding seat/name on the 5x10 grid turns **Green**.

---

## 🛠️ 4. Protocol Verification Matrix (V1 Focus)
| Feature | Student | Faculty | SmartBoard |
| :--- | :---: | :---: | :---: |
| **Needs GPS?** | ✅ Yes (V1) | ❌ No | ❌ No |
| **Needs QR?** | ✅ Yes (V1) | ❌ No | ✅ Yes |
| **Needs BLE/Wi-Fi?** | ❌ No (V1) | ❌ No | ❌ No |
| **Needs OTP?** | ❌ No | ✅ Sees it | ✅ Inputs it |
| **Sync Method** | REST | Firestore | WebSocket |

---

**Last Updated**: March 2026  
**Status**: Finalized Communication Standard
