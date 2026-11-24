# Operational Runbook

**Date:** July 22, 2026
**Auditor:** Engineering Validation Program (EVP) — Stage 4
**Purpose:** Step-by-step incident response for operators. One runbook per failure scenario.

---

## Runbook #1: Redis Down

### Detection
```bash
redis-cli -a 'OZVq187qr5y5ryD0XRhBpMeO3Um87' ping
# Expected: PONG
# If fails: Redis is down

curl -s http://localhost:8000/health/ready | jq .dependencies.redis
# Expected: "ready"
# If "down": Redis is down
```

### Impact
- **Complete:** All cached sessions lost; QR fast-path fails
- **Partial:** New sessions work (rebuild cache); existing sessions degrade to PG-only
- **Duration:** Until Redis restarts (~2s with systemd)

### Steps
```bash
# 1. Check Redis status
systemctl status redis-server

# 2. Check Redis logs
journalctl -u redis-server --since "5 minutes ago"

# 3. Restart Redis
systemctl restart redis-server

# 4. Verify Redis is running
redis-cli -a 'OZVq187qr5y5ryD0XRhBpMeO3Um87' ping

# 5. Check key count
redis-cli -a 'OZVq187qr5y5ryD0XRhBpMeO3Um87' dbsize

# 6. Verify backend can connect
curl -s http://localhost:8000/health/ready | jq .dependencies.redis
```

### Expected Behaviour
- Redis restarts in ~2s
- All cached session keys lost (rebuilt on new session creation)
- Backend continues operating (PG fallback)
- No data loss

### Verification
```bash
# Redis is responsive
redis-cli -a 'OZVq187qr5y5ryD0XRhBpMeO3Um87' ping

# Backend health check passes
curl -s http://localhost:8000/health/ready | jq .status
# Expected: "ready"

# Can create a new session (rebuilds cache)
curl -X POST http://localhost:8000/api/v1/session/create \
  -H "Authorization: Bearer <faculty_jwt>" \
  -H "Content-Type: application/json" \
  -d '{"faculty_id":"test","course_id":"test"}'
```

---

## Runbook #2: PostgreSQL Down

### Detection
```bash
pg_isready -h localhost -U intendiattend -d intendiattend_school
# Expected: accepting connections
# If fails: PostgreSQL is down

curl -s http://localhost:8000/health/ready | jq .dependencies.postgres
# Expected: "ready"
# If "down": PostgreSQL is down
```

### Impact
- **Complete:** All API endpoints fail; no reads or writes possible
- **Duration:** Until PostgreSQL restarts (~10-30s)

### Steps
```bash
# 1. Check PostgreSQL status
systemctl status postgresql

# 2. Check PostgreSQL logs
journalctl -u postgresql --since "5 minutes ago"

# 3. Check disk space (common cause)
df -h /var/lib/postgresql

# 4. Check for lock contention
sudo -u postgres psql -d intendiattend_school -c "SELECT pid, state, query FROM pg_stat_activity WHERE state != 'idle';"

# 5. Restart PostgreSQL
systemctl restart postgresql

# 6. Verify PostgreSQL is running
pg_isready -h localhost

# 7. Verify backend can connect
curl -s http://localhost:8000/health/ready | jq .dependencies.postgres
```

### Expected Behaviour
- PostgreSQL restarts in ~10-30s (WAL recovery)
- All API endpoints return 500 during outage
- WebSocket connections may timeout
- No data loss (WAL ensures durability)

### Verification
```bash
# PostgreSQL is accepting connections
pg_isready -h localhost

# Can query the database
sudo -u postgres psql -d intendiattend_school -c "SELECT COUNT(*) FROM users;"

# Backend health check passes
curl -s http://localhost:8000/health/ready | jq .status
```

---

## Runbook #3: Backend Container Crash

### Detection
```bash
docker ps | grep intelliattend-backend
# Expected: Up (healthy)
# If missing or restarting: Container is down

docker inspect intelliattend-backend --format '{{.State.Status}}'
# Expected: "running"
```

### Impact
- **Complete:** All API endpoints fail; WebSocket connections lost
- **Duration:** Until container restarts (~5-10s with auto-restart)

### Steps
```bash
# 1. Check container status
docker ps -a | grep intelliattend-backend

# 2. Check container logs
docker logs intelliattend-backend --tail 50

# 3. Check if container is restarting
docker inspect intelliattend-backend --format '{{.RestartCount}}'

# 4. Restart container (if not auto-restarting)
docker restart intelliattend-backend

# 5. Wait for container to be healthy
sleep 10
docker ps | grep intelliattend-backend

# 6. Verify health check
curl -s http://localhost:8000/health
```

### Expected Behaviour
- Container restarts automatically (restart: unless-stopped)
- Backend re-initializes in ~5-10s
- All background tasks restart
- Boards auto-reconnect via /session/active/{room_id}
- No data loss (PG + Redis survive)

### Verification
```bash
# Container is running
docker ps | grep intelliattend-backend

# Health check passes
curl -s http://localhost:8000/health | jq .status

# WebSocket status shows connections
curl -s http://localhost:8000/ws/status | jq .sockets_connected
```

---

## Runbook #4: Session Stuck in ACTIVE

### Detection
```bash
# Check for stale sessions
sudo -u postgres psql -d intendiattend_school -c \
  "SELECT id, status, created_at, ended_at FROM attendance_sessions WHERE status='active' ORDER BY created_at DESC;"

# Check session expiry scanner logs
docker logs intelliattend-backend --tail 100 | grep -i "session expiry"
```

### Impact
- **Medium:** Board can't start new session in same room
- **Duration:** Until manually ended or auto-expiry scanner catches it (5min)

### Steps
```bash
# 1. Identify stale session
sudo -u postgres psql -d intendiattend_school -c \
  "SELECT id, status, created_at, slot_id FROM attendance_sessions WHERE status='active';"

# 2. Check if session's slot is current
# (Look at slot_id and compare with timetable)

# 3. Manually end session via API
curl -X POST http://localhost:8000/api/v1/session/{session_id}/end \
  -H "Authorization: Bearer <admin_jwt>"

# 4. Or wait for auto-expiry scanner (runs every 5 minutes)
# Logs: "Session expiry: auto-closed N stale session(s)"
```

### Expected Behaviour
- Session ends; Redis keys cleaned up
- Board returns to idle state
- Faculty can create new session

### Verification
```bash
# Session is CLOSED
sudo -u postgres psql -d intendiattend_school -c \
  "SELECT id, status, ended_at FROM attendance_sessions WHERE id='{session_id}';"

# Redis keys cleaned
redis-cli -a 'OZVq187qr5y5ryD0XRhBpMeO3Um87' exists active_session:{session_id}
# Expected: 0
```

---

## Runbook #5: SmartBoard Offline

### Detection
- Faculty app shows "Board Offline" indicator
- `/ws/status` shows 0 board connections
- Board presence key expired in Redis

```bash
# Check board presence
redis-cli -a 'OZVq187qr5y5ryD0XRhBpMeO3Um87' keys 'presence:board:*'

# Check WebSocket status
curl -s http://localhost:8000/ws/status | jq .breakdown.boards
```

### Impact
- **Low:** Faculty can't see live attendance; board can't mark attendance
- **Duration:** Until board reconnects or is restarted

### Steps
```bash
# 1. Check if board was recently connected
redis-cli -a 'OZVq187qr5y5ryD0XRhBpMeO3Um87' keys 'presence:board:*'

# 2. Check backend logs for board disconnect
docker logs intelliattend-backend --tail 50 | grep -i "board.*offline\|board.*disconnect"

# 3. On the board device:
#    - Check network connectivity
#    - Restart SmartBoard app
#    - Verify board can reach server

# 4. Board will auto-recover:
#    - GET /session/active/{room_id} → recovers session
#    - POST /websocket/ticket → gets new auth
#    - WS connect → joins attendance room
```

### Expected Behaviour
- Board reconnects automatically
- Session context recovered from PG
- Faculty sees "Board Online" again

### Verification
```bash
# Board presence key exists
redis-cli -a 'OZVq187qr5y5ryD0XRhBpMeO3Um87' keys 'presence:board:*'

# WebSocket status shows board connection
curl -s http://localhost:8000/ws/status | jq .breakdown.boards
# Expected: >= 1
```

---

## Runbook #6: OTP Verification Failures

### Detection
- Board shows "Invalid OTP" error
- Faculty can't ignite session

```bash
# Check session status
sudo -u postgres psql -d intendiattend_school -c \
  "SELECT id, status, otp_hash, otp_expires_at FROM attendance_sessions WHERE status='igniting';"

# Check OTP expiry
# otp_expires_at should be in the future
```

### Impact
- **Medium:** Can't start session; board stays idle

### Steps
```bash
# 1. Check if session exists and is in IGNITING state
sudo -u postgres psql -d intendiattend_school -c \
  "SELECT id, status, otp_expires_at FROM attendance_sessions WHERE status='igniting';"

# 2. Check if OTP has expired
# Compare otp_expires_at with current time

# 3. If OTP expired, create new session
# Faculty app: tap "Start Session" again → new OTP generated

# 4. If session is stuck, check for errors
docker logs intelliattend-backend --tail 50 | grep -i "otp\|verify"
```

### Expected Behaviour
- New session created with fresh OTP
- Board enters new OTP → succeeds
- Session transitions to ACTIVE

### Verification
```bash
# New session is ACTIVE
sudo -u postgres psql -d intendiattend_school -c \
  "SELECT id, status FROM attendance_sessions WHERE status='active' ORDER BY created_at DESC LIMIT 1;"
```

---

## Runbook #7: WebSocket Connection Storm

### Detection
```bash
# Check WebSocket status
curl -s http://localhost:8000/ws/status | jq .sockets_connected

# Check for high connection count
curl -s http://localhost:8000/ws/status | jq .rooms_active
```

### Impact
- **Medium:** High memory usage; potential OOM

### Steps
```bash
# 1. Check current connections
curl -s http://localhost:8000/ws/status

# 2. Check backend memory usage
docker stats intelliattend-backend --no-stream

# 3. If memory is high, restart backend
docker restart intelliattend-backend

# 4. Clients will auto-reconnect
# Wait 10s for reconnection storm to settle
```

### Expected Behaviour
- Backend restarts; all WS connections dropped
- Clients auto-reconnect (exponential backoff)
- Connection count returns to normal

### Verification
```bash
# Connection count is reasonable
curl -s http://localhost:8000/ws/status | jq .sockets_connected

# Memory usage is normal
docker stats intelliattend-backend --no-stream
```

---

## Runbook #8: Deployment Rollback

### Detection
- New version has bugs or regressions
- Health check fails after deployment

### Impact
- **Variable:** Depends on severity of bug

### Steps
```bash
# 1. Check current version
curl -s http://localhost:8000/health | jq .version

# 2. Check recent deployment
cd /opt/intelliattend
git log --oneline -5

# 3. Identify last known good commit
git log --oneline | head -10

# 4. Rollback to previous version
git checkout <previous_commit_hash>

# 5. Rebuild and restart
docker-compose -f docker-compose.prod.yml down
docker-compose -f docker-compose.prod.yml build --no-cache
docker-compose -f docker-compose.prod.yml up -d

# 6. Verify rollback
curl -s http://localhost:8000/health | jq .version
```

### Expected Behaviour
- Previous version deployed
- All services restart
- Health check passes with old version

### Verification
```bash
# Version matches previous
curl -s http://localhost:8000/health | jq .version

# Health check passes
curl -s http://localhost:8000/health | jq .status
```

---

## Scheduled Security Review (quarterly)

Run at the start of each quarter and record the date/owner here. See
`docs/architecture/ENVIRONMENT_SEPARATION.md` for the environment matrix.

- [ ] Rotate the **production** Firebase admin key: create new key → update
      GitHub secret `FIREBASE_CREDENTIALS_PROD` → deploy → verify auth/FCM →
      revoke the old key.
- [ ] Rotate dev and staging Firebase keys the same way.
- [ ] Rotate R2 credentials (`R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`,
      `R2_SECRET_ACCESS_KEY`) and update the GitHub secrets.
- [ ] Review GitHub org members, teams, and repo collaborators — confirm
      mobile-app access is limited to the `mobile-apps` team and that no one
      has unintended write/admin access.
- [ ] Verify key files on the droplet are mode `0600`
      (`ls -l /opt/intelliattend/backend/serviceAccountKey.json` and the
      staging equivalent).
- [ ] Run `python3 scripts/audit_environment_separation.py` (also runs in CI).
- [ ] Confirm dev/staging databases contain **synthetic data only** — no
      production dump or real student/faculty rows.
- [ ] Confirm production backups exist in `/root/db-backups` and old ones are
      removed after 7 days.

---

## Emergency Contacts

| Role | Contact | When to Call |
|---|---|---|
| Backend Lead | [Name] | API/Server issues |
| Infra Lead | [Name] | Docker/PostgreSQL/Redis issues |
| SmartBoard Lead | [Name] | Board connectivity issues |
| Admin | [Name] | Escalation |

---

## Post-Incident Checklist

After every incident:
1. Document what happened
2. Document root cause
3. Document fix applied
4. Update this runbook if needed
5. Add regression test if applicable
6. Update monitoring/alerting if needed
