# 🛡️ Technical Specification: Zero-Trust Device Binding (PHR)

## Overview
The Physical Hardware Registration (PHR) system is the primary security gate for the IntelliAttend ecosystem. It ensures a 1-to-1 cryptographic binding between a Student Identity and their physical Android hardware using SHA-256 fingerprints.

---

## 1. Device Lifecycle States

| State | Logic | System Behavior |
| :--- | :--- | :--- |
| **`ACTIVE`** | Fingerprint matches stored hash. | Full access to QR scanning and attendance marking. |
| **`LOCKED`** | Fingerprint mismatch detected. | **Automatic Lockdown:** Account is suspended. All subsequent scans are rejected with `403 Forbidden` (`ACCOUNT_LOCKED`). |
| **`PENDING_RESET`** | Student requested a hardware change. | Identity verification window. Waiting for email confirmation to clear the old binding. |

---

## 2. Automated Security Mechanisms

### A. The "Handshake" (First Login)
- If a student has no registered fingerprint, the system captures the incoming SHA-256 hash from the Mobile App.
- The account is instantly "Wired" to this hardware ID.

### B. The "Violation" (Proxy Detection)
- If an `AttendanceSubmission` arrives with a different fingerprint than the registered one:
    1. The request is rejected immediately.
    2. The backend flips `account_status` to `LOCKED`.
    3. A security log is generated for Administrator review.

### C. The "Reset Protocol" (Hardware Migration)
When a student upgrades their phone or re-installs the app:
1. **Request:** `DeviceService.request_device_reset` generates a secure `reset_token`.
2. **Identity Verification:** The status is set to `PENDING_RESET`.
3. **Execution:** Upon token confirmation, the `device_fingerprint` and `device_id` are nullified, and status returns to `ACTIVE`.
4. **Re-Binding:** The next scan captures the new phone's fingerprint automatically.

---

## 3. Database Schema (v2.1 Alignment)

| Field | Type | Description |
| :--- | :--- | :--- |
| `device_fingerprint` | `String (SHA-256)` | The immutable hardware anchor. |
| `account_status` | `Enum` | `ACTIVE`, `LOCKED`, `PENDING_RESET`. |
| `device_reset_token` | `String` | Secure token for Magic Link verification. |
| `pending_reset_flag` | `Boolean` | Internal flag for reset workflows. |
| `last_reset_at` | `Timestamp` | Audit trail for hardware changes. |

---

## 🚀 Future Refinements & Add-ons (Planned)
- **Biometric Enclave Verification:** Integrating with the phone's Secure Element to ensure the fingerprint hasn't been tampered with at the OS level.
- **Root/Bootloader Detection:** Integrating Google Play Integrity verdicts directly into the `LOCKED` state logic.
- **Admin Dashboard:** A UI for Professors/Admins to manually unlock accounts in case of genuine hardware failures.

**Verification Status:** All mechanisms verified via `backend/scripts/simulate_security_lifecycle.py`.
