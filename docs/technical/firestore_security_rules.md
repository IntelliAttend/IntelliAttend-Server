# 🔐 Firestore Security Rules — Hardening Guide

This document provides the recommended Firestore Security Rules to lock down sensitive collections, particularly the `sessions` collection where ephemeral TOTP secrets are stored in plain text.

---

## Critical Rules

Apply these rules in the Firebase Console → Firestore → Rules tab:

```javascript
rules_version = '2';

service cloud.firestore {
  match /databases/{database}/documents {

    // ================================================================
    // SESSIONS COLLECTION — CRITICAL LOCKDOWN
    // Session secrets are stored in plain text (ephemeral, encrypted at rest).
    // Client-side reads MUST be blocked to prevent TOTP key extraction.
    // ================================================================
    match /sessions/{sessionId} {
      // DENY all client-side reads
      allow read: if false;
      // DENY all client-side writes (only backend service account can write)
      allow write: if false;
    }

    // ================================================================
    // PENDING OFFLINE SCANS — Backend-only
    // Orphaned scans buffer — no client should access this directly
    // ================================================================
    match /pending_offline_scans/{scanId} {
      allow read, write: if false;
    }

    // ================================================================
    // SECURITY AUDIT LOG — Backend-only
    // ================================================================
    match /security_audit_log/{logId} {
      allow read, write: if false;
    }

    // ================================================================
    // STUDENT ATTENDANCE — Backend-only
    // ================================================================
    match /student_attendance/{recordId} {
      allow read, write: if false;
    }

    // ================================================================
    // ADMIN ALERTS — Backend-only
    // ================================================================
    match /admin_alerts/{alertId} {
      allow read, write: if false;
    }

    // ================================================================
    // USERS / STUDENTS — Limited client read
    // Students can read their own profile only
    // ================================================================
    match /students/{studentId} {
      allow read: if request.auth != null && request.auth.uid == studentId;
      allow write: if false;
    }

    match /users/{userId} {
      allow read: if request.auth != null && request.auth.uid == userId;
      allow write: if false;
    }

    // ================================================================
    // DEFAULT — Deny everything else
    // All other collections are backend-only via service account
    // ================================================================
    match /{document=**} {
      allow read, write: if false;
    }
  }
}
```

---

## How to Apply

1. Open the [Firebase Console](https://console.firebase.google.com/)
2. Navigate to **Firestore Database → Rules**
3. Replace the existing rules with the above
4. Click **Publish**

## Why This Matters

| Risk | Without Rules | With Rules |
|------|--------------|------------|
| TOTP Key Extraction | Student extracts API key from APK → queries `/sessions/{id}` → gets `session_secret` → generates valid TOTP codes remotely | **Blocked** — Client reads on `sessions` return permission denied |
| Attendance Tampering | Direct Firestore writes could insert fake attendance records | **Blocked** — Only the backend service account can write |
| Audit Log Tampering | Malicious actor could delete security violation logs | **Blocked** — Audit logs are read/write locked to service account |

---

**Document Owner**: Security Engineering Team  
**Last Updated**: March 2026  
**Status**: Ready to Apply
