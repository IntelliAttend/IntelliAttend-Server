# SmartBoard Integration Contract v1.1

## 1. Overview

This document defines the exact protocol between the **SmartBoard App** (Flutter/embedded) and the **IntelliAttend Server (Titan)** for device registration, identity provisioning, and ongoing operations.

**Key Principle:** The SmartBoard **never uses email for login**. Only `board_id` + `password`. Firebase Auth UID is auto-generated server-side.

### Authentication Architecture

The SmartBoard follows the **standardized auth pattern** used by faculty and student mobile apps:

1. **Firebase Auth is the sole identity provider.** The SmartBoard authenticates with Firebase Auth directly using email + password. The email is derived from the board ID (`{board_id}@smartboard.intelliattend.com`).
2. **Firebase ID Tokens** are presented to the server via `Authorization: Bearer <token>` for all API calls.
3. **No custom server JWTs** are issued — the SmartBoard's Firebase Auth session is its identity.
4. After successful registration, the board receives a **Firebase Custom Token** to sign in with Firebase Auth and enter idle screen.

```
SmartBoard                    Firebase Auth                     Server
    │                              │                               │
    │  signInWithEmailAndPassword   │                               │
    │  (derived email + password)   │                               │
    │ ───────────────────────────► │                               │
    │ ◄───────────────────────────── (ID Token)                     │
    │                              │                               │
    │  POST /device/register/login │                               │
    │  Authorization: Bearer <ID>  │                               │
    │ ───────────────────────────────────────────────────────────► │
    │                              │                               │
```

---

## 2. Provisioning (Server-Side, Admin CLI)

Before a SmartBoard can be physically registered, an admin runs `provision_smartboard.py` which:

1. Creates a **Firebase Auth user** (UID auto-generated, email derived from board ID)
2. Generates a **Firebase Custom Token** for machine-to-machine auth
3. Creates a **Firestore document** in `smart_boards/{board_id}`

### Provisioned Document: `smart_boards/IASB-4208`

```json
{
  "board_id": "IASB-4208",
  "firebase_uid": "MNamNjVdqZSJTHF9IWDrX3P8wBE3",
  "email": "iasb-4208@smartboard.intelliattend.com",
  "classroom_id": "room_4208",
  "room_name": "Hall 4208",
  "building": "Block 4",
  "department": "Computer Science",
  "it_admin_email": "ITadmin@mrcet.ac.in",
  "custom_token": "eyJhbGciOi...",
  "status": "PROVISIONED",
  "is_registered": false,
  "hardware_id": null,
  "provisioned_at": "<server_timestamp>",
  "last_seen_at": null,
  "hardware_details": {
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

### Provisioning Output (given to IT Admin)

```
Board ID:         IASB-4208
Firebase UID:     MNamNjVdqZSJTHF9IWDrX3P8wBE3  (auto-generated, never set manually)
Account Email:    iasb-4208@smartboard.intelliattend.com  (never used for login)
Setup Password:   Intelli#Board@2026
Custom Token:     eyJhbGciOi...  (length: ~600 chars, see §5)
Classroom Bound:  Hall 4208 (Room ID: room_4208)
Admin Email:      ITadmin@mrcet.ac.in
Status:           is_registered = false
```

---

## 3. Registration Flow (4 API Calls)

The SmartBoard App makes exactly 4 API calls during first-time setup. After step 4, the board enters **idle screen**.

### Step 1: Ignition Login

| | |
|---|---|
| **Method** | `POST` |
| **Endpoint** | `/api/v1/device/register/login` |
| **Auth** | Firebase ID Token (`Authorization: Bearer <token>`) |

The SmartBoard authenticates with Firebase Auth directly using email + password
(email is derived from board ID: `{board_id}@smartboard.intelliattend.com`).
The Firebase ID Token is presented in the `Authorization` header.

**Request:** No request body required. Identity is derived from the Firebase ID Token.

**Response (200 OK) — not registered:**
```json
{
  "is_registered": false,
  "otp_required": true,
  "smart_board_id": "IASB-4208",
  "classroom_id": "room_4208",
  "otp": null
}
```

> **SmartBoard Action:** Since `is_registered: false`, show the **OTP Entry Screen**. An OTP has been sent to the IT Admin's email (`ITadmin@mrcet.ac.in`). The `otp` field is only populated in development environment.

---

### Step 2: OTP Verification

| | |
|---|---|
| **Method** | `POST` |
| **Endpoint** | `/api/v1/device/register/verify` |
| **Auth** | None |

**Request:**
```json
{
  "smart_board_id": "IASB-4208",
  "otp": "123456"
}
```

**Response (200 OK):**
```json
{
  "status": "success",
  "verification_token": "eyJhbGciOi...",
  "message": "OTP verified successfully."
}
```

> `verification_token` is a short-lived JWT (15 min TTL). **Required for step 3.**

**Error (400):**
```json
{
  "detail": "Invalid or expired OTP."
}
```

---

### Step 3: Hardware Binding with Comprehensive Specs

| | |
|---|---|
| **Method** | `POST` |
| **Endpoint** | `/api/v1/device/register/complete` |
| **Auth** | Firebase ID Token (`Authorization: Bearer <firebase_id_token>`) |

**Request:**
```json
{
  "smart_board_id": "IASB-4208",
  "hardware_id": "sha256_of_bios_serial_or_hardware_fingerprint",
  "verification_token": "eyJhbGciOi...",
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

**Response (200 OK) — REGISTRATION COMPLETE:**
```json
{
  "board_id": "IASB-4208",
  "smart_board_id": "IASB-4208",
  "hardware_id": "sha256_of_bios_serial_or_hardware_fingerprint",
  "status": "ACTIVE",
  "is_registered": true,
  "firebase_uid": "MNamNjVdqZSJTHF9IWDrX3P8wBE3",
  "custom_token": "eyJhbGciOi...",
  "classroom_id": "room_4208",
  "room_name": "Hall 4208",
  "building": "Block 4",
  "department": "Computer Science",
  "capacity": 70
}
```

> **Critical:** This response contains `firebase_uid` and `custom_token`. The SmartBoard **MUST** receive these to proceed. Without them, the board stays on the registration screen.
> - `firebase_uid`: The auto-generated Firebase Auth UID
> - `custom_token`: A Firebase Custom Token (~600 chars) — use with `FirebaseAuth.instance.signInWithCustomToken()` to authenticate
> - Once received, the board enters **idle screen** and never returns to registration

---

## 4. Hardware Specs Schema (`metadata` field in Step 3)

All fields below are what the SmartBoard collects from its own hardware and sends in the `metadata` object. Fields marked **Required** are mandatory for a successful binding; all others are optional but strongly recommended.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `motherboard_serial` | string | **Yes** | Motherboard/PCB serial number |
| `cpu_id` | string | **Yes** | CPU unique identifier |
| `mac_address` | string | **Yes** | Primary MAC address (format: `AA:BB:CC:DD:EE:FF`) |
| `os_name` | string | **Yes** | Operating system name (default: `"Windows"`) |
| `os_version` | string | **Yes** | Full OS version string |
| `ram_gb` | integer | **Yes** | Total RAM in GB |
| `brand` | string | No | Manufacturer (e.g. `"MAXHUB"`, `"Samsung"`) |
| `model` | string | No | Device model (e.g. `"UM-75 Pro"`) |
| `storage_total_gb` | float | No | Total storage capacity in GB |
| `storage_free_gb` | float | No | Currently free storage in GB |
| `ram_total_gb` | float | No | Total RAM in GB (float precision) |
| `ram_free_gb` | float | No | Currently free RAM in GB |
| `cpu_model` | string | No | CPU model name |
| `cpu_cores` | integer | No | Number of CPU cores |
| `cpu_arch` | string | No | CPU architecture (`"arm64"`, `"x86_64"`, etc.) |
| `screen_size_inch` | float | No | Screen diagonal in inches |
| `screen_resolution` | string | No | Display resolution (e.g. `"3840x2160"`) |
| `touch_capable` | bool | No | Whether display supports touch input |
| `firmware_version` | string | No | BIOS/UEFI/firmware version |
| `app_version` | string | No | SmartBoard app version |
| `storage_type` | string | No | Storage technology (`"SSD"`, `"HDD"`, `"eMMC"`) |
| `network_wifi_mac` | string | No | WiFi adapter MAC address |
| `network_ip` | string | No | Current IP address |
| `disk_serial` | string | No | Disk drive serial number |

---

## 5. Custom Token

**What it is:** A Firebase Custom Token generated server-side via `auth.create_custom_token(firebase_uid, {"role": "smartboard"})`. It is a signed JWT.

**Length:** ~600 characters (varies slightly with each generation).

**How the SmartBoard uses it:**
```dart
// Flutter/Dart
final AuthResult = await FirebaseAuth.instance.signInWithCustomToken(customToken);
```

**What it contains (decoded):**
```json
{
  "iss": "firebase-adminsdk-...@intelliattend-a2564.iam.gserviceaccount.com",
  "sub": "firebase-adminsdk-...@intelliattend-a2564.iam.gserviceaccount.com",
  "aud": "https://identitytoolkit.googleapis.com/...",
  "uid": "MNamNjVdqZSJTHF9IWDrX3P8wBE3",
  "iat": 1778433522,
  "exp": 1778437122,
  "claims": { "role": "smartboard" }
}
```

**Token expiry:** 60 minutes from issuance. The SmartBoard should re-authenticate if it detects an expired token. A new custom token can be obtained by repeating the registration flow or via admin refresh.

---

## 6. `hardware_id` (Fingerprint)

The `hardware_id` field sent in step 3 is a **SHA-256 hash** that uniquely identifies the physical device. The SmartBoard should derive it from stable, immutable hardware identifiers (BIOS serial, TPM, secure enclave, etc.).

**Minimum length:** 8 characters (full SHA-256 hex string preferred: 64 chars).

This `hardware_id` becomes the **primary key** for the fingerprint document in Firestore (`smart_boards/{hardware_id}`) and is used for **hardware binding verification** on every subsequent heartbeat call. If a different `hardware_id` is presented later, the server rejects the request as a hardware security violation.

---

## 7. Post-Registration: Heartbeat

After registration, the SmartBoard sends periodic heartbeats:

| | |
|---|---|
| **Method** | `POST` |
| **Endpoint** | `/api/v1/device/heartbeat` |
| **Auth** | Firebase ID Token (`Authorization: Bearer <firebase_id_token>`) |
| **Interval** | Every 5 minutes |

**Request:**
```json
{
  "smart_board_id": "IASB-4208",
  "hardware_id": "sha256_of_bios_serial_or_hardware_fingerprint",
  "screen_state": "idle",
  "uptime_seconds": 3600,
  "app_version": "2.1.0",
  "system_metrics": {
    "memory_usage_mb": 2048,
    "cpu_load_percent": 23.5,
    "network_latency_ms": 45
  },
  "timestamp": "2026-05-10T10:30:00Z"
}
```

**Response (200 OK):**
```json
{
  "status": "ok",
  "server_time": "2026-05-10T10:30:00Z"
}
```

> **Security:** The server verifies that the `hardware_id` in the heartbeat matches the one stored during step 3. A mismatch returns `401 Hardware security binding violation`.

---

## 8. Registration Flow Summary

```
Admin CLI                     SmartBoard App                 Firebase Auth                   Server
    │                              │                              │                           │
    │  provision_smartboard.py      │                              │                           │
    │  ─────────────────────────►   │                              │                           │
    │  (creates Firebase user +     │                              │                           │
    │   Custom Token + Firestore)   │                              │                           │
    │                              │                              │                           │
    │        board_id + password    │   signInWithEmailAndPassword │                           │
    │            ─────────────────► │────────────────────────────►│                           │
    │                              │ ◄───────────────────────────── (ID Token)                │
    │                              │                              │                           │
    │                              │  POST /device/register/login │                           │
    │                              │  Authorization: Bearer <ID>  │                           │
    │                              │──────────────────────────────────────────────────────►  │
    │                              │   200: is_registered=false    │                           │
    │                              │◄──────────────────────────────────────────────────────  │
    │                              │    OTP sent to Admin Email    │                           │
    │                              │                              │                           │
    │   Admin reads OTP from email  │                              │                           │
    │◄─────────────────────────    │                              │                           │
    │                              │                              │                           │
    │              OTP              │   POST /device/register/verify                           │
    │            ─────────────────► │──────────────────────────────────────────────────────►  │
    │                              │   200: verification_token     │                           │
    │                              │◄──────────────────────────────────────────────────────  │
    │                              │                              │                           │
    │      Board collects specs    │                              │                           │
    │      (brand, model, storage, │                              │                           │
    │       RAM, CPU, screen, etc.)│                              │                           │
    │                              │                              │                           │
    │    specs + verification_token│   POST /device/register/complete                         │
    │            ─────────────────► │  Authorization: Bearer <ID> │                           │
    │                              │──────────────────────────────────────────────────────►  │
    │                              │   200: firebase_uid           │                           │
    │                              │         + custom_token        │                           │
    │                              │         + status=ACTIVE        │                           │
    │                              │◄──────────────────────────────────────────────────────  │
    │                              │                              │                           │
    │                              │  signInWithCustomToken        │                           │
    │                              │────────────────────────────►│                           │
    │                              │                              │                           │
    │                              │  ── Enter IDLE SCREEN ──      │                           │
    │                              │  (never returns to registration)                         │
```

---

## 9. Firestore Document Structure (Post-Registration)

After step 3 completes, the `smart_boards` collection contains two documents for the same board:

### `smart_boards/IASB-4208` (Alias — human-readable)
```json
{
  "board_id": "IASB-4208",
  "firebase_uid": "MNamNjVdqZSJTHF9IWDrX3P8wBE3",
  "custom_token": "eyJhbGciOi...",
  "fingerprint": "sha256_of_bios_serial",
  "hardware_id": "sha256_of_bios_serial",
  "classroom_id": "room_4208",
  "device_name": "SmartBoard IASB-4208",
  "status": "ACTIVE",
  "is_registered": true,
  "hardware_details": { ... },
  "registered_at": "<server_timestamp>",
  "last_seen_at": "<server_timestamp>",
  "room_name": "Hall 4208",
  "building": "Block 4",
  "department": "Computer Science",
  "capacity": 70
}
```

### `smart_boards/{hardware_id}` (Primary — fingerprint-keyed)

Same data as above, keyed by the SHA-256 fingerprint for machine-to-machine lookups.

---

## 10. Security Model

| Gate | When | What | Purpose |
|------|------|------|---------|
| **Gate 1** | Step 1 | Firebase Auth (ID + Password) | Proves the admin knows the provisioned credentials |
| **Gate 2** | Step 2 | OTP to IT Admin email | Proves an authorized IT admin is present |
| **Gate 3** | Step 3 | Verification Token (15min JWT) | Prevents replay of OTP verification |
| **Gate 4** | Step 3 | `hardware_id` uniqueness check | Prevents the same hardware being bound to multiple boards |
| **Ongoing** | Heartbeat | `hardware_id` match check | Detects hardware spoofing/tampering |

---

## 11. API Reference

| Step | Method | Endpoint | Auth | Request Body | Response |
|------|--------|----------|------|-------------|----------|
| 1 | `POST` | `/api/v1/device/register/login` | Firebase ID Token | — (identity from token) | `{is_registered, otp_required, smart_board_id, classroom_id}` |
| 2 | `POST` | `/api/v1/device/register/verify` | None | `{smart_board_id, otp}` | `{status, verification_token}` |
| 3 | `POST` | `/api/v1/device/register/complete` | Firebase ID Token | `{smart_board_id, hardware_id, verification_token, metadata}` | `{board_id, status, is_registered, firebase_uid, custom_token, classroom_id, ...}` |
| Heartbeat | `POST` | `/api/v1/device/heartbeat` | Firebase ID Token | `{smart_board_id, hardware_id, screen_state, uptime_seconds, app_version, system_metrics, timestamp}` | `{status, server_time}` |
| Time Sync | `GET` | `/api/v1/board/time` | None | — | `{status, data: {server_timestamp_ms}}` |












Here's the complete data flow with all structures:
---
1. Login Flow (Firebase Auth → Server)
Step 0: Firebase Auth (on SmartBoard hardware)
Board collects: board_id + password (entered on physical keyboard)
Email derivation: {board_id}@smartboard.intelliattend.com
                  e.g. iasb-4208@smartboard.intelliattend.com
FirebaseAuth.signInWithEmailAndPassword(
  email: "iasb-4208@smartboard.intelliattend.com",
  password: "Intelli#Board@2026"
)
→ Returns: Firebase ID Token (JWT, ~1hr expiry)
Step 1: POST /api/v1/device/register/login
Auth: Authorization: Bearer <Firebase ID Token> (from Step 0)
Request body: None (identity derived from token)
Response DeviceLoginResponse:
Field	Type	Description
is_registered	bool	false = needs registration
otp_required	bool	true if OTP sent to admin email
smart_board_id	string	Board ID (e.g. IASB-4208)
classroom_id	string/null	Bound classroom (e.g. room_4208)
otp	string/null	Only populated in ENVIRONMENT=development
Server action: Reads smart_boards/{board_id} from Firestore via get_current_board, checks is_registered. If false, generates OTP (Redis, 120s TTL) and sends to it_admin_email via Mailtrap.
---
Step 2: POST /api/v1/device/register/verify
Auth: None
Request DeviceVerifyOTPRequest:
Field	Type	Description
smart_board_id	string	Board ID
otp	string	6-digit OTP entered by IT admin on the board
Response:
Field	Type	Description
status	string	"success"
verification_token	string	Short-lived JWT (15 min, type: board_verification, signed with JWT_SECRET)
message	string	"OTP verified successfully."
Server action: Validates OTP against Redis key otp:auth:board_registration:{board_id}. On success, creates verification_token = create_access_token({"sub": board_id, "type": "board_verification"}, 15min). This token is required in Step 3.
---
Step 3: POST /api/v1/device/register/complete
Auth: Authorization: Bearer <Firebase ID Token>
Request DeviceRegisterCompleteRequest:
Field	Type	Required	Description
smart_board_id	string	Yes	Board ID (validated against token)
hardware_id	string	Yes	SHA-256 of stable hardware identifier (BIOS serial, TPM, etc.)
verification_token	string	Yes	JWT from Step 2 (must match board_id, type=board_verification, <15min old)
metadata	object	No	Comprehensive hardware specs (see below)
metadata — hardware specs (all optional but strongly recommended):
Field	Type	Example
brand	string	"MAXHUB"
model	string	"UM-75 Pro"
os_name	string	"Android"
os_version	string	"12.0"
storage_total_gb	float	128
storage_free_gb	float	82
ram_total_gb	float	8
ram_free_gb	float	3.2
cpu_model	string	"Qualcomm Snapdragon 845"
cpu_cores	int	8
cpu_arch	string	"arm64"
screen_size_inch	float	75
screen_resolution	string	"3840x2160"
touch_capable	bool	true
firmware_version	string	"v3.2.1"
app_version	string	"2.1.0"
storage_type	string	"eMMC"
motherboard_serial	string	"MB-4208-2024-A"
cpu_id	string	"QC-SD845-7A3F"
mac_address	string	"AA:BB:CC:DD:EE:FF"
network_wifi_mac	string	"AA:BB:CC:DD:EE:FF"
network_ip	string	"192.168.1.100"
disk_serial	string	"DSK-4208-001"
Response (200 OK):
Field	Type	Source	Description
board_id	string	Firestore doc	IASB-4208
smart_board_id	string	Firestore doc	IASB-4208
hardware_id	string	Request	SHA-256 hash sent in request
status	string	Server	"ACTIVE"
is_registered	bool	Server	true
firebase_uid	string	Firestore doc	Auto-generated UID (e.g. c10Ai1RuLEXbSBBISG1ZWWLlw543)
custom_token	string	Firestore doc	Firebase Custom Token (~600-942 chars)
classroom_id	string	Firestore doc	room_4208
room_name	string	Firestore doc	Hall 4208
building	string	Firestore doc	Main Block
department	string	Firestore doc	CSE-AIML-A_2025
capacity	int	Firestore doc	70
Server actions:
1. Decode & verify verification_token JWT (must match board_id + type=board_verification)
2. Check Firestore document smart_boards/{board_id} exists (was provisioned)
3. Check no other board already bound to this hardware_id
4. Atomic double-write: smart_boards/{board_id} (alias) + smart_boards/{hardware_id} (primary)
5. Store metadata as hardware_details in both documents
6. Read firebase_uid and custom_token from Firestore doc (set during provisioning)
7. Return both to the SmartBoard
---
2. Post-Registration Flow
SmartBoard action after receiving response:
// Flutter/Dart — SmartBoard enters idle screen
final AuthResult = await FirebaseAuth.instance.signInWithCustomToken(customToken);
// Board is now authenticated with Firebase as uid = firebase_uid
// Show idle/lobby screen — never returns to registration
POST /api/v1/device/heartbeat (every 5 min)
Auth: Authorization: Bearer <Firebase ID Token>
Request DeviceHeartbeatRequest:
Field	Type	Description
smart_board_id	string	Board ID
hardware_id	string	Hardware fingerprint (must match registered)
screen_state	string	"idle" / "attendance" / "pre_flight"
uptime_seconds	int	Board uptime
app_version	string	"2.1.0"
system_metrics	object	Nested: memory_usage_mb, cpu_load_percent, network_latency_ms
timestamp	datetime	Client timestamp
---
3. Provisioning (Admin CLI — run once per board)
Script: final_provision.py
Creates in Firestore smart_boards/{board_id}:
Field	Value	Source
board_id	IASB-4208	CLI arg
firebase_uid	c10Ai1RuLEXbSBBISG1ZWWLlw543	Auto-generated by Firebase Auth (never set to board_id)
status	"PENDING_DEVICE"	Server
is_registered	false	Server
classroom_id	"room_4208"	Derived from board ID
room_name	"Hall 4208"	Derived
it_admin_email	"ITadmin@mrcet.ac.in"	Config
provisioned_at	<server_timestamp>	Firestore server timestamp
setup_password_hash	bcrypt hash	Hashed setup password
hardware_id	null	Set at registration
fingerprint	null	Set at registration
capacity	60	Config
Also creates Firebase Auth user with auto-generated UID (never uid=board_id), and stores the custom_token in the Firestore doc (generated via auth.create_custom_token(firebase_uid, {"role": "smartboard"})).
---
4. Data Flow Summary
Provisioning                         Registration                       Active
───────────                          ────────────                       ──────
Admin runs                           Board boots up                     Board sends
final_provision.py                   enters board_id + password          heartbeat every 5min
                                     ────────────────                    ────────────────
Creates:                             Firebase Auth SDK                   Authorization: Bearer
  Firebase Auth user                 signInWithEmailAndPassword          <Firebase ID Token>
  (auto UID)                          → ID Token                        + screen_state, metrics
  + Custom Token                     ────────────────
  + Firestore doc                    1. POST /register/login            Server verifies token
                     ───             Authorization: Bearer <ID>         checks hardware_id match
                                     → is_registered: false              updates telemetry
Server stores in                     2. POST /register/verify
smart_boards/{board_id}:             → verification_token (15min JWT)
  firebase_uid ✓
  custom_token ✓                     3. Board collects hardware specs
                                     (OS, CPU, RAM, storage, screen,
                                      firmware, network, serials...)
                                      ────────────────
                                     4. POST /register/complete
                                     Authorization: Bearer <ID>
                                     body: smart_board_id
                                           hardware_id (SHA-256)
                                           verification_token
                                           metadata: {all specs}
                                      ────────────────
                                     Response:
                                       firebase_uid ◄── from Firestore doc
                                       custom_token ◄── from Firestore doc
                                       status: ACTIVE
                                      ────────────────
                                     5. signInWithCustomToken(custom_token)
                                     6. Enter IDLE SCREEN
The critical design point: firebase_uid + custom_token are not generated at registration time. They are pre-stored in the Firestore doc during provisioning and simply read back at Step 3. The SmartBoard uses the custom_token to authenticate with Firebase via signInWithCustomToken() — after that, it enters idle screen and never returns to registration. 
---
**Version:** 1.1  
**Date:** 2026-05-11  
**For:** SmartBoard App Team







