# IntelliAttend Backend - FastAPI + Firestore

Production-ready FastAPI backend with Repository Pattern, RBAC, and async Firestore.

---

## 🏗️ Architecture

**Pattern:** Layered Architecture with Repository Pattern

```
app/
├── api/v1/              # API Routes with RBAC
├── api/v2/              # API v2 routes
├── core/                # Config, Firebase, Security (JWT + RBAC + Firebase Auth)
├── repositories/        # Data Access Layer (Firestore)
├── services/            # Business Logic
│   ├── auth/            # Auth services
│   ├── attendance/      # Attendance services
│   ├── board/           # SmartBoard services
│   ├── admin/           # Admin services
│   ├── academic/        # Academic services
│   ├── monitoring/      # Monitoring/warming services
│   └── security/        # Security audit services
├── schemas/             # Pydantic Models
├── modules/             # Modular features (gatepass, etc.)
└── utils/               # Helpers
```

**Key Principles:**
- ✅ Repository Pattern (no direct Firestore in services)
- ✅ Dependency Injection (FastAPI Depends)
- ✅ RBAC (role_checker dependencies)
- ✅ Firebase Auth + Custom JWT (dual auth paths)
- ✅ Async/Await (non-blocking I/O)
- ✅ Structured Logging (no print statements)

---

## Prerequisites

- Python 3.11+
- Firebase Project with Firestore enabled
- Service Account Key (JSON)

---

## Setup

### 1. Create Virtual Environment

```bash
python3 -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate
```

### 2. Install Dependencies

```bash
pip install -r requirements.txt
```

### 3. Firebase Setup

**a. Download Service Account Key:**
1. Firebase Console → Project Settings → Service Accounts
2. Generate New Private Key
3. Save as `serviceAccountKey.json` in `/backend` directory

**b. Configure Environment:**

```bash
cp .env.example .env
```

Edit `.env`:
```bash
FIREBASE_PROJECT_ID=your-project-id
GOOGLE_APPLICATION_CREDENTIALS=serviceAccountKey.json
JWT_SECRET=your-secret-key-min-32-chars
JWT_ALGORITHM=HS256
JWT_EXPIRES_IN=3600
DEBUG=true
```

### 4. Create Firestore Indexes

```bash
# Automated index creation
python scripts/create_firestore_indexes.py

# OR manually via Firebase Console → Firestore → Indexes
```

**Required Composite Indexes:**
- `users`: `email` (ASC) + `role` (ASC)
- `student_attendance`: `student_id` (ASC) + `session_id` (ASC)
- `student_attendance`: `session_id` (ASC) + `marked_at` (DESC)
- `sessions`: `faculty_id` (ASC) + `status` (ASC)

See [DATABASE.md](../docs/database/DATABASE.md) for complete schemas.

### 5. Run Development Server

```bash
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

Server starts at: `http://localhost:8000`

---

## API Documentation

- **Swagger UI:** http://localhost:8000/docs
- **ReDoc:** http://localhost:8000/redoc
- **OpenAPI JSON:** http://localhost:8000/openapi.json

---

## Repository Pattern Usage

**All database access goes through repositories:**

```python
# ❌ BAD: Direct Firestore access in services
from app.core.firebase import db
doc = await db.collection('users').document(id).get()

# ✅ GOOD: Use repository
from app.repositories.user_repository import UserRepository

user_repo = UserRepository()
user = await user_repo.get_by_id(user_id)
```

**Available Repositories:**
- `BaseRepository` - Generic CRUD
- `UserRepository` - User queries
- `StudentRepository` - Student-specific
- `SessionRepository` - Session management
- `AttendanceRepository` - Attendance records
- `DeviceRepository` - Device bindings

---

## RBAC (Role-Based Access Control)

**Apply to endpoints:**

```python
from app.core.security import role_checker
from fastapi import Depends

# Student-only endpoint
@router.post("/submit", dependencies=[Depends(role_checker(["student"]))])
async def submit_attendance(...):
    ...

# Faculty & Admin only
@router.post("/create", dependencies=[Depends(role_checker(["faculty", "admin"]))])
async def create_session(...):
    ...

# Admin only
@router.post("/approve", dependencies=[Depends(role_checker(["admin"]))])
async def approve_device(...):
    ...
```

**Auth Verification:**
The `get_current_user` dependency first verifies the **Firebase ID Token** (via Firebase Admin SDK), then falls back to **custom JWT** (HS256) for backward compatibility. Both paths return a `UserProfile` with the same schema.

**Roles:**
- `student` - Attendance submission
- `faculty` - Session management
- `admin` - User & device management

---

## Testing

```bash
# All tests
pytest tests/ -v

# Specific suites
pytest tests/test_rbac.py -v
pytest tests/test_refactored_services.py -v
pytest tests/test_repositories.py -v

# With coverage
pytest --cov=app tests/
```

**Test Structure:**
```
tests/
├── test_rbac.py                  # RBAC unit tests
├── test_refactored_services.py   # Service layer tests
├── integration/                  # Integration tests
└── fixtures/                     # Test fixtures
```

---

## Project Structure

```
backend/
├── app/
│   ├── api/v1/                 # API Routes (~20 route files)
│   │   ├── auth.py             # Auth (login, firebase-login, register, etc.)
│   │   ├── board.py            # SmartBoard endpoints
│   │   ├── attendance_controller.py  # Attendance submit + status
│   │   ├── student.py          # Student operations
│   │   ├── session.py          # Faculty session management
│   │   ├── websocket.py        # WebSocket for live attendance
│   │   └── ...
│   ├── api/v2/                 # API v2 routes
│   ├── core/
│   │   ├── config.py           # Settings (JWT, Firebase, Redis)
│   │   ├── firebase.py         # Firestore + Firebase Auth Admin SDK
│   │   └── security.py         # JWT + RBAC + Firebase token verification
│   ├── repositories/           # Data Access Layer
│   │   ├── base_repository.py
│   │   ├── user_repository.py
│   │   ├── session_repository.py
│   │   └── attendance_repository.py
│   ├── services/               # Business Logic (organized by domain)
│   │   ├── auth/               # Auth sub-package
│   │   ├── attendance/         # Attendance sub-package
│   │   ├── board/              # SmartBoard sub-package
│   │   ├── admin/              # Admin sub-package
│   │   ├── academic/           # Timetable, scheduling
│   │   ├── monitoring/         # Warming, health
│   │   ├── security/           # Audit, alerts
│   │   ├── auth_service.py     # (legacy flat files)
│   │   ├── session_service.py
│   │   ├── device_service.py
│   │   ├── attendance_service_refactored.py
│   │   └── trust_engine.py     # Multi-factor trust scoring
│   ├── schemas/                # Pydantic Models
│   ├── modules/                # Modular features (gatepass)
│   └── utils/                  # Helpers
├── tests/                      # Unit + Integration Tests
├── scripts/                    # Utility Scripts
├── main.py                     # FastAPI Entry Point
├── Dockerfile                  # Containerized deployment
└── requirements.txt            # Dependencies
```

---

## Key Features

### 1. Async/Await Everywhere

```python
# All Firestore operations are async
user = await user_repo.get_by_id(user_id)
await attendance_repo.create_attendance_record(data)
```

### 2. Structured Logging

```python
import logging
logger = logging.getLogger(__name__)

# ❌ Never use print()
print("User logged in")

# ✅ Use logger
logger.info("User logged in: %s", user_id)
logger.error("Authentication failed: %s", error_code)
```

### 3. Trust Engine

Multi-factor trust scoring (0-100 points):
- QR Token: 20 points
- GPS: 20 points
- WiFi: 30 points
- Bluetooth: 30 points

See `app/services/trust_engine.py` for implementation.

---

## Environment Variables

| Variable | Description | Example |
|----------|-------------|---------|
| `FIREBASE_PROJECT_ID` | Firebase project ID | `intelliattend-prod` |
| `GOOGLE_APPLICATION_CREDENTIALS` | Path to service account JSON | `serviceAccountKey.json` |
| `JWT_SECRET` | Secret key for JWT signing | Min 32 characters |
| `JWT_ALGORITHM` | JWT algorithm | `HS256` |
| `JWT_EXPIRES_IN` | Token expiration (seconds) | `3600` |
| `REDIS_URL` | Redis connection string | `redis://redis-cache:6379/0` |
| `CORS_ORIGINS` | Allowed CORS origins | comma-separated URLs |
| `DEBUG` | Debug mode | `true` / `false` |

---

## Production Deployment

The production environment runs via **Docker Compose** on a Linux server.

```bash
# Build and start
docker compose -f docker-compose.prod.yml up -d --build

# View logs
docker compose -f docker-compose.prod.yml logs -f spatial-auth-backend

# Restart
docker compose -f docker-compose.prod.yml restart spatial-auth-backend
```

The server is exposed via **Cloudflare Tunnel** at `https://intelliattend.balaseetharamanjaneyulu.com`.

See `docs/LINUX_DEV_SERVER_SETUP.md` for full setup instructions.

---

## Common Commands

```bash
# Format code (if black is installed)
black app/ tests/

# Lint code (if ruff is installed)
ruff check app/

# Type checking (if mypy is installed)
mypy app/

# Run dev server with auto-reload
uvicorn main:app --reload

# Check Firestore connection
python -c "from app.core.firebase import db; print('✅ Connected' if db else '❌ Failed')"
```

---

## Migration Notes

### From PostgreSQL/MySQL + Alembic

**What Changed:**
- ❌ Removed: SQLAlchemy, Alembic, PostgreSQL/MySQL
- ✅ Added: Firestore AsyncClient, Repository Pattern

**Key Differences:**
- No SQL queries → Use Firestore queries
- No joins → Denormalize data
- No migrations → Schema-less (validate in code)
- Async required → All database calls use `await`

**Breaking Changes:**
- All service methods are now `async def`
- Direct database access removed
- Must use repository classes

---

## Troubleshooting

**Issue:** `ModuleNotFoundError: No module named 'app'`
**Solution:** Run from `/backend` directory, ensure virtual env activated

**Issue:** `Failed to initialize Firebase`
**Solution:** Check `serviceAccountKey.json` exists and `FIREBASE_PROJECT_ID` is correct

**Issue:** "Missing index" error
**Solution:** Create composite indexes (see Setup step 4)

**Issue:** Import errors after refactoring
**Solution:** Use new paths:
- `from app.services.attendance_service_refactored import AttendanceService`
- `from app.repositories.user_repository import UserRepository`

---

## Documentation

- **Architecture:** [docs/technical/architecture.md](../docs/technical/architecture.md)
- **Hybrid Architecture:** [docs/architecture/HYBRID_ARCHITECTURE.md](../docs/architecture/HYBRID_ARCHITECTURE.md)
- **API Docs (Swagger):** `http://localhost:8000/docs`
- **Production Setup:** [docs/LINUX_DEV_SERVER_SETUP.md](../docs/LINUX_DEV_SERVER_SETUP.md)

---

## Support

For issues:
1. Check Swagger UI (`/docs`) for available endpoints
2. Open an issue on GitHub
