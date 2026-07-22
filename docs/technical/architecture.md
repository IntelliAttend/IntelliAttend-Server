# IntelliAttend Backend Architecture

## System Components & Protocols

### 1. Primary Communication: REST API
The core system operates via a FastAPI-based High-Performance Backend communicating primarily in JSON.

- **Base URLs**:
  - Production: `https://intelliattend.balaseetharamanjaneyulu.com`
  - Development/Debug: `https://api-dev.balaseetharamanjaneyulu.com`
  - Local Dev / Android Emulator: `http://10.0.2.2:8000/` or Local IP.

- **Key API Domains**:
  1. `/api/v1/auth/`: Device registration, JWT Login, and Forgot Password mechanisms (backed by email-sent OTPs and rigorous `AuditService` server logs).
  2. `/api/v1/session/`: Managing the lifecycle of a class. The Faculty creates a session, which provides an OTP to securely link the physical SmartBoard.
  3. `/api/v1/attendance/`: Processing the incoming Student location and biometric signatures through the backend `TrustEngine`.

### 2. Real-Time Communication: Firebase Operations
- **PostgreSQL + WebSocket (Live Sync)**: Operates as a live state machine. The FastAPI backend mutates Pestore documents upon evaluating student attendance. The connected Mobile Apps and SmartBoards listen to these documents, triggering instant live UI redraws.
- **Firebase Cloud Messaging (FCM)**: Remote push notifications pushed from the server.

### 3. The Physical "Handshake": QR & Sensors
To defeat location spoofing, the system requires a tight physical handshake between the SmartBoard and the Phone.

1. **Animated Cryptographic QR Code**:
   The backend assigns a secure `session_secret` upon session creation. The SmartBoard uses this secret to generate a rotating **Time-Based One-Time Password (TOTP)** QR Code every 5 seconds.
2. **The "Trust Packet"**:
   The student app scans the TOTP token and bundles it with raw sensor telemetry into a "Trust Packet":
     - **GPS Coordinates**: (Latitude, Longitude, Accuracy) to ensure geofence compliance.
     - **Wi-Fi BSSID/RSSI**: To verify the student is connected to the specific classroom network node.
     - **Bluetooth Low Energy (BLE)**: Scans for localized classroom beacons to guarantee extreme physical proximity.

### 4. Communication Flow Summary
1. **Faculty Creation**: Faculty clicks "Start Session" on their mobile app -> Server registers session in DB and issues an OTP.
2. **SmartBoard Linkage**: Teacher enters OTP on SmartBoard -> SmartBoard executes `POST /api/v1/session/verify-otp` and receives the session schema.
3. **Board QR Generation**: SmartBoard locally generates rotating QR hashes aligned with the server's TOTP `session_secret`.
4. **Student Submission**: Student scans the QR Code in the classroom, gathers Local Sensors, and posts the combined "Trust Packet" to `POST /api/v1/attendance/submit`.
5. **Trust Validation**: The backend evaluates the physical trust matrices (`TrustEngine`) and marks the attendance with a definitive Trust Score.
6. **Live Broadcast**: Server alters the Firestore manifest. SmartBoard and Phone seamlessly update state.

### 5. Automated System Verification Scripts
Run these scripts to trigger live full-scale systemic simulations over the running server:
- `python scripts/test_otp_flow.py`: Verifies the forgot-password workflows, OTP email injections, and Audit Log persistence.
- `python scripts/test_real_flow.py`: Runs a complete automated Faculty -> SmartBoard -> Student -> TrustEngine lifecycle.
