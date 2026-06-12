# 📡 System Communication & Coordination Flow

This document explains how the different entities in the IntelliAttend ecosystem (Super Admin, College Admin, Faculty, Student, and Server) interact and communicate.

## 🏗️ High-Level Coordination Diagram

```mermaid
sequenceDiagram
    participant SA as Super Admin
    participant CA as College Admin
    participant F as Faculty (Mobile/Web)
    participant BE as Backend (FastAPI + Firestore)
    participant SB as SmartBoard (Classroom)
    participant S as Student (Mobile App)

    Note over SA, BE: 1. Setup Phase (REST)
    SA->>BE: Register College, config rules
    CA->>BE: Configure Depts, Faculty, Students
    CA->>BE: Provision Infrastructure (Wi-Fi, BLE)

    Note over F, BE: 2. Session Initiation (REST + Redis hydration)
    F->>BE: Start Session (POST /api/v1/faculty/start_session)
    BE-->>BE: 1. Generate OTP & session_secret
    BE-->>BE: 2. Set status: ACTIVE in Firestore
    BE-->>BE: 3. Hydrate Redis (session seed, device roster)
    BE-->>F: Return OTP + session_id

    Note over S, BE: 3. Background Ready
    S->>S: Firestore listener catches session ACTIVE
    S->>S: Enable "Swipe to Scan" slider
    
    Note over F, SB: 4. SmartBoard Binding
    F->>SB: Enter OTP on SmartBoard UI
    SB->>BE: POST /api/v1/board/session/initiate
    BE-->>BE: 1. Verify OTP, bind room_hardware_id
    BE-->>SB: Return session_secret + room metadata
    
    Note over SB: 5. QR Generation (local, WebSocket-pushed update every 5s)
    SB->>SB: Generate HMAC-SHA256 TOTP from session_secret
    SB-->>SB: Display rotating QR on projector
    
    Note over S, BE: 6. Scan & Verify (REST)
    S->>SB: Scans QR code
    S->>S: Collect GPS, Wi-Fi BSSID, device fingerprint
    S->>BE: POST /api/v1/student/mark-attendance
    BE->>BE: Run Trust Engine (TOTP valid + GPS proximity + device match)
    BE-->>S: 200 OK / 4xx error

    Note over BE, SB: 7. Real-Time Feedback (Firestore + WebSocket)
    BE->>BE: Update Firestore ActiveSessions/{id}/attendees
    BE-->>SB: WebSocket broadcast: seat turns green
    BE-->>F: Firestore listener: live dashboard counter ticks
```

## 🛠️ Communication Channels & Protocols

### 1. REST API (Stateless Communication)
*   **Used By:** All actors for management tasks.
*   **Protocol:** HTTPS / JSON.
*   **Example:** When a College Admin adds a student, or a Super Admin views platform logs.

### 2. Redis Cache (Low-Latency Data)
*   **Used By:** Backend internally.
*   **Protocol:** Redis protocol over TCP.
*   **Purpose:**
    *   **Session Seeds:** Stored in Redis on session ignition, TTL = session duration.
    *   **Device Rosters:** `devices:{session_id}` hash maps firebase_uid → device_fingerprint.
    *   **TOTP Validation:** QR tokens validated against Redis-stored seed, no Firestore read needed.
    *   **Daily Hydration:** `WarmingService` pre-loads timetable at 8:30 AM IST daily.

### 3. WebSockets (Live QR Push)
*   **Used By:** SmartBoard ↔ Backend.
*   **Protocol:** WSS at `/ws/board/{room_id}`.
*   **Purpose:**
    *   **QR Rotation:** Server pushes a new TOTP token every 5 seconds. SmartBoard renders it as QR.
    *   **Attendance Broadcast:** Server broadcasts seat status updates to SmartBoard via Redis Pub/Sub backplane.
    *   **Low Latency:** Sub-100ms push ensures QR never stays valid past its window.

### 4. Firestore Real-Time Sync (State Distribution)
*   **Used By:** Faculty App, SmartBoard, Student App.
*   **Purpose:**
    *   **Seating Grid:** Backend writes to `ActiveSessions/{id}/attendees`. Faculty app listens via `onSnapshot`.
    *   **Session Status:** Students hear status changes (ACTIVE → ENDED) via Firestore listeners.
    *   **Attendance History:** Appears in student app without manual refresh.

### 5. Push Notifications (FCM)
*   **Used By:** Backend → Student/Faculty App.
*   **Protocol:** Firebase Cloud Messaging.
*   **Purpose:** Alerting students when a class session is about to start or notifying faculty of anomalies.

---

## 🔄 Coordination by Role

### 🛡️ Super Admin (Platform Anchor)
- **Primary Interface:** Web Dashboard.
- **Coordination:** Sets the "Security Policy" (e.g., GPS radius = 200m). All other components obey these globally pushed configs.

### 🏛️ College Admin (Operational Anchor)
- **Primary Interface:** Web Portal.
- **Coordination:** Feeds the "Entity Data" (Who is a student? Who is faculty?). The server uses this to validate `JWT` tokens during login.

### 👩‍🏫 Faculty (Trigger Actor)
- **Primary Interface:** Mobile App / SmartBoard.
- **Coordination:** Bridges the physical classroom to the digital session. By entering the OTP on the SmartBoard, they "bind" the physical room's hardware to the server's session.

### 👨‍🎓 Student (End-User Actor)
- **Primary Interface:** Mobile App.
- **Coordination:** The "Data Generator." They collect physical signals (Wi-Fi/Bluetooth) and send them to the server for a "handshake" of trust.

---

## 🔒 Security Synchronization
1.  **Shared Secret:** When a session starts, the Backend and SmartBoard share a session-specific secure channel.
2.  **Time Sync:** All actors use NTP (Network Time Protocol) to ensure the 5-second QR window is synchronized across the Student App, SmartBoard, and Server.

*Created with ❤️ for the IntelliAttend Architecture Team.*
