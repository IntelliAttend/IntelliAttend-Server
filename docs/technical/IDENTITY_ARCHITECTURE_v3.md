# Final Architecture Document - Identity & Session Management (v3.1)

This document outlines the finalized approach for Student and Faculty identity management, following the "Firebase Only" login model while maintaining a custom API-driven registration process for hardware binding.

---

## 1. Registration (REST + API-Driven)
**Purpose**: To verify student identity via college email and permanently bind the account to a specific physical device (Zero-Trust).

*   **Step 1: Initiation** (`POST /api/v1/auth/student/register/initiate`)
    *   Student submits their Roll Number.
    *   Server generates a 6-digit PIN and sends it to the registered college email (`rollnumber@mrcet.ac.in`).
*   **Step 2: Verification** (`POST /api/v1/auth/student/register/verify`)
    *   Student submits the PIN.
    *   Server verifies the PIN and creates a temporary "Verified" gate in Firestore.
*   **Step 3: Completion** (`POST /api/v1/auth/student/register/complete`)
    *   Student sets their password and shares **Hardware Metadata** (Device ID, Brand, Model, OS, Play Integrity status).
    *   Server saves this hardware fingerprint to both the `users` and `students` (or `faculty`) collections.
    *   Account status is marked as `ACTIVE`.

---

## 2. Login (Firebase SDK-Driven)
**Purpose**: To authenticate the user using Google's secure infrastructure.

*   **Process**: The Mobile App uses the **Firebase Authentication SDK** (`signInWithEmailAndPassword`) to authenticate directly with Firebase.
*   **Token**: The app receives a **Firebase ID Token** (JWT signed by Google).
*   **Zero-Trust Hardware Check**:
    *   After a successful Firebase login, the Mobile App must send the `X-Device-ID` header with every request.
    *   The Backend (FastAPI) verifies the Firebase ID Token and then checks if the incoming `X-Device-ID` matches the `device_id` stored during Registration in Firestore.
    *   If the hardware does not match, the request is rejected, even if the Firebase token is valid.

---

## 3. Logout (Firebase SDK-Driven)
**Purpose**: To terminate the session.

*   **Process**: The Mobile App calls `Firebase.auth().signOut()`.
*   **Effect**: The local session is cleared, and the Firebase ID Token is invalidated on the client.
*   **Backend Sync**: Since we are "Firebase Only," the backend does not need a custom logout endpoint. The next time the app tries to use an old token, the Firebase Admin SDK on the server will reject it.

---

## 4. Summary of Protocol Evolution

| Component | v2.0 (Old) | v3.1 (New - Final) |
| :--- | :--- | :--- |
| **Login** | Custom REST + Custom JWT | **Firebase Auth SDK + Firebase ID Token** |
| **Logout** | Custom REST + Blacklist | **Firebase Auth SDK (Client-Side)** |
| **Registration** | API + Hardware Binding | **API + Hardware Binding (Same)** |
| **Hardware Binding** | Custom `dhsh` in JWT | **Firestore Lookup during Middleware** |
| **Verification** | Middleware (Custom JWT) | **Middleware (Firebase Admin SDK)** |

---

## 5. SmartBoard Silicon Identity (Windows)
**Purpose**: To anchor the classroom display to physical silicon, preventing session hijacking.

*   **Fingerprint Construction**: The SmartBoard app hashes three physical anchors:
    1.  **SMBIOS UUID** (Motherboard/BIOS ID)
    2.  **Machine GUID** (Windows Install ID)
    3.  **Processor ID** (CPU Silicon ID)
*   **Protocol**:
    1.  **Registration** (`POST /api/v1/board/register`): The installer binds the classroom (e.g., `4209`) to the SHA-256 fingerprint.
    2.  **Handshake** (`POST /api/v1/board/session/initiate`): The board authenticates via `Authorization: Bearer <Firebase ID Token>` (recommended) or legacy `X-Board-MAC` header with the fingerprint.
    3.  **Verification**: The backend (FastAPI) uses a `verify_board_signature` dependency (legacy) or Firebase token verification (recommended) to lookup the fingerprint in the `smartboards` collection. If the device is not registered or is in the wrong room, the request is rejected with a **403 Forbidden**.

> **Note:** The legacy `X-Board-MAC` header auth and the Firebase Bearer token auth coexist. New SmartBoard deployments should use Firebase auth exclusively (see `SMARTBOARD_AUTH_API.md`).

---
