# CLAUDE.md — IntelliAttend Server

## What This Is

Python/FastAPI backend for IntelliAttend, a **multitenant school operating system** serving K-12
schools and higher-education institutions (production `school-main` still runs the K-12 school;
the MRCET engineering-college pilot is the first higher-ed tenant). Handles authentication,
attendance logic, timetable management, WebSocket real-time updates, and Redis caching.

**Read before changing tenant, academic, timetable or attendance models:** `docs/architecture/CONTEXT.md`
(entry point), then `MULTITENANCY.md` (isolation, entitlements, naming) and `INSTITUTION_MODEL.md`
(what an institution is, school vs college, context API).

## Architecture

```
backend/
├── main.py                 # FastAPI app entry point
├── app/
│   ├── api/v1/            # REST API routes (auth, attendance, timetable, etc.)
│   ├── services/          # Business logic (attendance, auth, timetable, notification)
│   ├── models/            # SQLAlchemy ORM models + Pydantic schemas
│   ├── core/              # Config, security, database, Redis, observability
│   └── tasks/             # Background tasks (cron jobs, cleanup)
├── tests/                 # pytest test suite
├── alembic/               # Database migrations
└── requirements.txt       # Python dependencies
```

## Key Entry Points

- `backend/main.py` — FastAPI app, middleware, startup/shutdown
- `backend/app/api/v1/auth.py` — Authentication routes (Firebase + custom)
- `backend/app/api/v1/attendance.py` — Attendance CRUD
- `backend/app/api/v1/timetable.py` — Timetable management
- `backend/app/services/attendance/` — Core attendance logic
- `backend/app/services/auth/` — Session management, registration pipeline
- `backend/app/core/database.py` — SQLAlchemy engine, session factory

## Commands

```bash
# Development
make dev                    # Start dev server with Docker
make up                     # Start all services
make down                   # Stop all services
make logs                   # Tail logs

# Testing
make test-all               # Run all tests (Docker-based)
cd backend && pytest tests/ -v  # Run tests locally

# Code quality
make lint                   # Ruff lint + format
make format                 # Black format
make check-security         # Bandit security scan

# Database
cd backend && alembic upgrade head   # Run migrations
cd backend && alembic revision --autogenerate -m "description"  # Create migration
```

## Conventions

- **Python style:** ruff + black, line-length=100
- **Pre-commit hooks:** gitleaks, bandit, ruff, trailing-whitespace
- **Commit messages:** Conventional Commits: `fix(server): description`, `feat(server): description`
- **Branch:** `school-main` (production), `school-dev` (development)
- **Tests:** pytest + pytest-asyncio, run with `pytest tests/ -v`
- **Mypy:** Enabled with `check_untyped_defs=true`

## Gotchas

- Redis is required for caching and WebSocket. Start with `make up`.
- Firebase credentials needed for auth. Copy `.env.example` → `.env`.
- `app.db` is SQLite for local dev. Production uses PostgreSQL via Docker.
- Pre-commit hooks prevent commits to `school-main` directly.
- The `continue-on-error: true` in CI test step is temporary — will be removed.

## graphify

```bash
graphify query "<question>"     # Query the knowledge graph
graphify update .               # Update after code changes
```

## Key Relationships

- **→ SmartBoard:** WebSocket events for real-time attendance display
- **→ AdminPanel:** REST API for all CRUD operations
- **→ Faculty App:** REST API for marking attendance, getting schedules
- **→ Student App:** REST API for viewing attendance
- **→ Redis:** Session caching, rate limiting, presence tracking
- **→ PostgreSQL:** Primary database (SQLite for local dev)
