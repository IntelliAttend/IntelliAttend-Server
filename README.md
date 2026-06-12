# IntelliAttend Backend

FastAPI + Firestore backend for campus geospatial attendance with Redis-backed fast path, trust scoring, and offline-first SmartBoard support.

**Production:** `https://intelliattend.balaseetharamanjaneyulu.com` (Linux PC behind Cloudflare tunnel)

---

## What is IntelliAttend?

IntelliAttend eliminates proxy attendance and automates classroom tracking using **multi-factor trust scoring** — combining rotating QR codes, GPS geofencing, and device binding to ensure only the right student, in the right classroom, at the right time can mark attendance.

**Core components:**
- **Student App** — scans QR, collects sensors, submits attendance
- **Faculty App** — starts/manages sessions, views live dashboard
- **SmartBoard** — displays rotating QR (pushed via WebSocket every 5s)
- **Admin Portal** — manages colleges, faculty, students, infrastructure

## Quick Start

### Development (venv)

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # edit with your Firebase project
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

Swagger at `http://localhost:8000/docs`.

### Production (Docker Compose)

```bash
docker compose -f docker-compose.prod.yml up -d --build
```

See [Linux Server Setup](docs/LINUX_DEV_SERVER_SETUP.md) for full production deployment.

### Firestore Indexes

```bash
firebase deploy --only firestore:indexes
```

## Project Layout

```
backend/
├── app/
│   ├── api/v1/          # Routes with RBAC
│   ├── core/            # Config, Firebase, Security, Redis
│   ├── repositories/    # Data access layer (Firestore)
│   ├── services/        # Business logic
│   │   ├── attendance/  # Trust engine, student scans, faculty sessions
│   │   ├── academic/    # Timetable, schedules, assignments
│   │   ├── auth/        # Registration, login, OTP
│   │   └── monitoring/  # Warming service, health checks
│   ├── schemas/         # Pydantic models
│   └── utils/           # TOTP, QR, helpers
├── scripts/             # Migration & utility scripts
├── config/              # Firebase credentials
├── tests/               # Test suites
└── main.py
```

## Testing

```bash
pytest tests/ -v
```

## Architecture

- **Redis-first**: Timetable & profile reads served from Redis after 8:30 AM IST daily hydration
- **Firestore fallback**: All reads fall back to Firestore on cache miss
- **Trust scoring**: Multi-factor (QR + GPS) with asymmetric QR window (client 3s, server 10s)
- **Offline-first**: SmartBoard scans cached locally, submitted with cryptographic signatures, routed to `PENDING_AUDIT`

## Documentation

Full documentation index at [docs/index.md](docs/index.md).

Key docs:
- [Security Architecture](docs/security-architecture.md) — auth flows, threat model, RBAC
- [Production Server Setup](docs/LINUX_DEV_SERVER_SETUP.md) — Docker Compose + Cloudflare tunnel
- [Mobile Dev Guide](docs/MOBILE_DEV_GUIDE.md) — identifier system, API patterns
- [Incident Runbooks](docs/INCIDENT_RUNBOOKS.md) — alert response procedures
- [Degradation](docs/DEGRADATION.md) — fallback behaviors when dependencies fail
