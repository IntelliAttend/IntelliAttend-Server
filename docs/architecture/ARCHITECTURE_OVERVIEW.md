# IntelliAttend Architecture Overview

> **State vs Compute Separation** — Firebase manages real-time state; the Python server handles cryptographic compute, trust evaluation, and write authority.

---

## 1. System Context (C4 Level 1)

```mermaid
C4Context
  title System Context — IntelliAttend

  Person(faculty, "Faculty Member", "Instructor who starts sessions, monitors attendance via mobile app")
  Person(student, "Student", "Attends class, scans QR to mark attendance")
  Person(admin, "College Admin", "Manages users, infrastructure, reports")
  Person(superadmin, "Super Admin", "Platform-level configuration across colleges")

  System_Boundary(intelliattend, "IntelliAttend System") {
    System(backend, "IntelliAttend API", "FastAPI backend — trust engine, session mgmt, auth")
    SystemDb(firestore, "Cloud Firestore", "Real-time state & primary data store")
    SystemDb(redis, "Redis Cache", "Session seeds, L1 cache, Pub/Sub backplane")
    System(firebase, "Firebase Auth", "Identity provider — ID tokens, FCM push")
  }

  System_Ext(smartboard, "SmartBoard", "Classroom projector — displays rotating QR, attendance grid")
  System_Ext(email, "SMTP / Email", "OTP delivery, notifications")
  System_Ext(gplay, "Google Play Integrity", "Android device attestation")
  System_Ext(grafana, "Grafana + Loki", "Observability stack — logs, metrics, dashboards")

  Rel(faculty, backend, "REST API", "HTTPS")
  Rel(faculty, firebase, "Firebase Auth SDK", "HTTPS")
  Rel(student, backend, "REST API", "HTTPS")
  Rel(student, smartboard, "QR scan", "Camera")
  Rel(admin, backend, "REST API", "HTTPS")
  Rel(superadmin, backend, "REST API", "HTTPS")

  Rel(backend, firestore, "Read/Write", "Firebase Admin SDK")
  Rel(backend, redis, "Read/Write/Pub/Sub", "TCP")
  Rel(backend, firebase, "Verify ID tokens, FCM", "Firebase Admin SDK")
  Rel(backend, email, "Send OTP", "SMTP")
  Rel(backend, gplay, "Verify integrity token", "HTTPS")
  Rel(backend, grafana, "Push logs & metrics", "TCP")
  Rel(smartboard, backend, "WebSocket + REST", "WSS / HTTPS")
```

---

## 2. Container Diagram (C4 Level 2)

```mermaid
C4Container
  title Container Diagram — IntelliAttend Backend

  Person(faculty, "Faculty App", "Flutter mobile")
  Person(student, "Student App", "Flutter mobile")
  Person(admin, "Admin Panel", "React web")

  System_Boundary(backend, "Docker Host") {
    Container(uvicorn, "FastAPI Server", "Python 3.11, Uvicorn", "REST API + WebSocket endpoints, trust engine, auth")
    ContainerDb(redis_cache, "Redis Cache", "Redis 7", "Session seeds, L1 timetable cache, idempotency, commit queue")
  }

  System_Boundary(obs, "Observability Stack") {
    Container(loki, "Loki", "Grafana Loki", "Log aggregation")
    Container(promtail, "Promtail", "Grafana Promtail", "Docker log collector")
    Container(grafana, "Grafana", "Grafana 11", "Dashboards & alerts")
    Container(glitchtip, "GlitchTip", "Open-source Sentry", "Error tracking")
  }

  SystemDb(firestore, "Cloud Firestore", "Google Cloud", "Primary data store, real-time state sync")
  System(firebase_auth, "Firebase Auth", "Google Cloud", "Identity provider")
  System_Ext(smartboard, "SmartBoard UI", "Flutter Web", "WebSocket + REST client")
  System_Ext(email_svc, "SMTP Server", "", "OTP emails")
  System_Ext(integrity, "Google Play Integrity", "", "Android attestation")

  Rel(faculty, uvicorn, "REST API (Dio)", "HTTPS")
  Rel(faculty, firebase_auth, "Firebase Auth SDK", "HTTPS")
  Rel(student, uvicorn, "REST API (Dio)", "HTTPS")
  Rel(admin, uvicorn, "REST API (Axios)", "HTTPS")

  Rel(smartboard, uvicorn, "WebSocket / REST", "WSS / HTTPS")

  Rel(uvicorn, firestore, "Admin SDK", "gRPC/HTTPS")
  Rel(uvicorn, redis_cache, "Session data, queue", "TCP")
  Rel(uvicorn, firebase_auth, "Token verification", "Admin SDK")
  Rel(uvicorn, email_svc, "OTP", "SMTP")
  Rel(uvicorn, integrity, "Token verification", "HTTPS")
  Rel(uvicorn, glitchtip, "Error reports", "HTTPS")

  Rel(uvicorn, promtail, "stdout logs", "Docker driver")
  Rel(promtail, loki, "Push", "gRPC")
  Rel(loki, grafana, "Query", "HTTPS")
```

---

## 3. Layered Component Architecture

```mermaid
graph TB
  subgraph "API Layer (api/v1)"
    A[auth.py] & B[session.py] & C[attendance_controller.py] & D[faculty.py] & E[student.py] & F[board.py]
    G[websocket.py] & H[board_websocket.py] & I[admin.py] & J[super_admin.py] & K[sync.py]
    L[schedule.py] & M[analytics.py] & N[validation_log.py] & O[infrastructure_provisioning.py]
    P[student_device.py] & Q[admin_device.py]
  end

  subgraph "API Layer v2 (api/v2)"
    V2[attendance.py - Unified Scan]
  end

  subgraph "Modules"
    MOD1[gatepass]
    MOD2[attendance/resolution]
  end

  subgraph "Service Layer"
    S1[auth/] & S2[attendance/] & S3[academic/] & S4[board/]
    S5[infra/] & S6[monitoring/] & S7[system/] & S8[security/]
  end

  subgraph "Repository Layer"
    R1[attendance_repository.py] & R2[session_repository.py]
    R3[student_repository.py] & R4[faculty_repository.py]
    R5[board_repository.py] & R6[admin_repository.py]
  end

  subgraph "Core Layer"
    C1[config.py] & C2[redis.py] & C3[firebase.py]
    C4[security.py] & C5[limiter.py] & C6[observability/]
    C7[errors.py]
  end

  subgraph "External"
    E1[Cloud Firestore] & E2[Redis] & E3[Firebase Auth]
  end

  API --> Service
  V2 --> Service
  MOD1 --> Service
  MOD2 --> Service
  Service --> Repository
  Service --> Core
  Repository --> Core
  Core --> External

  style S1 fill:#e1f5fe
  style S2 fill:#e1f5fe
  style S3 fill:#e1f5fe
  style S4 fill:#e1f5fe
  style S5 fill:#e1f5fe
  style S6 fill:#e1f5fe
  style S7 fill:#e1f5fe
  style S8 fill:#e1f5fe
```

---

## 4. Authentication Architecture

```mermaid
graph TD
  Start((App Launch)) --> AuthCheck{Has Firebase session?}

  AuthCheck -->|No| LoginScreen[Login Screen]
  AuthCheck -->|Yes| TokenCheck{Cached ID token valid?}

  LoginScreen -->|Email/Password| FirebaseAuth[Firebase Auth SDK]
  LoginScreen -->|Google SSO| FirebaseAuth

  FirebaseAuth -->|ID Token| ServerLogin[POST /api/v1/auth/firebase-login]
  ServerLogin -->|Verify ID token| FirebaseAdmin[Firebase Admin SDK]
  ServerLogin -->|Issue JWT| ServerJWT[IntelliAttend JWT]
  ServerLogin -->|Return| UserSession[User Session]

  TokenCheck -->|Valid < 1hr| UseToken[Use cached token]
  TokenCheck -->|Expired| ForceRefresh[getIdToken(true)]
  ForceRefresh --> UseToken

  subgraph "3-Step Registration"
    R1[Initiate] -->|Email OTP| R2[Verify]
    R2 -->|OTP code| R3[Complete]
    R3 -->|Create profile| Firestore[Firestore User Doc]
  end

  subgraph "Role-Based Access"
    RBAC[role_checker dependency]
    RBAC -->|student| StudentRoutes
    RBAC -->|faculty| FacultyRoutes
    RBAC -->|admin| AdminRoutes
    RBAC -->|super_admin| SuperAdminRoutes
  end
```

---

## 5. Attendance Submission Flow

```mermaid
sequenceDiagram
  participant S as Student App
  participant BE as FastAPI Backend
  participant R as Redis
  participant FS as Firestore
  participant W as WebSocket Manager
  participant SB as SmartBoard

  Note over S,SB: Live Session Active — QR on projector

  S->>SB: Scan QR (camera)
  S->>S: Collect GPS, Wi-Fi BSSID, device fingerprint
  S->>S: Bundle trust packet

  S->>BE: POST /api/v2/attendance/scan

  BE->>BE: Capture ingress_timestamp (microsecond precision)
  BE->>R: GET session_secret + hardware_id
  BE->>BE: Gate 0 — ECDSA signature verify (inline key)
  BE->>BE: Gate 1 — HMAC-SHA256 TOTP (3-slot sliding window)

  alt Gate 0 or 1 fails
    BE-->>S: 200 {"status": "rejected", "flags": ["HMAC_MISMATCH"]}
  end

  BE->>R: GET device_fingerprint
  BE->>BE: Gate 2 — device binding match

  BE->>R: GET classroom geofence
  BE->>BE: Gate 3 — GPS proximity + accuracy

  alt Gate 2 or 3 fails
    BE-->>S: 200 {"status": "rejected", "flags": [...]}
  end

  BE->>BE: Accept — trust_score calculated
  BE->>FS: Write attendance record (student_attendance/{id})
  BE->>FS: Update ActiveSessions/{id}/attendees/{student}
  BE->>R: Cache idempotency key

  BE->>W: broadcast_to_room("session_{id}", payload)

  W->>SB: WebSocket push — seat turns green
  FS-->>S: Firestore listener — counter ticks + status updates

  BE-->>S: 200 {"status": "present", "trust_score": 95}
```

---

## 6. Trust Engine — 4-Gate Decision Flow

```mermaid
graph TD
  Start((QR Scan Received)) --> Gate0{Gate 0: ECDSA}
  Gate0 -->|Valid| Gate1
  Gate0 -->|No key| Gate1
  Gate0 -->|Invalid| Reject[SIGNATURE_MISMATCH → Rejected]

  Gate1{Gate 1: TOTP}
  Gate1 -->|HMAC match + within window| Gate2
  Gate1 -->|Stale > 10s| Reject2[TOTP_EXPIRED → Rejected]
  Gate1 -->|HMAC mismatch| Reject3[INVALID_TOKEN → Rejected]

  Gate2{Gate 2: Device Binding}
  Gate2 -->|Fingerprint matches| Gate3
  Gate2 -->|No device registered| WeakPass[Partial pass - lower score]
  Gate2 -->|Fingerprint differs| Reject4[DEVICE_MISMATCH → Rejected]

  Gate3{Gate 3: Geofence}
  Gate3 -->|GPS within radius| Accept[PRESENT]
  Gate3 -->|GPS outside radius + Wi-Fi match| WeakPass2[Partial pass]
  Gate3 -->|GPS outside + no Wi-Fi| Reject5[LOCATION_MISMATCH → Rejected]

  Accept -->|Score ≥ 75| MarkPresent[PRESENT with trust_score]
  WeakPass -->|Score 50-74| PendingAudit[PENDING_AUDIT]
  WeakPass2 -->|Score 50-74| PendingAudit

  PendingAudit -->|Audit approves| MarkPresent
  PendingAudit -->|Audit rejects| Reject6[ABSENT]

  style MarkPresent fill:#4caf50,color:#fff
  style Reject fill:#f44336,color:#fff
  style Reject2 fill:#f44336,color:#fff
  style Reject3 fill:#f44336,color:#fff
  style Reject4 fill:#f44336,color:#fff
  style Reject5 fill:#f44336,color:#fff
  style Reject6 fill:#f44336,color:#fff
  style PendingAudit fill:#ff9800,color:#fff
```

---

## 7. Session Lifecycle

```mermaid
stateDiagram-v2
  [*] --> UPCOMING: Timetable slot created

  UPCOMING --> STARTABLE: Within 10min of start time
  STARTABLE --> LIVE: Faculty taps "Start Session"

  LIVE --> COMPLETED: Faculty taps "End" or janitor timeout
  LIVE --> COMPLETED: Slot end + 15min auto-close

  UPCOMING --> MISSED: Slot end passed, no session started

  COMPLETED --> [*]
  MISSED --> [*]

  state LIVE {
    [*] --> QR_Rotating: SmartBoard bound
    QR_Rotating --> StudentScanning: QR displayed
    StudentScanning --> QR_Rotating: Next rotation (5s)
    StudentScanning --> AttendanceMarked: Trust Engine approves
    AttendanceMarked --> QR_Rotating
  }
```

### Session Lifecycle — Detailed Sequence

```mermaid
sequenceDiagram
  participant F as Faculty App
  participant BE as Backend
  participant R as Redis
  participant FS as Firestore
  participant SB as SmartBoard
  participant S as Student App

  Note over F,S: Phase A — Session Creation
  F->>BE: POST /api/v1/faculty/start_session
  BE->>BE: Generate session_secret, OTP
  BE->>R: SET session:{id} → {secret, coords, hw_id} (TTL: slot duration)
  BE->>FS: Create session doc (status: ACTIVE)
  BE->>FS: Create ActiveSessions/{id} (live sync doc)
  BE-->>F: {otp, session_id}

  Note over F,S: Phase B — SmartBoard Binding
  F->>SB: Enter OTP on board UI
  SB->>BE: POST /api/v1/board/session/initiate
  BE->>BE: Verify OTP, bind room_hardware_id
  BE-->>SB: session_secret + room metadata
  SB->>SB: Start TOTP QR generation (HMAC-SHA256, 5s rotation)
  SB->>BE: WS /ws/board → join room session_{id}
  BE->>R: SUBSCRIBE ws:room:session_{id}

  Note over F,S: Phase C — Student Scanning
  S->>SB: Camera scan QR
  S->>BE: POST /api/v2/attendance/scan (trust packet)
  BE->>BE: 4-Gate Trust Engine
  BE->>FS: Write attendance record
  BE->>FS: Update ActiveSessions/{id}/attendees/{student}
  BE->>R: PUBLISH ws:room:session_{id} → student marked
  R-->>SB: WebSocket push → UI update
  FS-->>F: Firestore listener → live counter increment
  FS-->>S: Firestore listener → status update

  Note over F,S: Phase D — Session End
  F->>BE: POST /api/v1/faculty/end_session
  BE->>BE: SessionJanitor checks
  BE->>FS: session.status → COMPLETED
  BE->>FS: DELETE ActiveSessions/{id}
  BE->>R: DEL session:{id}
  BE->>R: PUBLISH ws:room:session_{id} → SESSION_CLOSED
```

---

## 8. Deployment Architecture

```mermaid
graph TB
  subgraph "Cloudflare"
    DNS[DNS: intelliattend.balaseetharamanjaneyulu.com]
    TUNNEL[Cloudflare Tunnel]
    CF_CACHE[Cache Rules / Argo / HTTP3]
  end

  subgraph "Linux Server (On-Prem)"
    subgraph "Docker Compose — Production"
      direction TB
      BACKEND[FastAPI<br/>uvicorn --workers 4]
      REDIS[Redis 7<br/>Session cache, Queue, Pub/Sub]
      GLITCHTIP[GlitchTip<br/>Error Tracking]
      G_POSTGRES[Postgres<br/>GlitchTip DB]
      G_REDIS[Redis<br/>GlitchTip cache]
      LOKI[Loki<br/>Log aggregation]
      PROMTAIL[Promtail<br/>Log collector]
      GRAFANA[Grafana<br/>Dashboards & Alerts]
    end
  end

  subgraph "Google Cloud"
    FIRESTORE[Cloud Firestore<br/>Primary data store]
    FIREBASE_AUTH[Firebase Auth<br/>Identity provider]
    FCM[FCM<br/>Push notifications]
  end

  subgraph "External Services"
    SMTP[SMTP Provider<br/>OTP emails]
    GPLAY[Google Play Integrity<br/>Android attestation]
  end

  Client[Faculty App / Student App / Admin Panel] -->|HTTPS| DNS
  DNS -->|Proxy| TUNNEL
  TUNNEL -->|localhost:8000| BACKEND
  SmartBoardUI[SmartBoard UI] -->|WSS| TUNNEL
  TUNNEL -->|localhost:8000| BACKEND

  BACKEND -->|Admin SDK| FIRESTORE
  BACKEND -->|Admin SDK| FIREBASE_AUTH
  BACKEND -->|Admin SDK| FCM
  BACKEND -->|TCP| REDIS
  BACKEND -->|SMTP| SMTP
  BACKEND -->|HTTPS| GPLAY
  BACKEND --> GLITCHTIP

  REDIS -->|Pub/Sub| BACKEND
```

---

## 9. WebSocket Redis Backplane

```mermaid
sequenceDiagram
  participant SB_A as SmartBoard (Instance A)
  participant BE_A as Backend Instance A (HTTP)
  participant BE_B as Backend Instance B (WS)
  participant R as Redis Backplane
  participant SB_B as SmartBoard (Instance B)

  Note over SB_A,SB_B: Scenario: Multi-instance broadcast

  SB_B->>BE_B: WebSocket connect /ws/board
  BE_B->>BE_B: Join room session_CS101
  BE_B->>R: PSUBSCRIBE ws:room:*

  SB_A->>BE_A: Student scans QR → POST /api/v2/attendance/scan
  BE_A->>BE_A: Trust Engine approves
  BE_A->>R: PUBLISH ws:room:session_CS101
  Note over R: Redis distributes to ALL subscribers

  R-->>BE_B: Message on ws:room:session_CS101
  BE_B->>BE_B: _local_broadcast_to_room()
  BE_B->>SB_B: WebSocket push → student row green

  Note over BE_A: Instance A has no WS socket for this room
  Note over BE_A: So local broadcast is a no-op
```

---

## 10. Offline Sync Resolution

```mermaid
graph TD
  subgraph "Mobile Client"
    O1[Student scans offline]
    O2[Queue stored locally]
    O3[Connectivity restored]
    O4[POST /api/v1/sync/submit<br/>batch upload]
  end

  subgraph "Server Ingestion"
    I1[202 Accepted<br/>Accept-Token issued]
    I2[Write to sync_ingestion_queue]
    I3[Return token to client]
  end

  subgraph "Resolution Worker"
    W1[Pull from queue]
    W2{Session exists?}
    W3 -->|Yes: Active| W4[Trust Engine evaluation]
    W3 -->|Yes: Ended| W5{Within tolerance?<br/>max 1hr delay}
    W3 -->|No session exists| W6[Store as pending_offline_scan<br/>24h TTL]
    W5 -->|Yes| W4
    W5 -->|No| W7[Rejected — session expired]
    W4 -->|Pass| W8[Mark attendance PRESENT]
    W4 -->|Fail| W9[Rejected — trust fail]
    W6 -->|Session arrives later| W10[Reconciliation trigger]
    W10 --> W4
  end

  O1 --> O2 --> O3 --> O4 --> I1 --> I2 --> W1 --> W3
```

---

## 11. Data Model (Core Collections)

```mermaid
erDiagram
  sessions ||--o{ ActiveSessions : "references"
  ActiveSessions ||--o{ attendees : "contains"
  students ||--o{ student_attendance : "has"
  timetable_slots ||--o{ sessions : "instantiated from"
  timetable_assignments ||--o{ timetable_slots : "defines"

  sessions {
    string session_id PK
    string slot_id FK
    string faculty_id FK
    string status "active | completed"
    string session_secret
    string otp
    string room_id
    timestamp actual_start
    timestamp actual_end
  }

  ActiveSessions {
    string session_id PK
    string faculty_id
    string room_id
    string status
    timestamp started_at
  }

  attendees {
    string student_id PK
    string status "PRESENT | ABSENT"
    float trust_score
    string[] flags
    timestamp recorded_at
  }

  students {
    string student_id PK
    string email
    string name
    string section
    string device_fingerprint
    string status "active | blocked"
  }

  student_attendance {
    string record_id PK
    string student_id FK
    string session_id FK
    string status
    float trust_score
    string device_fingerprint
    object location_data
    string qr_payload
    timestamp recorded_at
  }

  timetable_assignments {
    string assignment_id PK
    string section_id
    string subject_id
    string faculty_id FK
  }

  timetable_slots {
    string slot_id PK
    string assignment_id FK
    string start_time
    string end_time
    string day_of_week
    string room_id
  }
```

---

## 12. Technology Stack

| Layer | Technology | Purpose |
|---|---|---|
| **API Framework** | FastAPI (Python 3.11) | REST + WebSocket endpoints |
| **Server** | Uvicorn (4 workers) | ASGI server |
| **Primary DB** | Cloud Firestore | Real-time state, document store |
| **Cache** | Redis 7 | Session seeds, L1 timetable, idempotency, commit queue, Pub/Sub |
| **Auth** | Firebase Auth + JWT | Identity + server sessions |
| **Container** | Docker Compose | Local + production deployment |
| **Tunnel** | Cloudflare Tunnel | Secure ingress, no open ports |
| **Observability** | Grafana + Loki + Promtail | Logs, metrics, dashboards |
| **Error Tracking** | GlitchTip | Open-source Sentry alternative |
| **Mobile** | Flutter (Dio + Firestore SDK) | Cross-platform apps |
| **Admin** | React (Vite) | Web panel |

---

## 13. Key Design Decisions

| Decision | Rationale |
|---|---|
| **State vs Compute Separation** | Firestore handles real-time state distribution (zero server load); Python server handles crypto, trust scoring, write authority |
| **Redis-First Fast Path** | Session seeds, device rosters, and geofences cached in Redis — TOTP validation completes in <1ms without Firestore round-trips |
| **WebSocket Redis Backplane** | Multi-instance broadcasts work across processes — Redis Pub/Sub distributes room messages to all WS servers |
| **HMAC Split Knowledge** | Session secret split between server (half1) and SmartBoard hardware (half2 via board_auth_service) — full key never in one place |
| **4-Gate Trust Engine** | ECDSA → TOTP → Device Binding → Geofence — layered security, fail-soft scoring (50–74 → PENDING_AUDIT) |
| **Commit Queue + DLQ** | Attendance writes go through Redis queue → async worker → guaranteed persistence, 3 retries, Dead Letter Queue |
| **Single-Use Ticket Pattern** | WebSocket auth uses opaque single-use tickets (10s TTL) instead of JWTs in URLs — prevents JWT leakage in logs |
| **Daily Hydration** | WarmingService pre-loads timetable into Redis at 8:30 AM IST — eliminates cold-start latency for first session lookups |
| **Idempotency Layer** | client_request_id dedup on scans — prevents duplicate attendance marks on network retry |
| **TOTP Asymmetric Window** | Client must send within 3s, server accepts up to 10s — accounts for network latency without sacrificing security |
