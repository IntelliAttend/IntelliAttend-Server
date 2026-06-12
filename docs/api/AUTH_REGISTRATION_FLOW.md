# IntelliAttend — Authentication & Registration API

> **Version:** 1.0  
> **Last Updated:** 2026-05-07  
> **Audience:** Mobile App Team & Backend Team

---

## Table of Contents

1. [Overview](#1-overview)
2. [Flow Diagram](#2-flow-diagram)
3. [Pre-requisites](#3-pre-requisites)
4. [Step 1: Firebase Sign-In (First Screen)](#4-step-1-firebase-sign-in-first-screen)
5. [Step 2: Login-or-Onboard Check](#5-step-2-login-or-onboard-check)
6. [Step 3: Registration — Initiate (Send OTP)](#6-step-3-registration--initiate-send-otp)
7. [Step 4: Registration — Verify (PIN)](#7-step-4-registration--verify-pin)
8. [Step 5: Registration — Complete (Device Bind)](#8-step-5-registration--complete-device-bind)
9. [Subsequent Logins](#9-subsequent-logins)
10. [Error Codes](#10-error-codes)
11. [Security Mechanisms](#11-security-mechanisms)
12. [Appendix: Response Contract Reference](#12-appendix-response-contract-reference)

---

## 1. Overview

The authentication system uses a **two-layer** approach:

1. **Firebase Authentication** — Identity layer. User signs in with email + password via Firebase SDK.
2. **IntelliAttend Server** — Policy layer. Validates domain, binds device, enforces security.

There are two distinct paths:

- **New user (first time):** Firebase Sign-In → Login-or-Onboard (needs_registration=true) → Register Initiate → Register Verify → Register Complete
- **Returning user:** Firebase Sign-In → Login-or-Onboard (needs_registration=false) → Dashboard
- **Direct login (legacy):** Login with email + password directly via server (bypasses Firebase)

### Client Responsibilities

| Responsibility | Owner |
|---|---|
| Firebase Sign-In UI + SDK integration | Mobile App |
| Server API calls in correct sequence | Mobile App |
| next_screen navigation decisions | Mobile App |
| X-Device-ID header on every request | Mobile App |
| Token storage and refresh | Mobile App |
| Return correct response payloads | Backend |
| Validate domain, device, PIN | Backend |
| Hardware binding enforcement | Backend |

---

## 2. Flow Diagram

```
┌─────────────────────────────────────────────────────────────────┐
│                    REGISTRATION FLOW (First Time)                │
└─────────────────────────────────────────────────────────────────┘

  Mobile App                    Firebase Auth              IntelliAttend Server
     │                              │                            │
     │  ─── 1. Sign in ──────────▶  │                            │
     │  with email + password       │                            │
     │                              │                            │
     │  ◀── Firebase ID Token ────  │                            │
     │                              │                            │
     │  ─── 2. POST /login-or-onboard ──────────────────────────▶│
     │      Authorization: Bearer <token>                        │
     │      { email, password, device_id, device_fingerprint }   │
     │                              │                            │
     │  ◀── { needs_registration: true } ─────────────────────── │
     │                              │                            │
     │  ─── 3. POST /student/register/initiate ─────────────────▶│
     │      { "email": "user@mrcet.ac.in" }                     │
     │                              │                            │
     │  ◀── { debug_otp: "823279" } ────────────────────────────  │
     │                              │                            │
     │  ─── 4. POST /student/register/verify ───────────────────▶│
     │      { "email": "user@mrcet.ac.in", "otp": "823279" }    │
     │                              │                            │
     │  ◀── { status: "success" } ──────────────────────────────  │
     │                              │                            │
     │  ─── 5. POST /student/register/complete ─────────────────▶│
     │      Authorization: Bearer <Firebase ID token>            │
     │      { email, password, device_info }                    │
     │                              │                            │
     │  ◀── { is_registered: true, next_screen: "DASHBOARD" } ──  │
     │                              │                            │
     │  ╔══════════════════════════╗                             │
     │  ║  NAVIGATE TO DASHBOARD   ║                             │
     │  ╚══════════════════════════╝                             │

┌─────────────────────────────────────────────────────────────────┐
│                    LOGIN FLOW (Returning User)                   │
└─────────────────────────────────────────────────────────────────┘

  Mobile App                    Firebase Auth              IntelliAttend Server
     │                              │                            │
     │  ─── 1. Sign in ──────────▶  │                            │
     │  with email + password       │                            │
     │                              │                            │
     │  ◀── Firebase ID Token ────  │                            │
     │                              │                            │
     │  ─── 2. POST /login-or-onboard ──────────────────────────▶│
     │      Authorization: Bearer <Firebase ID token>            │
     │      { email, password, device_id, device_fingerprint }   │
     │                              │                            │
     │  ◀── { needs_registration: false, next_screen: "DASHBOARD" } ─
     │                              │                            │
     │  ╔══════════════════════════╗                             │
     │  ║  NAVIGATE TO DASHBOARD   ║                             │
     │  ╚══════════════════════════╝                             │
```

---

## 3. Pre-requisites

### Environment

| Item | Value |
|---|---|
| Base URL (Production) | `https://intelliattend.balaseetharamanjaneyulu.com` |
| Base URL (Development) | `https://api-dev.balaseetharamanjaneyulu.com` |
| Domain Allowed | `@mrcet.ac.in` only |

### Common Headers

Every API request must include:

```json
{
  "Authorization": "Bearer <Firebase_ID_Token>",
  "X-Device-ID": "<persistent_device_identifier>",
  "Content-Type": "application/json"
}
```

### User Roles

| Role | Description |
|---|---|
| `student` | Roll number based. Email: `rollnumber@mrcet.ac.in` |
| `faculty` | Faculty ID based. Email: `facXX@mrcet.ac.in` |
| `admin` | Administrative staff |
| `super_admin` | System-wide administrator |

---

## 4. Step 1: Firebase Sign-In (First Screen)

### Mobile App Action

The user opens the app and sees the sign-in screen. The app uses **Firebase Authentication SDK** to sign in with email + password.

### Request (to Firebase, not IntelliAttend Server)

```
Firebase Auth signInWithEmailAndPassword(email, password)
```

### Success Response (from Firebase)

```json
{
  "uid": "neid7SiCnOZD7X2eDuqUEmVSUn53",
  "email": "23n31a6645@mrcet.ac.in",
  "idToken": "<Firebase_ID_Token>"
}
```

### Handling

- Store the `idToken` in memory/secure storage for subsequent API calls.
- The `idToken` is sent as `Authorization: Bearer <idToken>` to IntelliAttend Server.
- If Firebase Sign-In fails, show error to user. Do NOT proceed to Step 2.

### Error Handling

| Scenario | Action |
|---|---|
| Wrong password | Show "Invalid credentials" on sign-in screen |
| User not found | Show "Account does not exist" |
| Network error | Show retry prompt |

---

## 5. Step 2: Login-or-Onboard Check

After Firebase sign-in succeeds, the app calls `/login-or-onboard` to determine if the user needs to register their device.

### Endpoint

```
POST /api/v1/auth/login-or-onboard
```

### Request Body

```json
{
  "email": "23n31a6645@mrcet.ac.in",
  "password": "password123",
  "device_id": "UKQ1.230924.001",
  "device_fingerprint": "173fc34042484b9b0d5f5742a45fe576b1b0d7125dc842f22e16f4896158aa09"
}
```

### Success Response — Returning User (Device Already Bound)

```json
{
  "success": true,
  "needs_registration": false,
  "user": {
    "name": "Bala Seetharamanjaneyulu",
    "email": "23n31a6645@mrcet.ac.in",
    "role": "student",
    "section_id": "CSE-AIML-A_2025",
    "is_registered": true,
    "roll_number": "23N31A6645",
    "department": "CSE",
    "attendance_percentage": 84
  }
}
```

> **Mobile Action:** Navigate to **DASHBOARD** immediately.

### Success Response — New User (Device Not Registered)

```json
{
  "success": true,
  "needs_registration": true,
  "firebase_uid": "neid7SiCnOZD7X2eDuqUEmVSUn53",
  "email": "23n31a6645@mrcet.ac.in",
  "user": {
    "name": "Bala Seetharamanjaneyulu",
    "email": "23n31a6645@mrcet.ac.in",
    "role": "student",
    "is_registered": false
  }
}
```

> **Mobile Action:** Navigate to **REGISTRATION** screen. Proceed to Step 3.

### Success Response — Device Swap (Last-Login-Wins)

```json
{
  "success": true,
  "needs_registration": false,
  "device_swapped": true,
  "user": {
    "name": "Bala Seetharamanjaneyulu",
    "email": "23n31a6645@mrcet.ac.in",
    "role": "student",
    "is_registered": true,
    ...
  }
}
```

> **Mobile Action:** Navigate to **DASHBOARD**. Show a toast/banner: "Logged in from new device."

### Error Responses

| HTTP Status | error_code | Meaning | Mobile Action |
|---|---|---|---|
| 401 | — | Invalid credentials | Show "Invalid email or password" |
| 403 | ACCOUNT_LOCKED | Account locked by admin | Show "Account locked. Contact admin." |
| 403 | INVALID_DOMAIN | Non-institutional email | Show "Only @mrcet.ac.in allowed" |

---

## 6. Step 3: Registration — Initiate (Send OTP)

Triggered when `needs_registration: true` is received from Step 2.

### Endpoint

```
POST /api/v1/auth/student/register/initiate
```

### Request Body

```json
{
  "email": "23n31a6645@mrcet.ac.in"
}
```

### Success Response

```json
{
  "status": "success",
  "message": "A 6-digit PIN has been sent to 23n31a6645@mrcet.ac.in",
  "id": "23n31a6645@mrcet.ac.in",
  "debug_otp": "823279"
}
```

> **Mobile Action:** Show OTP input screen (6-digit PIN entry).  
> **Note:** `debug_otp` is available in development only.

### Error Responses

| HTTP Status | error_code | Meaning | Mobile Action |
|---|---|---|---|
| 400 | INVALID_DOMAIN | Email domain not recognized | Show "Only registered college email domains allowed" |
| 403 | REGISTRATION_COOLDOWN_ACTIVE | Device was recently changed | Show "Please wait X hours before re-registering" |

---

## 7. Step 4: Registration — Verify (PIN)

User enters the 6-digit PIN received via email.

### Endpoint

```
POST /api/v1/auth/student/register/verify
```

### Request Body

```json
{
  "email": "23n31a6645@mrcet.ac.in",
  "otp": "823279"
}
```

### Success Response

```json
{
  "status": "success",
  "message": "PIN verified.",
  "email": "23n31a6645@mrcet.ac.in"
}
```

> **Mobile Action:** Navigate to **PASSWORD SETUP** screen (user creates their password).

### Error Responses

| HTTP Status | error_code | Meaning | Mobile Action |
|---|---|---|---|
| 400 | INVALID_PIN | Wrong or expired OTP | Show "Incorrect or expired PIN. Request a new one." |

---

## 8. Step 5: Registration — Complete (Device Bind)

User sets password and device is bound to their account.

### Endpoint

```
POST /api/v1/auth/student/register/complete
```

### Headers

```json
{
  "Authorization": "Bearer <Firebase_ID_Token>",
  "Content-Type": "application/json"
}
```

### Request Body

```json
{
  "email": "23n31a6645@mrcet.ac.in",
  "password": "user_chosen_password",
  "device_info": {
    "device_id": "UKQ1.230924.001",
    "device_fingerprint": "173fc34042484b9b0d5f5742a45fe576b1b0d7125dc842f22e16f4896158aa09",
    "brand": "realme",
    "manufacturer": "realme",
    "model": "RMX3471",
    "os_version": "14",
    "biometrics_enabled": true,
    "is_rooted": false
  }
}
```

### Success Response

```json
{
  "success": true,
  "message": "Registration complete. Device successfully bound.",
  "profile": {
    "name": "Bala Seetharamanjaneyulu",
    "email": "23n31a6645@mrcet.ac.in",
    "role": "student",
    "section_id": "CSE-AIML-A_2025",
    "is_registered": true,
    "roll_number": "23N31A6645",
    "department": "CSE",
    "attendance_percentage": 84,
    "device_id": "UKQ1.230924.001",
    "device_brand": "realme",
    "device_model": "RMX3471"
  },
  "is_registered": true,
  "next_screen": "DASHBOARD",
  "display_message": "Device registered successfully. Welcome to IntelliAttend!"
}
```

> **Mobile Action:** Navigate to **DASHBOARD**. Show `display_message` as a success toast.

### Error Responses

| HTTP Status | error_code | Meaning | Mobile Action |
|---|---|---|---|
| 400 | PIN_VERIFICATION_REQUIRED | Step 4 was skipped | Go back to OTP verification |
| 400 | INVALID_HARDWARE_DATA | Missing device_id or fingerprint | Check device permissions |
| 401 | INVALID_FIREBASE_TOKEN | Firebase token expired | Re-authenticate with Firebase |
| 403 | TOKEN_EMAIL_MISMATCH | Token email != registration email | Contact support |
| 403 | ROOTED_DEVICE_REJECTED | Device is rooted/jailbroken | Show "Cannot use on rooted devices" |
| 403 | DEVICE_ALREADY_BOUND | Device used by another account | Show "This device is already registered to another account (fac09@mrcet.ac.in)" |
| 403 | REGISTRATION_COOLDOWN_ACTIVE | Too soon to re-register | Show wait time |

### Faculty Registration

Faculty follow the same 3-step flow but with different endpoints:

| Step | Student Endpoint | Faculty Endpoint |
|---|---|---|
| Initiate | `POST /auth/student/register/initiate` | `POST /auth/faculty/register/initiate` |
| Verify | `POST /auth/student/register/verify` | `POST /auth/faculty/register/verify` |
| Complete | `POST /auth/student/register/complete` | `POST /auth/faculty/register/complete` |

Request/response bodies are **identical** except the role context differs.

---

## 9. Subsequent Logins

After registration, the user's subsequent logins are simplified:

### Flow

```
1. Firebase Sign-In (email + password)
2. POST /api/v1/auth/login-or-onboard
   → { needs_registration: false }
   → Navigate to DASHBOARD
```

The `/login-or-onboard` endpoint also enforces:

- **Hardware Binding:** If the device_id/fingerprint don't match the registered device, the server triggers **Last-Login-Wins** — the old session is revoked and the new device takes over.
- **Account Status:** Blocked accounts receive 403.

### Last-Login-Wins (Device Swap)

When a user logs in from a different device:

```json
{
  "success": true,
  "needs_registration": false,
  "device_swapped": true,
  "user": { ... }
}
```

- Old device's session is immediately revoked.
- New device is bound to the account.
- Attendance may be locked for a cooldown period (48h by default).

---

## 10. Error Codes

### Complete Error Code Reference

| error_code | HTTP Status | Description |
|---|---|---|
| `INVALID_DOMAIN` | 403 | Email domain not in allowed list |
| `ACCOUNT_LOCKED` | 403 | Account suspended by admin |
| `USER_NOT_ONBOARDED` | 403 | No profile found in system |
| `REGISTRATION_REQUIRED` | 403 | Profile exists but not registered |
| `REGISTRATION_COOLDOWN_ACTIVE` | 403 | Device re-registration cooldown active |
| `INVALID_PIN` | 400 | Wrong or expired OTP |
| `PIN_VERIFICATION_REQUIRED` | 400 | OTP not verified before complete |
| `INVALID_HARDWARE_DATA` | 400 | Device info missing/invalid |
| `ROOTED_DEVICE_REJECTED` | 403 | Rooted/jailbroken device blocked |
| `DEVICE_ALREADY_BOUND` | 403 | Device registered to another account |
| `TOKEN_EMAIL_MISMATCH` | 403 | Firebase token email != request email |
| `INVALID_FIREBASE_TOKEN` | 401 | Firebase token expired/invalid |
| `DEVICE_INFO_REQUIRED` | 400 | Device identification missing |
| `INSUFFICIENT_PERMISSIONS` | 403 | Role not authorized for endpoint |
| `ACCOUNT_SUSPENDED` | 403 | Account blocked |

### Standard Error Response Format

```json
{
  "detail": {
    "error_code": "DEVICE_ALREADY_BOUND",
    "message": "This device is already registered to another account (fac09@mrcet.ac.in). Each device can only be bound to one account.",
    "bound_to": "fac09@mrcet.ac.in"
  }
}
```

The mobile app should:
1. Read `detail.error_code` to identify the error type programmatically.
2. Display `detail.message` to the user as-is.

---

## 11. Security Mechanisms

### 11.1 Duplicate Device Binding

Each device can only be bound to **one** account. If device `X` is already registered to `userA@mrcet.ac.in`, another user cannot register with device `X`.

- **Enforcement:** Server-side query in `complete_registration()`.
- **Response:** `403 DEVICE_ALREADY_BOUND` with `bound_to` field.

### 11.2 Hardware Binding (Zero-Trust)

Every API request must include `X-Device-ID` header matching the registered device.

- **Enforcement:** `get_current_user()` middleware checks every request.
- **Violation:** 401 with `HARDWARE_MISMATCH`.

### 11.3 Last-Login-Wins

Logging in from a new device automatically revokes the old device's session.

- **Mechanism:** Redis kill switch (`revoked_user:{uid}`) with TTL.
- **Old device:** Gets 401 on next request → shows "Session terminated" screen.

### 11.4 Rooted/Jailbroken Device Detection

Registration is blocked if `is_rooted: true` is sent in device_info.

- **Enforcement:** Server-side check in `complete_registration()`.
- **Response:** `403 ROOTED_DEVICE_REJECTED`.

### 11.5 Institutional Domain Enforcement

Only `@mrcet.ac.in` email addresses are allowed.

- **Enforcement:** Firebase login and registration initiation.
- **Response:** `403 INVALID_DOMAIN`.

### 11.6 OTP Expiry

OTP expires after 10 minutes. Each OTP can be used only once.

---

## 12. Appendix: Response Contract Reference

### All Response Fields

| Field | Type | Present In | Description |
|---|---|---|---|
| `success` | boolean | All | Operation result |
| `message` | string | register/complete, logout | Human-readable status |
| `display_message` | string | register/complete, logout | User-facing message for toast/alert |
| `next_screen` | string | register/complete, logout | Navigation target |
| `action_required` | string | logout | Client action needed |
| `needs_registration` | boolean | login-or-onboard | Whether device registration needed |
| `device_swapped` | boolean | login-or-onboard | Device changed since last login |
| `is_registered` | boolean | register/complete | Registration status |
| `profile` | object | register/complete | Full user profile |
| `user` | object | login-or-onboard | User profile data |
| `access_token` | string | login | JWT access token |
| `refresh_token` | string | login | JWT refresh token |
| `token_type` | string | login | Always "bearer" |
| `expires_in` | int | login | Token TTL in seconds |
| `debug_otp` | string | register/initiate | OTP value (dev only) |
| `firebase_uid` | string | login-or-onboard | Firebase Auth UID |
| `email` | string | login-or-onboard, verify | User email |
| `id` | string | register/initiate | Normalized user ID |

### next_screen Values

| Value | Meaning |
|---|---|
| `LOGIN` | Go to Firebase sign-in screen |
| `REGISTRATION` | Go to OTP registration flow |
| `DASHBOARD` | Go to main dashboard |
| `SESSION_EXPIRED` | Go to login with session expired message |

### action_required Values

| Value | Meaning |
|---|---|
| `CLEAR_SESSION` | Clear local token/session data |
| `CLEAR_SESSION_AND_RELOGIN` | Clear session and re-authenticate |
