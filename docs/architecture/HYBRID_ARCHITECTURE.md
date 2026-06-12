# 🏛️ IntelliAttend Hybrid Architecture Guide (v5.0)

> **State vs Compute Separation** — The definitive guide to how IntelliAttend splits responsibilities between Firebase (State) and Python Server (Compute).

---

## 📐 Core Principle

**Write operations → Python API (Heavy Compute)**  
**Read operations → Firestore (Real-Time State)**

This hybrid model ensures:
- **Sub-100ms real-time updates** via Firestore listeners
- **Zero server load** for UI state rendering
- **Python Titan server CPU reserved** for HMAC cryptography during rush hours
- **Offline resilience** via Firestore persistence

---

## 🗺️ System Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    FIREBASE ECOSYSTEM                       │
│  ┌──────────────┐  ┌──────────────────┐  ┌───────────────┐ │
│  │ Firebase Auth│  │ Firestore (RTDB) │  │  Cloud Storage│ │
│  │ - Login/     │  │ - ActiveSessions │  │ - Profile Pics│ │
│  │ - Logout     │  │ - Attendees      │  │               │ │
│  │ - ID Tokens  │  │ - User Profiles  │  │               │ │
│  └──────────────┘  └──────────────────┘  └───────────────┘ │
└─────────────────────────────────────────────────────────────┘
                              │
                    Real-time Listeners (onSnapshot)
                              │
┌─────────────────────────────────────────────────────────────┐
│                    CLIENT APPS                              │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐         │
│  │ Faculty     │  │ Student     │  │ Admin Panel │         │
│  │ (Flutter)   │  │ (Flutter)   │  │ (React)     │         │
│  └─────────────┘  └─────────────┘  └─────────────┘         │
│                              │                              │
│                    Write Requests (Dio/Axios)                │
└─────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────┐
│                    PYTHON TITAN SERVER                      │
│  ┌──────────────┐  ┌──────────────────┐  ┌───────────────┐ │
│  │ QR Validation│  │ Trust Engine     │  │ Session Mgmt  │ │
│  │ (HMAC-SHA256)│  │ (QR=50+GPS=40)   │  │ (OTP, Rescue) │ │
│  └──────────────┘  └──────────────────┘  └───────────────┘ │
│  ┌──────────────┐  ┌──────────────────┐  ┌───────────────┐ │
│  │ Registration │  │ Analytics        │  │ Security      │ │
│  │ (3-step OTP) │  │ (Heatmap, Pulse) │  │ (Audit Logs)  │ │
│  └──────────────┘  └──────────────────┘  └───────────────┘ │
└─────────────────────────────────────────────────────────────┘
```

---

## 🔀 Data Flow Rules

| Operation | Route | Technology | Reason |
|-----------|-------|------------|--------|
| **User Login** | Direct | Firebase Auth SDK | No server mediation needed |
| **User Logout** | Direct | Firebase Auth SDK | Instant session termination |
| **Registration (Initiate/Verify/Complete)** | Server | Python API | 3-step authoritative provisioning |
| **Session Start (OTP Generation)** | Server | Python API | Requires cryptographic randomness |
| **OTP Verification (SmartBoard)** | Server | Python API | Hardware binding validation |
| **Attendance Submission** | Server | Python API | Trust score evaluation (QR+GPS) |
| **Live Roster Display** | Direct | Firestore `onSnapshot` | Real-time, zero server load |
| **Session Status Watch** | Direct | Firestore `onSnapshot` | Sub-100ms updates |
| **User Profiles** | Direct | Firestore reads | Static data, cached |
| **Attendance History** | Direct | Firestore reads | Historical snapshots |
| **Analytics/Reports** | Server | Python API | Heavy aggregation computation |
| **Security/Audit Logs** | Server | Python API | Compliance, secure filtering |

---

## 📡 Real-Time Collections

These Firestore collections are watched directly by clients — **no server involvement**:

| Collection | Watched By | Update Trigger |
|------------|------------|----------------|
| `ActiveSessions/{id}` | Faculty, Student, Admin | Server writes on session start/end |
| `ActiveSessions/{id}/attendees` | Faculty, Student, Admin | Server writes on attendance mark |
| `students/{id}` | Admin | Direct reads for profile display |
| `faculties/{id}` | Admin | Direct reads for profile display |
| `smart_boards/{id}` | Admin | Infrastructure status |
| `student_attendance/{id}` | Student | Personal attendance history |

---

## 🔐 Authentication Flow (Optimized)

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

## ⚡ Performance Optimizations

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
**Before:** Sequential login → Firestore → token (3s)  
**After:** Parallel Firestore + token (1.5s)

```typescript
const [userDoc, idToken] = await Promise.all([
  getDoc(doc(db, 'users', fbUser.email || '')),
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

## 🛡️ Security Rules

### Firestore Security Rules (Required for Production)
```javascript
rules_version = '2';
service cloud.firestore {
  match /databases/{database}/documents {
    // ActiveSessions: Readable by authenticated users with admin/faculty role
    match /ActiveSessions/{sessionId} {
      allow read: if request.auth != null && 
                  get(/databases/$(database)/documents/users/$(request.auth.token.email)).data.role in ['admin', 'faculty'];
      allow write: if false; // Only server writes
    }
    
    // User profiles: Readable by own role + admins
    match /users/{userId} {
      allow read: if request.auth != null && 
                  (request.auth.token.email == userId || 
                   get(/databases/$(database)/documents/users/$(request.auth.token.email)).data.role in ['admin']);
    }
  }
}
```

### Server Security
- All write endpoints require valid Firebase ID token
- RBAC enforced via `role_checker` dependency
- Hardware binding validation for SmartBoard ignition
- Trust scoring for attendance validation

---

## 📊 System Metrics

| Metric | Value | Target |
|--------|-------|--------|
| API Response Time | <200ms | <500ms |
| Real-time Update Latency | <100ms | <200ms |
| Login Time | 1-1.5s | <3s |
| Token Refresh Overhead | 0ms (cached) | <50ms |
| Server CPU During Rush | 40-60% | <80% |
| Firestore Read Cost | Low (cached) | Optimized |

---

## 🧪 Testing Checklist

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

## 📤 Offline Sync Resolution Engine

Handles scans that arrive out of order — e.g. a student's offline scan syncs before the faculty's session seed reaches the server.

### Flow

```mermaid
graph TD
    A[Mobile Clients] -->|202 Accepted| B[Ingestion Layer]
    B -->|Immediate Write| C[Sync Queue - Firestore]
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

- **Queue**: `sync_ingestion_queue` Firestore collection — persistent, atomic
- **Resolution**: `ResolutionService` accepts ended sessions if scan occurred while active (within max offline delay, default 1 hour)
- **Pending Scans**: If no session exists yet, scan goes to `pending_offline_scans` collection with 24h TTL
- **Reconciliation**: A background worker or Firestore trigger resolves pending scans when the session seed arrives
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

## 📝 Version History

| Version | Date | Changes |
|---------|------|---------|
| v3.2 | 2024 | Initial hybrid architecture definition |
| v4.0 | 2025 | Firebase Auth optimization, repository pattern |
| v5.0 | 2026 | State vs Compute separation, lazy loading, token caching |
| v5.1 | 2026 | Offline Sync Resolution Engine added |

---

*Verified for Implementation Alignment — April 2026*
