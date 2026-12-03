# IntelliAttend - Quick Reference Card

**Print this page for quick access**

---

## 🚀 Quick Start

```bash
cd /Users/balaseetharamanjaneyulu/Dev/IntelliAttend/IntelliAttend-Server
docker compose -f docker-compose.local.yml up -d
curl http://localhost:8000/api/v1/health
```

---

## 📊 Service Status

| Service | Port | Command |
|---------|------|---------|
| PostgreSQL | 5432 | `docker exec -it intelliattend-postgres-local psql -U intelliattend -d intelliattend_school` |
| Redis | 6379 | `docker exec -it intelliattend-redis-local redis-cli` |
| API | 8000 | `curl http://localhost:8000/api/v1/health` |

---

## 🔧 Common Commands

### Start/Stop
```bash
# Start all
docker compose -f docker-compose.local.yml up -d

# Stop all
docker compose -f docker-compose.local.yml down

# Restart API
docker compose -f docker-compose.local.yml restart api
```

### Rebuild
```bash
# After code changes
docker compose -f docker-compose.local.yml up -d --build api
```

### Logs
```bash
# All logs
docker compose -f docker-compose.local.yml logs -f

# API only
docker compose -f docker-compose.local.yml logs -f api
```

---

## 🗄️ Database

### Connect
```bash
docker exec -it intelliattend-postgres-local psql -U intelliattend -d intelliattend_school
```

### Check Data
```bash
# List tables
docker exec intelliattend-postgres-local psql -U intelliattend -d intelliattend_school -c "\dt"

# Count users
docker exec intelliattend-postgres-local psql -U intelliattend -d intelliattend_school -t -c "SELECT COUNT(*) FROM users"

# Count courses
docker exec intelliattend-postgres-local psql -U intelliattend -d intelliattend_school -t -c "SELECT COUNT(*) FROM courses"
```

---

## 🔍 Health Check

```bash
# API health
curl http://localhost:8000/api/v1/health

# Database ready
docker exec intelliattend-postgres-local pg_isready -U intelliattend -d intelliattend_school

# All containers
docker compose -f docker-compose.local.yml ps
```

---

## 📱 Mobile App URL

### Android Emulator
```
http://10.0.2.2:8000
```

### iOS Simulator
```
http://localhost:8000
```

### Flutter
```dart
static String get baseUrl {
  if (Platform.isAndroid) return 'http://10.0.2.2:8000';
  return 'http://localhost:8000';
}
```

---

## 🐛 Troubleshooting

### API won't start
```bash
docker compose -f docker-compose.local.yml logs api
docker compose -f docker-compose.local.yml restart api
```

### Database won't start
```bash
docker compose -f docker-compose.local.yml down -v
docker compose -f docker-compose.local.yml up -d postgres
```

### Can't connect to database
```bash
docker exec intelliattend-postgres-local pg_isready -U intelliattend -d intelliattend_school
```

---

## 📁 Important Files

| File | Purpose |
|------|---------|
| `backend/.env.local` | Environment variables |
| `backend/serviceAccountKey.json` | Firebase credentials |
| `docker-compose.local.yml` | Docker setup |
| `RECOVERY-GUIDE.md` | Disaster recovery |
| `LOCAL-DEV-SETUP.md` | Full documentation |

---

## 📞 Emergency Contacts

- **Firebase Project**: intelliattend-3745-prod (production); intelliattend-a2564 is dev-only
- **Database**: intelliattend_school
- **API Health**: http://localhost:8000/api/v1/health

---

## ✅ Verification Checklist

```bash
# 1. Check Docker
docker --version

# 2. Check containers
docker compose -f docker-compose.local.yml ps

# 3. Check API
curl http://localhost:8000/api/v1/health

# 4. Check database
docker exec intelliattend-postgres-local psql -U intelliattend -d intelliattend_school -c "\dt"

# 5. Check logs
docker compose -f docker-compose.local.yml logs api | tail -10
```

---

*Keep this card handy for quick reference!*
