# API Documentation: SmartBoard Hardware Registration (v3.2 — Legacy)

> **⚠️ LEGACY DOCUMENT.** The current auth scheme uses **Firebase Bearer Tokens** (see `SMARTBOARD_AUTH_API.md`).  
> The custom `board_access_token` + `X-Board-Fingerprint` flow below is still supported for backward compatibility but is no longer the recommended path.

## 1. Overview
Every SmartBoard must be registered and bound to a specific classroom (`room_id`) using a Faculty-authorized OTP. This replaces simple MAC address tracking with a secure Hardware Fingerprinting model.

## 2. Security Protocol
1. **Fingerprint:** A SHA-256 hash of `(Platform | HardwareUUID | Serial | OSInstallDate)`.
2. **First-Use Trust:** The initial registration binds the fingerprint to the board's identity.
3. **Hardware Locking:** Any subsequent fingerprint mismatch triggers a `BOARD_LOCKED` status.

## 3. Endpoints

### 3.1. Register Board
`POST /api/v1/board/register`

Used to bind a physical board to a room.

**Request:**
```json
{
  "fingerprint": "a58f9...3d2e1",
  "room_id": "CSE-LH-01",
  "faculty_otp": "654321",
  "device_metadata": {
    "os": "Windows 11",
    "model": "Samsung Interactive 65",
    "mac_address": "00:1A:2B:3C:4D:5E"
  }
}
```

**Response (200 OK):**
```json
{
  "status": "success",
  "data": {
    "board_id": "BRD_998877",
    "access_token": "eyJhbG... (Long-lived Token)",
    "heartbeat_interval": 300
  }
}
```

### 3.2. Initiate Session (Updated)
`POST /api/v1/board/session/initiate`

**Headers:**
`Authorization: Bearer <board_access_token>`
`X-Board-Fingerprint: <sha256_hash>`

**Request:**
```json
{
  "otp": "847291"
}
```
