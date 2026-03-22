# 🖥️ SmartBoard-Server Communication Protocol (v3.1)

This document outlines the specialized communication layer between the SmartBoard Portal (Flutter Web/Standalone) and the IntelliAttend Backend.

---

## 1. The Relationship: "Identity Pinning"
The SmartBoard is treated as a **Fixed-Location Trusted Node**. 
*   **Binding**: Each SmartBoard is cryptographically pinned to a specific `classroom_id` via its **MAC Address**.
*   **Trust Model**: The SmartBoard is the only entity authorized to display the "Rotating QR Seed" for a specific session.

---

## 2. Communication Protocols

The SmartBoard uses a **Hybrid Protocol** approach for performance and reliability:
1.  **REST (HTTPS)**: For the initial "Handshake" and "Vault Sync" (High reliability).
2.  **WebSocket (WSS)**: For real-time student check-in telemetry (Low latency).

---

## 3. Core Transactions & Data Flow

### A. The Handshake (Initiation)
When the teacher enters the OTP, the SmartBoard "links" to the cloud session.
*   **Endpoint**: `POST /api/v1/board/session/initiate`
*   **Request Payload**:
    ```json
    {
      "otp": "582910",
      "board_mac": "00:AA:BB:CC:DD:EE"
    }
    ```
*   **Server Response**:
    ```json
    {
      "status": "success",
      "data": {
        "session_id": "sess_9921",
        "session_secret": "k3j7-m9n2-p4l1",
        "jwt_token": "board_access_token_here",
        "roster": [{ "student_id": "23N31A6601", "name": "Alice" }]
      }
    }
    ```
*   **Transaction**: The server verifies the OTP, checks if the MAC address belongs to the classroom assigned to that session, and hands over the `session_secret`.

### B. Real-Time Telemetry (The Live Grid)
Once initiated, the SmartBoard opens a WebSocket to receive instant updates.
*   **URL**: `ws://api.intelliattend.app/ws/board?session_id=sess_9921&token=jwt_token`
*   **Data Received**:
    ```json
    {
      "event": "student_present",
      "student_id": "23N31A6601",
      "timestamp": 1711014480000
    }
    ```
*   **Transaction**: Whenever the server validates a student scan, it "pushes" this event to the SmartBoard. The SmartBoard UI instantly turns that student's tile **Green**.

### C. Offline Vault Sync (Resilience)
If the classroom Wi-Fi drops, the SmartBoard stores scans locally in an **Isar Vault**.
*   **Endpoint**: `POST /api/v1/board/sync/vault`
*   **Data Sent**: A batch of scans stored during the downtime.
*   **Transaction**: The server processes the entire batch in chunks and updates the final attendance ledger.

---

## 4. Security Requirements
1.  **Time Sync**: The SmartBoard must synchronize its internal clock with `GET /api/v1/board/time` every 10 minutes to ensure the Rotating QR (TOTP) matches the server's window.
2.  **Header Auth**: All REST requests must include the `X-Board-MAC` header for identity verification.

---

**Version**: 3.1 (Hardened)  
**Status**: Finalized Protocol
