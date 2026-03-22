# 📲 Mobile Teams Sync: Unified Protocol & Required Corrections

This document provides the definitive technical specification for the Student and Faculty Mobile Teams to align with the Hardened Production Backend (v2.1).

---

## 1. The Unified Registration Flow (Singular Workflow)
Both Student and Faculty teams must use the **exact same 3-step handshake**. The server now handles role differentiation automatically based on the ID.

### Step 1: Initiate Registration
*   **Endpoint**: `POST /api/v1/auth/device-registration/initiate`
*   **Payload**: 
    ```json
    { "roll_number": "23N31A6645" }  // or "FAC01"
    ```
*   **Requirement**: Identifier must be in the **JSON Body**. (Query parameters are deprecated).
*   **Correction (Faculty)**: Use standardized IDs like `FAC01`, `FAC02`.
*   **Correction (Student)**: Migrate from `api/v1/student/...` to `api/v1/auth/...`.

### Step 2: Verify PIN
*   **Endpoint**: `POST /api/v1/auth/device-registration/verify`
*   **Payload**:
    ```json
    { "roll_number": "23N31A6645", "otp": "123456" }
    ```
*   **Method**: Manual 6-digit PIN entry. (Magic Links are removed for simplicity).

### Step 3: Complete & Bind
*   **Endpoint**: `POST /api/v1/auth/device-registration/complete`
*   **Payload (Hardened Version)**:
    ```json
    {
      "roll_number": "23N31A6645",
      "password": "user_chosen_password",
      "device_info": {
        "device_id": "android_secure_id_here",
        "device_fingerprint": "sha256_hash_here",
        "brand": "Google",
        "model": "Pixel 7",
        "api_level": 33,
        "is_rooted": false
      }
    }
    ```
*   **Correction (Server Team)**: The server now supports `api_level` and `is_rooted` in the schema.

---

## 2. Global URL Correction
*   **Base URL**: `https://api-dev.balaseetharamanjaneyulu.com/api/v1`
*   **Important**: Ensure all functional calls include the `/api/v1` prefix. 
*   *Note: `/health` is the only route that works without the prefix (used for load balancer checks).*

---

## 3. Hardware Fingerprint Recipe (Recap)
To ensure the "Identity Pinning" works, both apps must generate the fingerprint using this exact logic:
1.  **Composite String**: `$FID|$AndroidID|$AppInstanceKey`
2.  **Algorithm**: SHA-256
3.  **Format**: Lowercase Hex String.

---

## 4. Pending Tasks for Mobile Teams

### 📥 Student Team:
- [x] **Update URL**: Migrated `ApiService.kt` to `/api/v1/auth/device-registration/initiate`.
- [x] **Data Model**: Successfully integrated `api_level` and `is_rooted` into `DeviceInfo`.
- [x] **Payload Sync**: Switched to JSON Body for initiation.

### 📥 Faculty Team:
- [x] **Body Migration**: Standardized on JSON body for all requests.
- [x] **ID Standardization**: Exclusively using `FAC01`, `FAC02` pattern.
- [x] **Endpoint Sync**: Fully synchronized with `/auth/device-registration/` namespace.
- [x] **Key Consistency**: Correctly using `roll_number` in the `Complete` step.

---

## 5. Summary Matrix (Production Alignment)

| Feature | Student App | Faculty App | Status |
| :--- | :--- | :--- | :--- |
| **Step 1 Endpoint** | `/auth/device-registration/initiate` | `/auth/device-registration/initiate` | **Unified** |
| **Payload Location** | JSON Body | JSON Body | **Unified** |
| **ID Format** | `23N31A6645` | `FAC01` | **Aligned** |
| **Verification** | 6-digit OTP | 6-digit OTP | **Unified** |
| **Security** | SHA-256 Pinning | SHA-256 Pinning | **Unified** |

**FINAL VERDICT**: The communication protocol is now **LOCKED**. Both teams are 100% ready for production deployment.

---

**Document Status**: Final Production Specification  
**Server Version**: 2.1.0  
**Issue Date**: March 2026
