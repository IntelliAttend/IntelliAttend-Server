
# SmartBoard App: Technical Implementation Guide (Direct Firebase Auth)

This guide provides the frontend/hardware team with the requirements to integrate the **Accountable Device Architecture** using native **Firebase Authentication**.

---

## 1. Authentication Strategy
The SmartBoard app must use the **Firebase Client SDK** to handle identity. 

- **Method:** `Firebase.auth().signInWithEmailAndPassword(email, password)`
- **Email Format:** `{board_id}@smartboard.intelliattend.com` (lowercase)
- **Example:** `iasb-4208@smartboard.intelliattend.com`

---

## 2. The Ignition Workflow

### Step 1: Firebase Login (UI: Setup Form)
- **UI:** Inputs for `Board ID` and `Password`.
- **Logic:** App calls `signInWithEmailAndPassword`.
- **Result:** You get a **Firebase ID Token**.

### Step 2: Check Status (Background)
- **API Call:** `GET /api/v1/device/registration-status`
- **Headers:** `Authorization: Bearer <Firebase_ID_Token>`
- **Response:**
  ```json
  {
    "is_registered": false,
    "otp_required": true,
    "smart_board_id": "IASB-4208",
    "classroom_id": "room_4208"
  }
  ```
- **Logic:** If `is_registered` is `false`, the backend has automatically triggered an OTP to the IT Admin's email. Show the **OTP Entry Screen**.

### Step 3: Verify Admin OTP (UI: PIN Input)
- **API Call:** `POST /api/v1/device/register/verify`
- **Payload:** `{ "smart_board_id": "IASB-4208", "otp": "..." }`
- **Response:** Returns a `verification_token`.

### Step 4: Final Binding (UI: "Activating...")
- **Logic:** Capture physical `hardware_id` (BIOS/Fingerprint).
- **API Call:** `POST /api/v1/device/register/complete`
- **Headers:** `Authorization: Bearer <Firebase_ID_Token>`
- **Payload:** 
  ```json
  {
    "smart_board_id": "IASB-4208",
    "hardware_id": "...",
    "verification_token": "..."
  }
  ```
- **Success:** Board is now `ACTIVE`.

---

## 3. Ongoing Requirements

### Hardware Integrity (`X-Device-ID`)
For **every** subsequent call (Heartbeat, Sync), you must include:
`X-Device-ID: <The_Bound_Hardware_ID>`

### The Heartbeat
Run every 5 minutes: `POST /api/v1/device/heartbeat`.

### NTP Clock Sync (Critical)
The TOTP QR engine requires the board's clock to be within ±15s of Titan's server clock.
- **Requirement:** NTP sync enabled on boot + periodic sync every 60 minutes
- **Failure mode:** Clock drift >15s causes all valid QR codes to be rejected at Gate 1 (cryptographic time window check)
- **Android:** `SystemClock.setCurrentTimeMillis()` via `android.permission.SET_TIME` or NTP client
- **Flutter:** Use `ntp` package or `linux_clock` plugin for native NTP

---

## 5. Session Lifecycle (After Registration)

Once registered, the board enters an idle loop waiting for the next class:

### Phase A: Preflight (T-3)
Every heartbeat, the board computes the deterministic session ID for the upcoming slot:
- **Algorithm:** `SHA256(slot_id + today_date)[:20]` — matches Titan's `generate_deterministic_session_id()` in `app/core/session_id.py`
- The board displays: `"Physics 101 - Waiting for Professor"`

### Phase B: Ignition (T-0) — OTP Entry
The professor types a 6-digit OTP on the board's touchscreen:
- **API:** board sends session_secret request to Titan (already authenticated via Firebase ID Token)
- **Response:** Titan returns the `session_secret` directly into the board's RAM
- **Security:** The secret is never persisted to disk — only held in volatile memory

### Phase C: Active Session — TOTP QR Generation
The board generates QR codes locally using the session_secret:

```dart
// Every 5 seconds (visual refresh every 1s)
final now = DateTime.now().millisecondsSinceEpoch;
final timestamp = (now / 1000).floor();
final payload = '$timestamp|${HMAC-SHA256(secret, str(timestamp))}';
```

The QR payload is: `1715318400|a8f5b9c2d3e4...` (Unix seconds + HMAC).

See `docs/TOTP_QR_GENERATION.md` for the full TOTP engine spec.

### Phase D: Session End
One of three triggers ends the session:
1. **Auto-complete:** All students marked present (SCARD hits expected_count)
2. **TTL expiry:** Redis auto-evicts session_secret at scheduled end + 15min
3. **Faculty manual end:** Professor hits "End Session" in their app

The board's Firestore listener detects `status: "ENDED"` on the ActiveSessions document, clears its RAM, and returns to Phase A.

---

## 6. Summary Table
| Step | Phase | Task | Backend/Service |
| :--- | :--- | :--- | :--- |
| **1** | Setup | Auth (Firebase Email/Password) | **Firebase Auth Service** |
| **2** | Setup | Check Registration Status | `GET /api/v1/device/registration-status` |
| **3** | Setup | Verify Admin OTP | `POST /api/v1/device/register/verify` |
| **4** | Setup | Bind Hardware ID | `POST /api/v1/device/register/complete` |
| **5** | Daily | Heartbeat (every 5 min) | `POST /api/v1/device/heartbeat` |
| **6** | Preflight | Compute deterministic session ID | Local hash (no API) |
| **7** | Ignition | Faculty enters OTP → board receives session_secret | `POST /api/v1/board/verify` |
| **8** | Active | TOTP QR generation (every 5s) | Local compute — see `TOTP_QR_GENERATION.md` |
| **9** | End | Firestore listener detects `status: ENDED` → clear RAM | Firestore `on_snapshot` |
