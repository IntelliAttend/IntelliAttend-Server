# IntelliAttend - Local Development Environment

**Complete local setup for development and testing**

---

## Quick Start (3 Commands)

```bash
cd /Users/balaseetharamanjaneyulu/Dev/IntelliAttend/IntelliAttend-Server
docker compose -f docker-compose.local.yml up -d
curl http://localhost:8000/api/v1/health
```

That's it. The API is running at `http://localhost:8000`.

---

## What's Included

### Running Services

| Service | Port | Status | Purpose |
|---------|------|--------|---------|
| PostgreSQL | 5432 | ✅ Running | Database |
| Redis | 6379 | ✅ Running | Cache |
| API | 8000 | ✅ Running | Backend |

### Database Contents

- **1,681 users** - All user accounts
- **23 institutions** - School institutions  
- **126 courses** - Course definitions
- **3,962 enrollments** - Student-course mappings
- **56 tables** - Complete schema

---

## Prerequisites

- **Docker Desktop** installed and running
- **4GB RAM** available for Docker
- **Internet** (for initial Docker image download)

---

## Step-by-Step Setup

### 1. Verify Docker is Running

```bash
docker --version
docker compose version
```

If Docker is not running:
```bash
open -a Docker
# Wait for Docker Desktop to start
```

### 2. Start the Services

```bash
cd /Users/balaseetharamanjaneyulu/Dev/IntelliAttend/IntelliAttend-Server
docker compose -f docker-compose.local.yml up -d
```

### 3. Wait for Services to be Ready

```bash
# Wait for PostgreSQL (about 10 seconds)
docker exec intelliattend-postgres-local pg_isready -U intelliattend -d intelliattend_school

# Wait for API (about 30 seconds)
curl http://localhost:8000/api/v1/health
```

### 4. Verify Everything Works

```bash
# Check all containers
docker compose -f docker-compose.local.yml ps

# Check API health
curl http://localhost:8000/api/v1/health

# Check database
docker exec intelliattend-postgres-local psql -U intelliattend -d intelliattend_school -c "\dt"
```

---

## Common Commands

### Service Management

```bash
# Start all services
docker compose -f docker-compose.local.yml up -d

# Stop all services
docker compose -f docker-compose.local.yml down

# Restart API
docker compose -f docker-compose.local.yml restart api

# Rebuild API (after code changes)
docker compose -f docker-compose.local.yml up -d --build api

# View logs
docker compose -f docker-compose.local.yml logs -f

# View API logs only
docker compose -f docker-compose.local.yml logs -f api
```

### Database Operations

```bash
# Connect to database
docker exec -it intelliattend-postgres-local psql -U intelliattend -d intelliattend_school

# List all tables
docker exec intelliattend-postgres-local psql -U intelliattend -d intelliattend_school -c "\dt"

# Check row counts
docker exec intelliattend-postgres-local psql -U intelliattend -d intelliattend_school -c "
SELECT 
  (SELECT COUNT(*) FROM users) as users,
  (SELECT COUNT(*) FROM institutions) as institutions,
  (SELECT COUNT(*) FROM courses) as courses,
  (SELECT COUNT(*) FROM enrollments) as enrollments;
"

# Query specific table
docker exec intelliattend-postgres-local psql -U intelliattend -d intelliattend_school -c "SELECT * FROM users LIMIT 5;"
```

### Redis Operations

```bash
# Connect to Redis
docker exec -it intelliattend-redis-local redis-cli

# Check keys
docker exec intelliattend-redis-local redis-cli keys "*"

# Check Redis info
docker exec intelliattend-redis-local redis-cli info
```

---

## API Endpoints

### Health Check
```bash
curl http://localhost:8000/api/v1/health
```

Response:
```json
{
  "status": "ok",
  "timestamp": "2026-08-02T10:36:36.659002+00:00"
}
```

### API Documentation
```bash
# Interactive API docs (Swagger UI)
open http://localhost:8000/docs

# Alternative API docs (ReDoc)
open http://localhost:8000/redoc
```

---

## Configuration Files

### Environment Variables

**File**: `backend/.env.local`

Contains all local development configuration:
- Database connection strings
- Redis connection
- Firebase credentials
- JWT secrets
- API keys

### Firebase Credentials

**File**: `backend/serviceAccountKey.json` (gitignored)

Firebase Admin SDK credentials for:
- User authentication
- Push notifications
- Cloud Functions

**Critical:** this must be a **development-only** service account from a separate
Firebase project (for example `intelliattend-dev`). Never copy the production
service account key here — a dev laptop with the production key can modify real
users and send real notifications. `FIREBASE_PROJECT_ID` in your local `.env`
must point at the dev project too. See `docs/architecture/ENVIRONMENT_SEPARATION.md`.

### Database data

Local development starts with an **empty** database (`intelliattend_school_dev`):
apply `alembic upgrade head` and seed synthetic data only. There is no production
dump to restore and no committed snapshot — real student/faculty data must never
be copied to a developer machine.

### Docker Compose

**File**: `docker-compose.local.yml`

Defines all services:
- PostgreSQL database
- Redis cache
- API server

---

## Development Workflow

### Making Code Changes

1. Edit files in `backend/` directory
2. Rebuild the API:
   ```bash
   docker compose -f docker-compose.local.yml up -d --build api
   ```
3. Test changes:
   ```bash
   curl http://localhost:8000/api/v1/health
   ```

### Database Changes

1. Connect to database:
   ```bash
   docker exec -it intelliattend-postgres-local psql -U intelliattend -d intelliattend_school
   ```
2. Make changes
3. Run migrations if needed:
   ```bash
   docker exec -it intelliattend-api-local alembic upgrade head
   ```

### Testing

```bash
# Run tests
docker exec -it intelliattend-api-local pytest

# Run specific test
docker exec -it intelliattend-api-local pytest tests/test_health.py
```

---

## Troubleshooting

### Docker won't start

```bash
# Check Docker Desktop
open -a Docker

# Wait for it to start
docker info
```

### PostgreSQL won't start

```bash
# Check logs
docker compose -f docker-compose.local.yml logs postgres

# Delete volume and restart
docker compose -f docker-compose.local.yml down -v
docker compose -f docker-compose.local.yml up -d postgres
```

### API won't start

```bash
# Check logs
docker compose -f docker-compose.local.yml logs api

# Common issues:
# 1. Firebase credentials not found
# 2. Database connection refused
# 3. Redis connection refused

# Restart API
docker compose -f docker-compose.local.yml restart api
```

### API health check fails

```bash
# Check if API container is running
docker compose -f docker-compose.local.yml ps api

# Check API logs for errors
docker compose -f docker-compose.local.yml logs api | grep -i error

# Restart API
docker compose -f docker-compose.local.yml restart api
```

---

## File Structure

```
IntelliAttend-Server/
├── backend/
│   ├── .env.local                 # Local environment config
│   ├── serviceAccountKey.json     # Firebase credentials
│   ├── firebase-credentials.json/ # Firebase SDK credentials
│   ├── Dockerfile                 # API Docker image
│   ├── requirements.txt           # Python dependencies
│   ├── main.py                    # FastAPI application
│   └── app/                       # Application code
├── docker-compose.local.yml       # Local Docker setup
├── LOCAL-DEV-SETUP.md            # This document
├── RECOVERY-GUIDE.md             # Disaster recovery guide
├── backup/                        # Local backup files
├── grafana/                       # Grafana configs
├── monitoring/                    # Prometheus configs
└── scripts/                       # Deployment scripts
```

---

## Mobile App Testing

### Android Emulator

```kotlin
// Use 10.0.2.2 to reach localhost from Android emulator
const val BASE_URL = "http://10.0.2.2:8000"
```

### iOS Simulator

```swift
// Use localhost for iOS simulator
let baseURL = "http://localhost:8000"
```

### Flutter

```dart
// Platform-aware base URL
static String get baseUrl {
  if (kIsWeb) return 'http://localhost:8000';
  if (Platform.isAndroid) return 'http://10.0.2.2:8000';
  if (Platform.isIOS) return 'http://localhost:8000';
  return 'http://localhost:8000';
}
```

---

## Performance Optimization

### Increase API Workers

Edit `docker-compose.local.yml`:

```yaml
api:
  command: uvicorn main:app --host 0.0.0.0 --port 8000 --workers 4
```

### Increase PostgreSQL Connections

Edit `docker-compose.local.yml`:

```yaml
postgres:
  command: postgres -c max_connections=200
```

### Increase Redis Memory

Edit `docker-compose.local.yml`:

```yaml
redis-cache:
  command: redis-server --appendonly yes --maxmemory 512mb
```

---

## Backup & Restore

### Backup Current State

```bash
# Backup database
docker exec intelliattend-postgres-local pg_dump -U intelliattend -d intelliattend_school > backup/local-backup.sql

# Backup Redis
docker exec intelliattend-redis-local redis-cli BGSAVE
```

### Restore from Backup

```bash
# Restore database
cat backup/local-backup.sql | docker exec -i intelliattend-postgres-local psql -U intelliattend -d intelliattend_school

# Restore Redis
docker cp backup/dump.rdb intelliattend-redis-local:/data/dump.rdb
docker restart intelliattend-redis-local
```

---

## Next Steps

1. **Test API endpoints** - Use Swagger UI at http://localhost:8000/docs
2. **Connect mobile apps** - Update API URL to localhost
3. **Run test suite** - Verify all functionality works
4. **Deploy to new server** - When ready for production

---

## Support

For issues or questions:
- Check `RECOVERY-GUIDE.md` for disaster recovery
- Check API logs: `docker compose -f docker-compose.local.yml logs -f api`
- Check database: `docker exec -it intelliattend-postgres-local psql -U intelliattend -d intelliattend_school`

---

*This document was generated on August 2, 2026. For disaster recovery procedures, see `RECOVERY-GUIDE.md`.*
