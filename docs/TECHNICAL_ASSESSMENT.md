# 🛡️ IntelliAttend: Backend Technical Assessment

This document outlines the professional evaluation of the IntelliAttend backend architecture, highlighting engineering strengths, critical vulnerabilities, and security advisories.

---

## 🟢 The "Green Flags" (Solid Engineering Choices)
*These architectural decisions are robust and provide a high-performance foundation for the system.*

### 1. The Thundering Herd (FastAPI + Firestore)
By relying on Google Cloud Firestore's elastic scaling (10,000 writes/sec) and FastAPI's native async capabilities, the system avoids the massive overhead of managing complex Redis or Kafka clusters. For a university-scale application, this provides the perfect balance of high performance and low maintenance.

### 2. Idempotency (Composite Keys & 409s)
The use of atomic transactions wrapped around a `(student_id, session_id)` composite key is a bulletproof method for preventing duplicate data. Returning a `403 Conflict` (or `409`) so the mobile app knows to silently drop the retry is excellent state management.

### 3. Time-Drift (Sliding Window)
The implementation of a 3-slot sliding window in the `TOTPValidator` and a 60-second offline grace period demonstrates a high level of professional foresight. Recognizing that mobile device clocks are imperfect and building "shock absorbers" prevents significant numbers of false negatives.

---

## 🔴 The "Red Flag" (Critical Priority Fix)
### Orphaned Scans (The 404 Error Vulnerability)
This is the single biggest vulnerability in the current codebase, and it compromises the "Store & Forward" offline promise.

*   **The Scenario**: A faculty member finishes an offline class. The students walk out and their modern phones instantly connect to hallway Wi-Fi, pushing scans to the server. If the faculty member's phone (perhaps an older device) takes 45 seconds longer to connect, the server receives the student scans first.
*   **The Result**: Because the faculty session "seed" hasn't arrived yet, the server returns a `404 Not Found` or `400 Session Inactive`. The students' apps discard the payload, and they are marked absent permanently.
*   **The Fix**: The backend must be updated to accept these payloads and write them to a temporary `pending_offline_scans` collection in Firestore. A background worker or Firestore Trigger must then reconcile these scans once the matching faculty session arrives (within a 24-hour window).

---

## 🟡 The "Yellow Flag" (Security Advisory)
### Cryptographic Key Storage
Storing the 16-byte `session_secret` in plain text inside Firestore is an acceptable risk only because these keys are ephemeral and Firestore encrypts data at rest.

*   **Action Item**: **IAM Lockdown**. It is critical to ensure that Firestore Security Rules are locked down tight. If a student extracts the API keys from the mobile app, they must be strictly prevented from querying the `sessions` collection to scrape plain-text keys while a class is live.

---

**Assessor**: Technical Lead / Project Reviewer  
**Date**: March 2026  
**Status**: Critical Fix Required (Orphaned Scans)
