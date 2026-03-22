# Store & Forward Resolution Engine - Architecture Design

## 1. Executive Summary
The **Store & Forward Resolution Engine** is a high-availability module designed to handle massive, burst-heavy offline attendance synchronization from student and faculty mobile devices. It acts as a "shock absorber" to ensure that 10,000+ students reconnecting simultaneously does not overwhelm the core backend.

## 2. Component Diagram
```mermaid
graph TD
    A[Mobile Clients] -->|202 Accepted| B[Ingestion Layer]
    B -->|Immediate Write| C[Sync Queue - Firestore/Redis]
    C -->|Pull| D[Resolution Worker]
    D -->|Match Seed| E[Master DB]
    D -->|Validate Scan| E
    D -->|Orphaned?| F[Pending Resolution Collection]
    D -->|Rooted?| G[Anomaly Service]
```

## 3. Technical Strategy

### 3.1 Ingestion Layer (FastAPI)
- **Endpoints:**
    - `POST /v1/sync/faculty`: Receives `FacultySessionSyncPayload`.
    - `POST /v1/sync/student`: Receives `StudentScanSyncPayload`.
- **Latency Target:** < 200ms.
- **Idempotency:** Uses `local_session_id` and `local_scan_id` as document IDs in the ingestion queue to prevent duplicates.

### 3.2 Queuing & Persistence
- For MVP (without dedicated Redis), we will use a specialized Firestore collection `sync_ingestion_queue` as a persistent, atomic queue.
- Background tasks (FastAPI `BackgroundTasks`) will trigger the **Resolution Engine**.

### 3.3 Timeline Reconstruction (The Matcher)
- **Faculty Seed Arrival:**
    - Checks `pending_student_scans` for any students waiting for this specific `crypto_seed`.
    - Resolves and records attendance if matches found.
- **Student Scan Arrival:**
    - Looks for a matching Faculty session using `crypto_seed` and `Time-Drift Compensation`.
    - If not found, moves to `pending_student_scans` (Orphaned State).

### 3.4 Hardware Anomaly Detection (Anti-Proxy)
- If a single `hardware_id` is linked to multiple `student_id`s in a single time window, the system flags the record as `SUSPICIOUS_PROXY` in the `trust_flags`.

## 4. Implementation Plan

### Phase 1: Schemas & Data Contracts (Today)
- Implement `ResolutionSchema` with strict Pydantic models.
- Implement `OfflineSession` and `OfflineScan` models.

### Phase 2: Ingestion Logic
- Create `ResolutionRepository` for queue management.
- Implement `POST /v1/sync/*` endpoints returning 202 status.

### Phase 3: Resolution Engine (The Brain)
- Build `ResolutionService` to stitch records.
- Implement Time-Drift logic: $|Time_{Student} - Time_{Faculty}| \le 2min$.
- Implement "Orphaned Scan" retry logic (24h TTL).

### Phase 4: Security & Audit
- Implement the "Dead Letter Queue" (DLQ) for malformed payloads.
- Implement immutable `resolution_audit_log`.

## 5. JSON Payloads (Contracts)

### Faculty Payload
```json
{
  "local_session_id": "uuid",
  "faculty_id": "string",
  "class_id": "string",
  "crypto_seed": "string",
  "local_timestamp": "ISO8601"
}
```

### Student Payload
```json
{
  "local_scan_id": "uuid",
  "student_id": "string",
  "encrypted_qr_payload": "string",
  "local_timestamp": "ISO8601",
  "hardware_id": "string"
}
```
