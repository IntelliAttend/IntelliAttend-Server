# IntelliAttend Backend

FastAPI + Firestore backend for campus geospatial attendance with Redis-backed fast path, trust scoring, and offline-first SmartBoard support.

## Quick Start

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # edit with your Firebase project
```

Create indexes:
```bash
firebase deploy --only firestore:indexes
```

Run:
```bash
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

Swagger at `http://localhost:8000/docs`.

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

Full documentation at `docs/` — serve with `mkdocs serve`.

Key docs:
- [Security Architecture](docs/security-architecture.md) — auth flows, threat model, RBAC
- [Mobile Dev Guide](docs/MOBILE_DEV_GUIDE.md) — identifier system, API patterns
- [Incident Runbooks](docs/INCIDENT_RUNBOOKS.md) — alert response procedures
- [Degradation](docs/DEGRADATION.md) — fallback behaviors when dependencies fail
