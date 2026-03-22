# 🛡️ Device Reset & Binding Policies

This document outlines the specific security protocols and administrative workflows for handling hardware migrations and device resets within the IntelliAttend ecosystem. These policies are designed to maintain a high trust environment while providing appropriate flexibility based on user roles.

---

## 1. Role-Based Reset Workflows

To balance security and operational efficiency, IntelliAttend implements two distinct device reset strategies based on the user's role.

### A. Faculty Device Reset (Self-Service)
Faculty members are granted higher autonomy for managing their hardware identity, leveraging their registered college email as the primary anchor of trust.

*   **Policy**: Faculty can initiate and complete a device reset independently.
*   **Workflow**:
    1.  **Initiation**: Faculty member requests a device reset via the "Settings" or "Security" section of the mobile app.
    2.  **Email Verification**: The backend generates a secure, time-limited `reset_token` and sends a "Magic Link" to the faculty member's registered `@mrcet.ac.in` (or equivalent) email address.
    3.  **Confirmation**: Upon clicking the link, the existing device fingerprint is cleared from the database, and the account status is set to `ACTIVE`.
    4.  **Re-Binding**: The faculty member logs in from their new device, and the system automatically captures and binds the new SHA-256 fingerprint on the first successful login.
*   **Audit**: Every self-service reset is logged in the `SecurityAuditService` for oversight.

### B. Student Device Reset (Administrative Only)
Student device binding is a critical component of the anti-proxy-attendance mechanism. To prevent unauthorized hardware sharing, student resets require manual intervention and verification.

*   **Policy**: Students **cannot** reset their own devices. All hardware migrations must be authorized and executed by a system administrator or designated faculty member.
*   **Workflow**:
    1.  **Request**: The student must physically visit the department office or contact a system administrator to request a hardware reset (e.g., due to a new phone, repair, or app re-installation).
    2.  **Verification**: The administrator verifies the student's physical identity (e.g., college ID card) and the reason for the reset.
    3.  **Execution**: The administrator uses the **Admin Portal** to locate the student's profile and triggers the `Force Device Reset` command.
    4.  **Clearing Hash**: The system manually nullifies the `device_fingerprint` and `device_id` in the student's Firestore document and sets the status to `ACTIVE`.
    5.  **New Binding**: The student can then log in from their new device, which will be bound as the new "Trusted Device."
*   **Restriction**: The `DeviceService.request_device_reset` endpoint is restricted to users with the `admin` or `super_admin` role for student-type IDs.

---

## 2. Security Enforcement (Zero-Trust)

### Automatic Lockdown
If a user (Student or Faculty) attempts to perform a sensitive action (like starting a session or marking attendance) from an unregistered device:
1.  The system detects a **Fingerprint Mismatch**.
2.  The account is immediately flipped to **`LOCKED`** status.
3.  For **Faculty**, the account can be unlocked via the email-based Reset Protocol.
4.  For **Students**, the account remains `LOCKED` until an administrator performs a manual reset.

### SHA-256 Fingerprinting
The "Hardware Anchor" is generated on the mobile device by hashing unique identifiers:
`SHA-256("$fid|$androidId|$appInstanceKey")`
This ensures that even if a student clones their app data to another phone, the `$androidId` or hardware-backed `$fid` (Firebase Installation ID) mismatch will trigger a security violation.

---

## 3. Implementation Checklist (Technical)

- [ ] Update `DeviceService` to distinguish between `faculty` and `student` roles in the reset initiation logic.
- [ ] Implement the `AdminPortal` endpoint for manual student resets.
- [ ] Ensure `AuditService` captures the `ActorID` for all student resets (must be an Admin ID).
- [ ] Configure SMTP templates for Faculty-specific self-service reset emails.

---

**Document Owner**: Security Engineering Team  
**Last Updated**: March 2026  
**Status**: Approved Specification
