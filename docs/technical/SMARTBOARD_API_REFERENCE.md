# SmartBoard API Reference v1.1

**Base URL:** `https://api-dev.balaseetharamanjaneyulu.com/api/v1/device`  
**Local Dev:** `http://localhost:8000/api/v1/device`  
**Content-Type:** `application/json`  

---

## Table of Contents

1. [Authentication Overview](#1-authentication-overview)
2. [Step 0: Firebase Auth (Device-side)](#2-step-0-firebase-auth-device-side)
3. [Step 1: Ignition Login](#3-step-1-ignition-login)
4. [Step 2: OTP Verification](#4-step-2-otp-verification)
5. [Step 3: Hardware Binding](#5-step-3-hardware-binding)
6. [Post-Registration: Heartbeat](#6-post-registration-heartbeat)
7. [Error Reference](#7-error-reference)
8. [Full Sequence Flow](#8-full-sequence-flow)

---

## 1. Authentication Overview

The SmartBoard uses **Firebase Auth** as the sole identity provider. There are no custom JWTs issued by the server.

**Two authentication phases:**

| Phase | Mechanism | When |
|-------|-----------|------|
| **Pre-registration** | `FirebaseAuth.signInWithEmailAndPassword()` → ID Token | Step 0 (device-side) |
| **Post-registration** | `FirebaseAuth.signInWithCustomToken()` → ID Token | After Step 3 completes |

### Headers

Every API call (except Step 2 OTP verify) requires:

```
Authorization: Bearer <Firebase ID Token>
Content-Type: application/json
```

---

## 2. Step 0: Firebase Auth (Device-side)

The SmartBoard authenticates with Firebase Auth directly using credentials entered on the physical board.

### Firebase Auth Credentials

| Field | Value | Example |
|-------|-------|---------|
| **email** | `{board_id_lowercase}@smartboard.intelliattend.com` | `iasb-4208@smartboard.intelliattend.com` |
| **password** | Setup password (from admin) | `Intelli#Board@2026` |

### Flutter/Dart SDK Call

```dart
import 'package:firebase_auth/firebase_auth.dart';

final UserCredential userCredential = await FirebaseAuth.instance
    .signInWithEmailAndPassword(
      email: 'iasb-4208@smartboard.intelliattend.com',
      password: 'Intelli#Board@2026',
    );

final String idToken = await userCredential.user!.getIdToken();
// idToken is used in Authorization header for all API calls
```

### Deriving the Firebase Email

```
board_id: IASB-4208
email:    iasb-4208@smartboard.intelliattend.com
```

> **Important:** The board_id + email mapping is established during provisioning (`final_provision.py`). The board does NOT need to know the email — it derives it from its own board_id.

---

## 3. Step 1: Ignition Login

**Triggers OTP to IT Admin if board is not registered.**

### Request

```
POST /api/v1/device/register/login
Authorization: Bearer <Firebase ID Token>
Content-Type: application/json
```

**Body:** Empty (identity is derived from Firebase ID Token)

### Response (200 OK — Not Registered)

```json
{
  "is_registered": false,
  "otp_required": true,
  "smart_board_id": "IASB-4208",
  "classroom_id": "room_4208",
  "otp": null
}
```

### Response (200 OK — Already Registered)

```json
{
  "is_registered": true,
  "otp_required": false,
  "smart_board_id": "IASB-4208",
  "classroom_id": "room_4208",
  "otp": null
}
```

| Field | Type | Description |
|-------|------|-------------|
| `is_registered` | bool | `false` = board needs registration; `true` = already registered, go to idle |
| `otp_required` | bool | `true` if OTP was sent to IT admin's email |
| `smart_board_id` | string | Provisioned board ID |
| `classroom_id` | string or null | Bound classroom |
| `otp` | string or null | Always `null` (reserved for future debug use) |

### SmartBoard Logic

```
if response.is_registered == true:
    → Show IDLE SCREEN (already registered)
else:
    → Show OTP ENTRY SCREEN
    → An OTP has been emailed to ITadmin@mrcet.ac.in
    → Wait for IT admin to read OTP and enter it on the board
```

### Error Responses

| Status | Detail | Meaning |
|--------|--------|---------|
| 401 | `{"error_code": "AUTH_FAILED", "message": "..."}` | Invalid/expired Firebase ID Token |
| 401 | `{"error_code": "ACCOUNT_DELETED", "message": "..."}` | Firebase Auth user deleted — re-provision the board |
| 403 | `{"error_code": "BOARD_NOT_FOUND", "message": "..."}` | Firebase UID not found in `smart_boards` collection |
| 403 | `{"error_code": "ACCOUNT_DISABLED", "message": "..."}` | Firebase Auth account disabled |

---

## 4. Step 2: OTP Verification

**Verifies the 6-digit OTP that was emailed to the IT Admin.**  

**No auth required** for this step (matches faculty/student registration pattern).

### Request

```
POST /api/v1/device/register/verify
Content-Type: application/json
```

```json
{
  "smart_board_id": "IASB-4208",
  "otp": "483291"
}
```

| Field | Type | Description |
|-------|------|-------------|
| `smart_board_id` | string | Board ID (must match the board being registered) |
| `otp` | string | 6-digit OTP from IT admin's email |

### Response (200 OK)

```json
{
  "status": "success",
  "verification_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJJQVNCLTQyMDgiLCJ0eXBlIjoiYm9hcmRfdmVyaWZpY2F0aW9uIiwiZXhwIjoxNzQ2OTUyNjAwfQ...",
  "message": "OTP verified successfully."
}
```

| Field | Type | Description |
|-------|------|-------------|
| `status` | string | Always `"success"` |
| `verification_token` | string | **JWT (15min TTL)** — required for Step 3 |
| `message` | string | Human-readable confirmation |

> **The `verification_token`** is a server-signed JWT that proves the OTP was verified. It contains `sub: board_id`, `type: board_verification`, and expires in 15 minutes. This token **must** be passed to Step 3.

### Error Response (400)

```json
{
  "detail": "Invalid or expired OTP."
}
```

### OTP Lifecycle

| Property | Value |
|----------|-------|
| **Length** | 6 digits |
| **TTL** | 120 seconds (2 minutes) |
| **Storage** | Redis only (`otp:auth:board_registration:{board_id}`) |
| **Max attempts** | 3 (after which OTP is invalidated) |
| **Delivery** | Email via Mailtrap API to IT Admin |
| **Recipient** | `ITadmin@mrcet.ac.in` (configured per board in Firestore `it_admin_email` field) |

---

## 5. Step 3: Hardware Binding

**Completes registration by binding hardware identity + sending hardware specs.**  
**Returns `firebase_uid` + `custom_token`** — the board uses these to enter idle screen.

### Request

```
POST /api/v1/device/register/complete
Authorization: Bearer <Firebase ID Token>
Content-Type: application/json
```

```json
{
  "smart_board_id": "IASB-4208",
  "hardware_id": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "verification_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "metadata": {
    "brand": "MAXHUB",
    "model": "UM-75 Pro",
    "os_name": "Android",
    "os_version": "12.0",
    "storage_total_gb": 128,
    "storage_free_gb": 82,
    "ram_total_gb": 8,
    "ram_free_gb": 3.2,
    "cpu_model": "Qualcomm Snapdragon 845",
    "cpu_cores": 8,
    "cpu_arch": "arm64",
    "screen_size_inch": 75,
    "screen_resolution": "3840x2160",
    "touch_capable": true,
    "firmware_version": "v3.2.1",
    "app_version": "2.1.0",
    "storage_type": "eMMC",
    "motherboard_serial": "MB-4208-2024-A",
    "cpu_id": "QC-SD845-7A3F",
    "mac_address": "AA:BB:CC:DD:EE:FF",
    "network_wifi_mac": "AA:BB:CC:DD:EE:FF",
    "network_ip": "192.168.1.100",
    "disk_serial": "DSK-4208-001"
  }
}
```

### Request Fields

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `smart_board_id` | string | **Yes** | Board ID (validated against Firebase ID Token) |
| `hardware_id` | string | **Yes** | SHA-256 hash of stable hardware identifier |
| `verification_token` | string | **Yes** | JWT from Step 2 (must be <15min old, match board_id) |
| `metadata` | object | No | Hardware specs (strongly recommended — see below) |

### `metadata` — Hardware Specs Schema

The SmartBoard collects all these from its own hardware. Fields marked **Required** are validated server-side.

| Field | Type | Required | Description | Example |
|-------|------|----------|-------------|---------|
| `motherboard_serial` | string | **Yes** | Motherboard/PCB serial number | `"MB-4208-2024-A"` |
| `cpu_id` | string | **Yes** | CPU unique identifier | `"QC-SD845-7A3F"` |
| `mac_address` | string | **Yes** | Primary MAC address | `"AA:BB:CC:DD:EE:FF"` |
| `os_name` | string | **Yes** | Operating system | `"Android"` |
| `os_version` | string | **Yes** | Full OS version | `"12.0"` |
| `ram_gb` | integer | **Yes** | Total RAM in GB | `8` |
| `brand` | string | No | Manufacturer | `"MAXHUB"` |
| `model` | string | No | Device model | `"UM-75 Pro"` |
| `storage_total_gb` | float | No | Total storage | `128` |
| `storage_free_gb` | float | No | Free storage | `82` |
| `ram_total_gb` | float | No | Total RAM (float) | `8` |
| `ram_free_gb` | float | No | Free RAM | `3.2` |
| `cpu_model` | string | No | CPU model name | `"Snapdragon 845"` |
| `cpu_cores` | integer | No | CPU core count | `8` |
| `cpu_arch` | string | No | Architecture | `"arm64"` |
| `screen_size_inch` | float | No | Screen diagonal | `75` |
| `screen_resolution` | string | No | Display resolution | `"3840x2160"` |
| `touch_capable` | bool | No | Touch support | `true` |
| `firmware_version` | string | No | Firmware/BiOS | `"v3.2.1"` |
| `app_version` | string | No | SmartBoard app | `"2.1.0"` |
| `storage_type` | string | No | Storage tech | `"eMMC"` |
| `network_wifi_mac` | string | No | WiFi MAC | `"AA:BB:CC:DD:EE:FF"` |
| `network_ip` | string | No | IP address | `"192.168.1.100"` |
| `disk_serial` | string | No | Disk serial | `"DSK-4208-001"` |

### Response (200 OK — Registration Complete)

```json
{
  "board_id": "IASB-4208",
  "smart_board_id": "IASB-4208",
  "hardware_id": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "status": "ACTIVE",
  "is_registered": true,
  "firebase_uid": "c10Ai1RuLEXbSBBISG1ZWWLlw543",
  "custom_token": "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.eyJhdWQiOiJodHRwczovL2lkZW50aXR5dG9vbGtpdC5nb29nbGVhcGlzLmNvbS9nb29nbGUuaWRlbnRpdHkuaWRlbnRpdHl0b29sa2l0LnYxLklkZW50aXR5VG9vbGtpdCIsImlhdCI6MTc0Njk1MjUzMiwiZXhwIjoxNzQ2OTU2MTMyLCJpc3MiOiJmaXJlYmFzZS1hZG1pbnNkay1mYnN2Y0BpbnRlbGxpYXR0ZW5kLWEyNTY0LmlhbS5nc2VydmljZWFjY291bnQuY29tIiwic3ViIjoiZmlyZWJhc2UtYWRtaW5zZGstZmJzdmNAaW50ZWxsaWF0dGVuZC1hMjU2NC5pYW0uZ3NlcnZpY2VhY2NvdW50LmNvbSIsInVpZCI6ImMxMEFpMVJ1TEVYYlNCQklTRzFaV1dMbHc1NDMifQ...",
  "classroom_id": "room_4208",
  "room_name": "Hall 4208",
  "building": "Main Block",
  "department": "CSE-AIML-A_2025",
  "capacity": 70
}
```

| Field | Type | Source | Description |
|-------|------|--------|-------------|
| `board_id` | string | Firestore | Board ID |
| `smart_board_id` | string | Firestore | Board ID (alias) |
| `hardware_id` | string | Request | Echo of sent hardware hash |
| `status` | string | Server | `"ACTIVE"` |
| `is_registered` | bool | Server | `true` |
| **`firebase_uid`** | string | Firestore | **Auto-generated Firebase UID** — use with custom token |
| **`custom_token`** | string | Firestore | **Firebase Custom Token** — sign in with this |
| `classroom_id` | string | Firestore | Bound classroom |
| `room_name` | string | Firestore | Room display name |
| `building` | string | Firestore | Building name |
| `department` | string | Firestore | Department |
| `capacity` | int | Firestore | Room capacity |

### SmartBoard Action After Receiving Response

```dart
// 1. Sign in with the custom_token
final UserCredential cred = await FirebaseAuth.instance
    .signInWithCustomToken(response['custom_token']);

// 2. Board is now authenticated as uid = response['firebase_uid']
// 3. Enter IDLE SCREEN — never return to registration
```

### Error Responses

| Status | Detail | Meaning |
|--------|--------|---------|
| 401 | `"Invalid verification token"` | Token expired, wrong board_id, or wrong type |
| 401 | `"Verification token expired or invalid"` | Token >15min old |
| 403 | `"Board ID in request body does not match authenticated board."` | `smart_board_id` doesn't match Firebase token |
| 403 | `"This hardware is already registered to another SmartBoard account (...)"` | Duplicate hardware binding |
| 404 | `"Provisioned account not found"` | Board not provisioned in Firestore |

---

## 6. Post-Registration: Heartbeat

**Periodic telemetry (recommended: every 5 minutes).**

### Request

```
POST /api/v1/device/heartbeat
Authorization: Bearer <Firebase ID Token>
Content-Type: application/json
```

```json
{
  "smart_board_id": "IASB-4208",
  "hardware_id": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "screen_state": "idle",
  "uptime_seconds": 3600,
  "app_version": "2.1.0",
  "system_metrics": {
    "memory_usage_mb": 2048,
    "cpu_load_percent": 23.5,
    "network_latency_ms": 45
  },
  "timestamp": "2026-05-11T10:30:00Z"
}
```

| Field | Type | Description |
|-------|------|-------------|
| `smart_board_id` | string | Board ID |
| `hardware_id` | string | Must match the one registered in Step 3 |
| `screen_state` | string | `"idle"` / `"attendance"` / `"pre_flight"` |
| `uptime_seconds` | int | Board uptime in seconds |
| `app_version` | string | SmartBoard app version |
| `system_metrics` | object | Nested metrics object |
| `timestamp` | datetime (ISO 8601) | Client timestamp |

### Response (200 OK)

```json
{
  "status": "ok",
  "server_time": "2026-05-11T10:30:00.123456"
}
```

### Error Response (401)

```json
{
  "detail": "Hardware security binding violation."
}
```
This means the `hardware_id` in the heartbeat doesn't match the registered one.

---

## 7. Error Reference

### Standard Error Shape

```json
{
  "detail": "Human-readable error message"
}
```

Some errors return structured detail:

```json
{
  "detail": {
    "error_code": "BOARD_NOT_FOUND",
    "message": "SmartBoard not found in registry. Re-provision the board."
  }
}
```

### Error Codes

| HTTP Status | error_code | Description |
|-------------|------------|-------------|
| 400 | — | Invalid or expired OTP |
| 401 | `AUTH_FAILED` | Firebase ID Token invalid/expired |
| 401 | `ACCOUNT_DELETED` | Firebase Auth user deleted |
| 401 | — | Verification token expired or invalid |
| 403 | `ACCOUNT_DISABLED` | Firebase account disabled |
| 403 | `BOARD_NOT_FOUND` | Firebase UID not in `smart_boards` collection |
| 403 | — | Board ID mismatch (request body vs token) |
| 403 | — | Hardware already bound to another board |
| 404 | — | Provisioned account not found in Firestore |

---

## 8. Full Sequence Flow

```
┌─────────────┐          ┌──────────────────┐          ┌───────────┐
│ SmartBoard  │          │   Firebase Auth   │          │  Server   │
│    App      │          │                  │          │           │
└──────┬──────┘          └────────┬─────────┘          └─────┬─────┘
       │                          │                         │
       │  signInWithEmailAndPassword                         │
       │  (derived email + password)                         │
       ├─────────────────────────►│                         │
       │◄─────────────────────────┤ (ID Token)               │
       │                          │                         │
       │  POST /register/login    │                         │
       │  Authorization: Bearer   │                         │
       ├──────────────────────────────────────────────────►│
       │◄──────────────────────────────────────────────────┤
       │  200: is_registered=false                          │
       │  ─────────────────────                             │
       │  SHOW OTP ENTRY SCREEN                             │
       │                          │                         │
       │  Admin reads OTP from email                        │
       │◄─────────────────────────                          │
       │                          │                         │
       │  POST /register/verify   │                         │
       │  {smart_board_id, otp}   │                         │
       ├──────────────────────────────────────────────────►│
       │◄──────────────────────────────────────────────────┤
       │  200: verification_token                           │
       │  ─────────────────────                             │
       │  Board collects hardware specs                     │
       │  (OS, CPU, RAM, storage, screen,                   │
       │   firmware, serial numbers, etc.)                  │
       │                          │                         │
       │  POST /register/complete │                         │
       │  Authorization: Bearer   │                         │
       │  {smart_board_id,        │                         │
       │   hardware_id,           │                         │
       │   verification_token,    │                         │
       │   metadata: {all specs}} │                         │
       ├──────────────────────────────────────────────────►│
       │◄──────────────────────────────────────────────────┤
       │  200: firebase_uid + custom_token + ACTIVE         │
       │  ─────────────────────                             │
       │  signInWithCustomToken   │                         │
       ├─────────────────────────►│                         │
       │                          │                         │
       │  ENTER IDLE SCREEN       │                         │
       │  (never returns to reg)  │                         │
```

---

**Version:** 1.1  
**Date:** 2026-05-11  
**For:** SmartBoard App Team
