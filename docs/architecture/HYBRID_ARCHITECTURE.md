# IntelliAttend Architecture Guide (v5.0)

> **PostgreSQL-Backed Architecture** — Redis provides caching and fast-path; WebSocket with Redis backplane delivers real-time updates; Python server handles cryptographic compute, trust evaluation, and write authority.

---

## Core Principle

**Write operations → Python API (Heavy Compute)**  
**Read operations → PostgreSQL (Primary Data Store)**  
**Real-time updates → WebSocket (Redis Backplane)**

This architecture ensures:
- **ACID compliance** for all attendance and user data
- **Redis fast-path** for sub-millisecond TOTP validation
- **WebSocket real-time** for SmartBoard and faculty live updates
- **Zero dependency on Firestore** — all data in PostgreSQL

---

## System Architecture

```
                     CLIENT APPS
    Faculty           Student           Admin Panel
    (Flutter)         (Flutter)         (React)
         |                |                |
         |     Write Requests (Dio/Axios)  |
         └────────┬───────┴───────┬────────┘
                  │               │
         ┌────────▼───────────────▼────────┐
         │        PYTHON SERVER             │
         │  ┌──────────┐ ┌───────────────┐  │
         │  │ QR Valid.│ │ Trust Engine  │  │
         │  │ (HMAC)   │ │ (QR+GPS=Score)│  │
         │  └──────────┘ └───────────────┘  │
         │  ┌──────────┐ ┌───────────────┐  │
         │  │ Register │ │ Analytics     │  │
         │  │ (3-step) │ │ (Reports)     │  │
         │  └──────────┘ └───────────────┘  │
         └────┬──────────┬──────────┬───────┘
              │          │          │
     ┌────────▼──┐ ┌────▼────┐ ┌───▼────────┐
     │ PostgreSQL│ │  Redis  │ │ Firebase   │
     │ Primary   │ │ Cache & │ │ Auth Only  │
     │ Data Store│ │ Pub/Sub │ │ (Identity) │
     └───────────┘ └─────────┘ └────────────┘
```

---

## Data Flow Rules

| Operation | Route | Technology | Reason |
|-----------|-------|------------|--------|
| **User Login** | Direct | Firebase Auth SDK | No server mediation needed |
| **User Logout** | Direct | Firebase Auth SDK | Instant session termination |
| **Registration (Initiate/Verify/Complete)** | Server | Python API | 3-step authoritative provisioning |
| **Session Start (OTP Generation)** | Server | Python API | Requires cryptographic randomness |
| **OTP Verification (SmartBoard)** | Server | Python API | Hardware binding validation |
| **Attendance Submission** | Server | Python API | Trust score evaluation (QR+GPS) |
| **Live Roster Display** | WebSocket | Redis Pub/Sub → WS push | Real-time, zero polling |
| **Session Status Watch** | WebSocket | Redis Pub/Sub → WS push | Sub-100ms updates |
| **User Profiles** | Server | PostgreSQL read | Static data, cached in Redis |
| **Attendance History** | Server | PostgreSQL read | Historical queries |
| **Analytics/Reports** | Server | Python API | Heavy aggregation computation |
| **Security/Audit Logs** | Server | Python API | Compliance, secure filtering |

---

## Authentication Flow (Optimized)

### Token Management
- Firebase ID tokens are **valid for 1 hour**
- **Always use cached token** (`getIdToken()` without `true`)
- **Force refresh only on error** (`user-token-expired` or `invalid-credential`)
- This eliminates 200-500ms network round-trips per API call

### AuthInterceptor Pattern
```dart
// Fast Path: Use cached token (0ms network)
String? token = await user.getIdToken();

// Slow Path: Only force refresh if token is expired/expired
if (token == null) {
  token = await user.getIdToken(true);
}
```

---

## Performance Optimizations

### 1. Lazy Loading Boot Sequence
**Before:** UI blocked until ALL data loaded (profile + stats + courses)  
**After:** UI shows immediately after profile loads, stats/courses load in background

```dart
// Phase 1: Critical path (fast)
await FacultyService.loadBaseProfile();
_navigateTo(DashboardScreen());

// Phase 2: Background hydration (non-blocking)
Future.microtask(() => FacultyService.initializeListeners());
```

### 2. Parallel Network Calls (Admin Panel)
**Before:** Sequential login → DB → token (3s)  
**After:** Parallel DB fetch + token (1.5s)

```typescript
const [userData, idToken] = await Promise.all([
  api.getUser(fbUser.email || ''),
  fbUser.getIdToken(),
]);
```

### 3. Debounced Auth State Listener
Prevents duplicate auth fires during initialization:
```typescript
// Wait 300ms before executing auth logic
debounceTimerRef.current = setTimeout(() => handleAuthChange(fbUser), 300);
```

---

## Server Security

- All write endpoints require valid Firebase ID token
- RBAC enforced via `role_checker` dependency
- Hardware binding validation for SmartBoard ignition
- Trust scoring for attendance validation

---

## System Metrics

| Metric | Value | Target |
|--------|-------|--------|
| API Response Time | <200ms | <500ms |
| WebSocket Update Latency | <100ms | <200ms |
| Login Time | 1-1.5s | <3s |
| Token Refresh Overhead | 0ms (cached) | <50ms |
| Server CPU During Rush | 40-60% | <80% |
| PostgreSQL Read Cost | Low (cached) | Optimized |

---

## Testing Checklist

- [ ] Backend tests pass (72/72)
- [ ] Admin Panel build succeeds
- [ ] Faculty app login < 1.5s
- [ ] Student app login < 1.5s
- [ ] Admin login < 1.5s
- [ ] Live roster updates in < 100ms
- [ ] Token cached between API calls
- [ ] No memory leaks on navigation
- [ ] Multi-tab persistence works
- [ ] Offline mode functional

---

---

## Offline Sync Resolution Engine

Handles scans that arrive out of order — e.g. a student's offline scan syncs before the faculty's session seed reaches the server.

### Flow

```mermaid
graph TD
    A[Mobile Clients] -->|202 Accepted| B[Ingestion Layer]
    B -->|Immediate Write| C[Sync Queue - PostgreSQL]
    C -->|Pull| D[Resolution Worker]
    D -->|Match Seed| E[Master DB]
    D -->|Validate Scan| E
    D -->|Orphaned?| F[Pending Offline Scans]
    D -->|Rooted Device?| G[Anomaly Service]
```

### Ingestion Endpoints

| Endpoint | Payload | Purpose |
|----------|---------|---------|
| `POST /api/v1/sync/submit` | Batch of offline scans | 202 Accepted with `Accept-Token` |
| `POST /api/v1/sync/{token}/status` | — | Poll resolution status |
| `POST /api/v1/student/mark-attendance` | Single live scan | Normal live flow |

### Key Implementation Details

- **Queue**: `sync_ingestion_queue` PostgreSQL table — persistent, atomic
- **Resolution**: `ResolutionService` accepts ended sessions if scan occurred while active (within max offline delay, default 1 hour)
- **Pending Scans**: If no session exists yet, scan goes to `pending_offline_scans` table with 24h TTL
- **Reconciliation**: A background worker resolves pending scans when the session seed arrives
- **Dead Letter Queue**: Malformed payloads routed to `resolution_audit_log` for forensic review

### Source Files

| File | Responsibility |
|------|----------------|
| `app/api/v1/sync.py` | Offline sync endpoints |
| `app/services/resolution_service.py` | Resolution business logic |
| `app/repositories/resolution_repository.py` | Queue management |
| `app/services/pending_scans_service.py` | Orphaned scan handling |
| `app/repositories/pending_scans_repository.py` | Pending scan persistence |

---

## Version History

| Version | Date | Changes |
|---------|------|---------|
| v3.2 | 2024 | Initial hybrid architecture definition |
| v4.0 | 2025 | Firebase Auth optimization, repository pattern |
| v5.0 | 2026 | PostgreSQL migration — removed Firestore dependency |
| v5.1 | 2026 | Offline Sync Resolution Engine added |

---

*Verified for Implementation Alignment — June 2026*
