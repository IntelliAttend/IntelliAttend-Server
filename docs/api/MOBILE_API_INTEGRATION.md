# IntelliAttend Mobile API Integration Guide (v1.0)

This document provides the official technical specifications for the mobile app (Android/Kotlin) to communicate with the IntelliAttend Backend.

## 🌐 1. Server Configuration
The development server is exposed via a secure tunnel to provide a production-like environment (HTTPS, Domain-based routing).

| Environment | Base URL | Protocol |
| :--- | :--- | :--- |
| **Development** | `https://api-dev.balaseetharamanjaneyulu.com` | HTTPS (TLS 1.3) |
| **Production** | `https://api.intelliattend.app` (Future) | HTTPS |

---

## 🔑 2. Authentication & Security
The API uses **JWT (JSON Web Tokens)** for stateless session management.

### Headers Required for All Requests
- `Content-Type: application/json`
- `Authorization: Bearer <YOUR_JWT_TOKEN>` (Except for Login/Register)
- `X-Trace-ID: <UUID>` (Optional but recommended for debugging/logs)

### Authentication Flow
1. **Login:** `POST /api/v1/auth/login`
2. **Refresh:** `POST /api/v1/auth/refresh` (To get a new Access Token)
3. **MFA/OTP:** Some administrative actions require an OTP sent via email.

---

## 📡 3. Core API Endpoints

### 🩺 Connectivity Test (Health Check)
**Endpoint:** `GET /health`
**Purpose:** Use this to verify the server is reachable before making complex calls.
**Expected Response:**
```json
{
  "status": "ok",
  "service": "IntelliAttend API",
  "version": "1.0.0"
}
```

### 🔐 Auth & Identity
| Method | Path | Description |
| :--- | :--- | :--- |
| `POST` | `/api/v1/auth/register` | Student registration |
| `POST` | `/api/v1/auth/login` | Returns Access & Refresh Token |
| `POST` | `/api/v1/auth/forgot-password` | Initiates 6-digit PIN request |
| `POST` | `/api/v1/auth/verify-otp` | Validates PIN & returns Reset Token |
| `POST` | `/api/v1/auth/reset-password` | Sets new password using Reset Token |
| `GET` | `/api/v1/student/profile` | Fetches current student details |

---

## 🛠️ Password Reset Flow (Step-by-Step)

**Step 1: Request PIN**
- **Payload:** `{ "id": "23N31A6645", "email": "user@mrcet.ac.in" }`
- **Behavior:** Look for the PIN in the **Server Logs** during development.

**Step 2: Verify PIN**
- **Payload:** `{ "username": "23N31A6645", "otp": "123456" }`
- **Response:** `{ "success": "True", "reset_token": "JWT_HERE" }`

**Step 3: Reset Password**
- **Payload:** `{ "token": "JWT_FROM_STEP_2", "new_password": "NewSecurePassword123" }`
- **Response:** `{ "success": "True", "message": "Password updated successfully." }`

### 📍 Attendance Submission (The "Scan" Flow)
**Endpoint:** `POST /api/v1/attendance/submit`
**Payload Requirements:**
- `session_id`: UUID from the QR code.
- `qr_payload`: The signed JWS token from the SmartBoard.
- `location`: `{ "lat": 0.0, "lng": 0.0, "accuracy": 1.0 }`
- `device_fingerprint`: Unique hardware-bound ID.

### 📱 Device Management (INT-QR-IDENTITY-001)
To prevent proxy-attendance, the app must bind to a specific device.
| Method | Path | Description |
| :--- | :--- | :--- |
| `POST` | `/api/v1/student/register-device` | Binds the current phone to the account |
| `GET` | `/api/v1/student/device-status` | Checks if current device is authorized |

---

## ⚡ 4. Real-Time Communication
For live status updates (e.g., "Attendance Verified" toast), the app should connect to the WebSocket gateway.

**Base WS URL:** `wss://api-dev.balaseetharamanjaneyulu.com/api/v1/websocket/connect`

---

## 🚧 5. Common Error Codes
| Code | Meaning | Mobile Action |
| :--- | :--- | :--- |
| `401` | Token Expired | Perform Token Refresh or Redirect to Login |
| `403` | Device Mismatch | Show "Unauthorized Device" security screen |
| `429` | Rate Limited | Implement Exponential Backoff |
| `422` | Validation Error | Check JSON payload structure (Pydantic error) |

---

## 🛠️ 6. Debugging & Logs
If a request fails, the server logs it with a `trace_id`. Mobile developers should capture the `X-Trace-ID` from the response headers and share it with the backend team for rapid troubleshooting.

**Validation Logs:**
For debugging QR scan failures, use:
`POST /api/v1/attendance/validation-log`
This allows the app to send local sensor data (BLE/WiFi lists) to the server for forensic analysis when a "Trust Score" is too low.
