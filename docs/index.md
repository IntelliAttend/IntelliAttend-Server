# IntelliAttend School OS — Documentation

FastAPI + PostgreSQL backend for **K-12 school attendance** with SmartBoard live display, teacher-led marking, period-based timetable, and parent notifications.

---

## Architecture

**Pattern:** Layered Architecture with Repository Pattern + WebSocket real-time

```
                    ┌──────────────┐
                    │   SmartBoard  │
                    │   (per room)  │
                    └──────┬───────┘
                           │ WebSocket
                     ┌─────▼───────┐
                     │   FastAPI    │
                     │  (Uvicorn)   │
                     └──┬───┬───┬──┘
                        │   │   │
               ┌────────┘   │   └──────────┐
               ▼            ▼              ▼
          ┌────────┐  ┌──────────┐  ┌──────────┐
          │PostgreSQL│  │   Redis   │  │ Firebase │
          │(primary) │  │(fast-path)│  │ (push)   │
          └────────┘  └──────────┘  └──────────┘
```

**Firebase usage:** Authentication (identity provider) + FCM (push notifications).  
**No Firestore** — all data in PostgreSQL.

**Key Principles:**
- ✅ **Teacher-driven**: Attendance is marked by teachers, not self-reported by students
- ✅ **Period-based**: Fixed daily timetable, teachers move between rooms
- ✅ **Real-time display**: SmartBoard shows live attendance via WebSocket
- ✅ **Parent-first**: Absent events trigger automatic parent notifications
- ✅ **Offline-capable**: SmartBoard caches roster locally, syncs on reconnect

---

## School Attendance Flow

```
┌─────────────────────────────────────────────────────┐
│  1. Teacher logs in (phone QR or SmartBoard PIN)    │
│  2. Selects current period / subject / class        │
│  3. Class roster displays on SmartBoard             │
│  4. Teacher marks:                                  │
│     ├── Mark All Present (then tap absentees)       │
│     ├── Mark individually (P/A/L)                   │
│     └── Add reason code for absentees               │
│  5. Attendance saved → parents notified if absent   │
│  6. End period → summary synced                     │
└─────────────────────────────────────────────────────┘
```

---

## Documentation Map

### 🏗️ Platform & Multitenancy

| Doc | Description |
|-----|-------------|
| [Context (read first)](architecture/CONTEXT.md) | Entry point: platform model, rules, vocabulary, doc map |
| [Multitenancy Contract](architecture/MULTITENANCY.md) | Isolation, entitlements, identity, RLS, naming, cut-over |
| [Institution Model](architecture/INSTITUTION_MODEL.md) | What an institution is; structure/time/delivery/policy, school vs college, context API, invariants |
| [Route Inventory](architecture/MULTITENANCY_ROUTE_INVENTORY.md) | 288 operations and which are unguarded |
| [Branch TODO](../TODO.md) | Ordered work and acceptance gates |

### 🏫 School Domain

| Doc | Description |
|-----|-------------|
| [Feature Comparison](school/FEATURE_COMPARISON.md) | School vs college attendance system differences |
| [Product Requirements](product/PRODUCT_REQUIREMENTS_DOC.md) | Functional & non-functional requirements for school |

### 🔧 Technical Specs

| Doc | Description |
|-----|-------------|
| [Tech Stack](technical/TECH_STACK.md) | Technologies, versions, rationale |
| [Architecture Overview](architecture/ARCHITECTURE_OVERVIEW.md) | C4 diagrams, deployment topology |
| [WebSocket Backplane](architecture/WEBSOCKET_BACKPLANE.md) | Real-time communication architecture |
| [Session Lifecycle](architecture/SESSION_LIFECYCLE.md) | Attendance session state machine |
| [Timetable Normalization](technical/timetable-normalization.md) | Period-based timetable schema |

### 🖥️ SmartBoard

| Doc | Description |
|-----|-------------|
| [SmartBoard Integration](technical/SMARTBOARD_INTEGRATION_CONTRACT_v3.md) | Board-server API contract |
| [SmartBoard WebSocket](technical/SMARTBOARD_WEBSOCKET_STREAM.md) | WebSocket stream for live board updates |
| [SmartBoard Auth API](technical/SMARTBOARD_AUTH_API.md) | Board authentication and registration |
| [Implementation Guide](guides/smartboard-implementation-guide.md) | Board hardware/software setup |

### 👨‍🏫 Faculty

| Doc | Description |
|-----|-------------|
| [Faculty Workflow](technical/FACULTY_WORKFLOW.md) | Teacher attendance marking workflow |
| [Faculty WebSocket](technical/FACULTY_WEBSOCKET_STREAM.md) | Teacher live session stream |
| [Faculty Session API](technical/FACULTY_SESSION_API.md) | Session management endpoints |
| [Manual Marking](technical/FACULTY_MOBILE_MANUAL_MARKING.md) | Phone-based attendance marking |

### 📊 Reports & Notifications

| Doc | Description |
|-----|-------------|
| [Notifications Overview](notifications/00_OVERVIEW.md) | Notification architecture |
| [Faculty Client Spec](notifications/07_FACULTY_CLIENT_SPEC.md) | Faculty notification delivery |
| [SmartBoard Client Spec](notifications/08_SMARTBOARD_CLIENT_SPEC.md) | Board notification delivery |
| [Operations Runbook](notifications/11_OPERATIONS_RUNBOOK.md) | Notification operations |

### 🗄️ Database

| Doc | Description |
|-----|-------------|
| [Database Schema](database/DATABASE.md) | PostgreSQL schema documentation |
| [Firebase Setup](database/FIREBASE_SETUP.md) | Firebase project configuration |

### 🔒 Security

| Doc | Description |
|-----|-------------|
| [Security Architecture](security-architecture.md) | Auth flows, RBAC, threat model |
| [PII Handling Policy](PII_HANDLING_POLICY.md) | Data classification, retention |
| [Identifier System](IDENTIFIER_SYSTEM.md) | User ID conventions |

### 📋 Operations

| Doc | Description |
|-----|-------------|
| [Admin Portal](ADMIN_PORTAL.md) | Admin features and endpoints |
| [SmartBoard Portal](SMARTBOARD_PORTAL.md) | Board management interface |
| [Incident Runbooks](INCIDENT_RUNBOOKS.md) | Alert response procedures |
| [Graceful Degradation](DEGRADATION.md) | Fallback behaviors |
| [SLO Definitions](SLO_DEFINITION.md) | Service level objectives |

---

## Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `DATABASE_URL` | PostgreSQL connection string | `postgresql+asyncpg://...` |
| `JWT_SECRET` | JWT signing secret (min 32 chars) | — |
| `REDIS_URL` | Redis server URL | `redis://localhost:6379` |
| `FIREBASE_PROJECT_ID` | Firebase project ID | set per environment; production: `intelliattend-3745-prod` |
| `GOOGLE_APPLICATION_CREDENTIALS` | Path to service account JSON | `serviceAccountKey.json` |
| `MAILTRAP_API_TOKEN` | Email delivery (OTP, notifications) | — |

---

## Common Commands

```bash
# Run dev server
uvicorn main:app --reload --host 0.0.0.0 --port 8000

# Run tests
pytest tests/ -v

# Lint & type check
ruff check app/
mypy app/
```

---

## Support

1. Check [docs/index.md](index.md) for relevant documentation
2. Review [security-architecture.md](security-architecture.md) for auth issues
3. Open a GitHub issue
