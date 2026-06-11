# IntelliAttend Backend Documentation

FastAPI + Firestore backend for campus geospatial attendance with **Redis-first fast path**, **multi-factor trust scoring**, **asymmetric QR security**, and **offline-first SmartBoard** support.

---

## Architecture

**Pattern:** Layered Architecture with Repository Pattern + Redis cache layer

```
                     ┌──────────┐
                     │  Mobile  │
                     │  /Board  │
                     └────┬─────┘
                          │ HTTPS
                    ┌─────▼──────┐
                    │  FastAPI   │
                    │  (Uvicorn) │
                    └──┬───┬──┬──┘
                       │   │  │
              ┌────────┘   │  └──────────┐
              ▼            ▼             ▼
         ┌────────┐  ┌──────────┐  ┌────────┐
         │ Redis  │  │Firestore │  │Redis   │
         │(fast)  │  │(primary) │  │(OTP)   │
         └────────┘  └──────────┘  └────────┘
```

**Key Principles:**
- ✅ **Redis-first reads**: Timetable hydration at 8:30 AM IST daily, Firestore fallback on cache miss
- ✅ **Repository Pattern**: All DB access through repositories, no direct Firestore in services
- ✅ **RBAC**: `role_checker` dependency on every protected route
- ✅ **Async/Await**: Non-blocking I/O throughout
- ✅ **Structured Logging**: No `print()` in production code

---

## Documentation Map

### Security & Auth
| Doc | Description |
|-----|-------------|
| [Security Architecture](security-architecture.md) | Auth flows (3-step registration, 3 login paths), threat model, RBAC, password reset |
| [PII Handling Policy](PII_HANDLING_POLICY.md) | Data classification, retention rules, deletion requests |
| [Identifier System](IDENTIFIER_SYSTEM.md) | Email-as-identifier golden rule, JWT structure, API patterns |

### Mobile / Client
| Doc | Description |
|-----|-------------|
| [Mobile Dev Guide](MOBILE_DEV_GUIDE.md) | Firebase login flow, Dio interceptor setup, offline queue, push notifications |
| [Student Checklist](student_mobile_checklist.md) | Pre-release QA checklist for mobile app |

### Operations
| Doc | Description |
|-----|-------------|
| [Incident Runbooks](INCIDENT_RUNBOOKS.md) | Step-by-step Prometheus alert response procedures |
| [Recovery Plan](RECOVERY_RUNBOOK.md) | DR procedures: Firestore restore, Redis rebuild, full-stack region failover |
| [Observability Stack](OBSERVABILITY_SETUP.md) | Prometheus + Grafana + Loki + Jaeger via Docker Compose |
| [Graceful Degradation](DEGRADATION.md) | Fallback behaviors when Redis, Firestore, or external APIs fail |
| [SLO Definitions](SLO_DEFINITION.md) | 99.5% availability, P95 < 500ms latency, < 1% error rate |
| [Admin Portal](ADMIN_PORTAL.md) | Admin API endpoints and features |
| [SmartBoard Portal](SMARTBOARD_PORTAL.md) | SmartBoard web interface guide |
| [Linux Dev Server Setup](LINUX_DEV_SERVER_SETUP.md) | Environment setup for Linux development server |

### Technical Specs
| Doc | Description |
|-----|-------------|
| [TOTP QR Generation](technical/TOTP_QR_GENERATION.md) | HMAC-based QR token generation with asymmetric window |
| [T3 Protocol](technical/T3_PROTOCOL.md) | Trusted Timestamp Token protocol for offline verification |
| [Timetable Normalization](technical/timetable-normalization.md) | Normalized timetable schema (`timetable_assignments` + `slot_definitions`) |
| [Firestore Rules](technical/firestore_security_rules.md) | Security rules for Firestore collections |
| [Firestore Listener Spec](technical/FIRESTORE_LISTENER_SPEC.md) | Real-time Firestore listener design |
| [Client Protocols](technical/CLIENT_COMMUNICATION_PROTOCOLS.md) | Board-to-server communication protocols |
| [Zero Trust Device](technical/ZERO_TRUST_DEVICE_SECURITY.md) | Hardware binding, device fingerprinting |
| [IDOR Authorization](technical/IDOR_SECURITY_AUTHORIZATION_LAYER.md) | Anti-IDOR security layer |
| [Double Layer Auth](technical/DOUBLE_LAYER_AUTH_STRATEGY.md) | Two-factor auth strategy |
| [SmartBoard Integration Contract](technical/SMARTBOARD_INTEGRATION_CONTRACT_v3.md) | Board-server API contract |
| [SmartBoard Server Protocol](technical/SMARTBOARD_SERVER_PROTOCOL.md) | Server-side protocol handling |


### Database
| Doc | Description |
|-----|-------------|
| [Overview](database/DATABASE.md) | Firestore collections and schemas |
| [Architecture](database/DATABASE_ARCHITECTURE.md) | Data model design decisions |
| [Migration Guide](database/DATABASE_MIGRATION.md) | Migration procedures |
| [Firebase Setup](database/FIREBASE_SETUP.md) | Firebase project configuration |

### Admin
| Doc | Description |
|-----|-------------|
| [Admin Portal](ADMIN_PORTAL.md) | Admin features and endpoints |
| [SmartBoard Portal](SMARTBOARD_PORTAL.md) | Board management interface |

---

## Services Overview

### Core Services
| Service | Path | Responsibility |
|---------|------|----------------|
| Auth Service | `services/auth/` | Registration, login, OTP, device binding |
| Attendance | `services/attendance/` | Trust scoring, scan validation, PENDING_AUDIT routing |
| Academic | `services/academic/` | Timetable hydration, schedule lookup, assignment sync |
| Monitoring | `services/monitoring/` | Redis warming cron, health checks |

### Key Components
- **Trust Engine** (`services/attendance/trust_engine.py`): Multi-factor scoring: QR token + GPS proximity
- **TOTP Validator** (`utils/totp_validator.py`): HMAC-SHA256 QR tokens, 3-slot sliding window, asymmetric age limits (client 3s, server 10s)
- **Warming Service** (`services/monitoring/warming_service.py`): Daily 8:30 AM IST Redis hydration via APScheduler
- **Session Service** (`services/auth/session_service.py`): Session lifecycle (create by faculty, active during slot)

---

## Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `FIREBASE_PROJECT_ID` | Firebase project ID | `intelliattend-a2564` |
| `GOOGLE_APPLICATION_CREDENTIALS` | Path to service account JSON | `serviceAccountKey.json` |
| `JWT_SECRET` | JWT signing secret (min 32 chars) | — |
| `JWT_ALGORITHM` | JWT algorithm | `HS256` |
| `JWT_EXPIRES_IN` | Token lifetime (seconds) | `3600` |
| `REDIS_HOST` | Redis server host | `localhost` |
| `REDIS_PORT` | Redis server port | `6379` |
| `LEGACY_FALLBACK_ENABLED` | Enable legacy `timetable_slots` reads | `False` |
| `OFFLINE_SCORE_CAP` | Max trust score for offline scans | `75` |
| `DEBUG` | Debug mode | `true` |

---

## Common Commands

```bash
# Run dev server
uvicorn main:app --reload --host 0.0.0.0 --port 8000

# Run tests
pytest tests/ -v
pytest --cov=app tests/

# Lint
ruff check app/

# Type check
mypy app/

# Format
black app/ tests/

# Deploy Firestore indexes
firebase deploy --only firestore:indexes

# Hydrate Redis manually
python -c "from app.services.monitoring.warming_service import WarmingService; import asyncio; asyncio.run(WarmingService.execute_golden_hour_hydration())"

# Check Firebase connectivity
python -c "from app.core.firebase import db; print('OK' if db else 'FAIL')"
```

---

## Troubleshooting

| Issue | Solution |
|-------|----------|
| `ModuleNotFoundError: No module named 'app'` | Run from `backend/` directory with venv active |
| `Failed to initialize Firebase` | Check `serviceAccountKey.json` exists and `FIREBASE_PROJECT_ID` is correct |
| "Missing index" error | Deploy indexes via `firebase deploy --only firestore:indexes` |
| No Redis data at startup | Warming cron fires at 8:30 AM IST; run manual hydration (see above) |

---

## Support

1. Check operational docs (Incident Runbooks, Degradation, Recovery Plan)
2. Review security-architecture.md for auth-related issues
3. Open a GitHub issue
