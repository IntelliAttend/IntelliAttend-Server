# Disaster Recovery Runbook

**Objective**: Recover IntelliAttend from any failure scenario.
**RPO**: 1 hour · **RTO**: 30 minutes

---

## 1. PostgreSQL Recovery

### Backup (automated)

A cron job runs daily at 02:00 AM:

```bash
# crontab entry
0 2 * * * /opt/intelliattend/backend/scripts/pg_backup.sh
```

Backups are stored in `backend/backups/intelliattend_YYYYMMDD_HHMMSS.sql.gz`
with **7-day retention**.

Manual backup:
```bash
./backend/scripts/pg_backup.sh
```

### Restore

```bash
./backend/scripts/pg_restore.sh backend/backups/intelliattend_20260626_020000.sql.gz
```

This drops existing tables and recreates them from the backup.

### Corruption Recovery

1. Stop the backend: `docker compose -f docker-compose.prod.yml down titan-backend`
2. Identify the latest clean backup: `ls -t backend/backups/ | head -1`
3. Restore: `./backend/scripts/pg_restore.sh backend/backups/<latest>`
4. Restart: `docker compose -f docker-compose.prod.yml up -d titan-backend`
5. Verify: `curl http://localhost:8000/api/v1/health`

### Accidental Deletion Recovery

1. Stop all writes: `docker compose -f docker-compose.prod.yml down titan-backend`
2. Restore from latest backup (same as corruption recovery)
3. Restart backend

---

## 2. Redis Rebuild

Redis is a cache and real-time backplane. All persistent data lives in PostgreSQL.

### Cache Loss

Redis automatically recovers from AOF/RDB if configured. If not:
- The system falls back to PostgreSQL queries (slower but functional)
- Cache re-populates naturally as users interact

### Session Recovery

Redis keys are ephemeral. On Redis restart:
1. Active sessions will be re-created on next faculty ignition
2. The `session:{id}` HSET is reconstructed from PostgreSQL on demand
3. `ActiveSessionsService.create_active_session()` repopulates from PG data

Manual session rebuild:
```python
# Call from Django shell or admin endpoint
await ActiveSessionsService.create_active_session(
    session_id=session_id,
    class_id=section_id,
    room_id=room_id,
    subject_id=subject_id,
    faculty_id=faculty_id,
    expected_count=count,
    session_secret=secret,
)
```

### Room Recovery

Redis Pub/Sub rooms (`board:{board_id}`, `attendance:{session_id}`):
- Rooms are ephemeral — created on WebSocket connect
- On Redis restart, connected clients must reconnect to re-establish rooms
- `GET /api/v1/board/active-session` returns the current session for auto-join

---

## 3. WebSocket Recovery

### Server Restart

When the server restarts:
1. **SmartBoard clients** detect disconnect, implement exponential backoff, reconnect
2. On reconnect, the server calls `GET /api/v1/board/active-session` to discover the active session
3. The board auto-joins the `attendance:{session_id}` room (`unified_ws.py:522-541`)
4. **Faculty clients** reconnect and re-subscribe to their rooms

### Room Rebuild

After a full restart:
1. Redis rooms are empty — all clients reconnect and re-join
2. Active sessions in PostgreSQL are re-cached in Redis on first access
3. `GET /api/v1/ws/status` shows current connected clients and rooms

---

## 4. SmartBoard Recovery

### Board Reconnect Flow

1. SmartBoard detects WebSocket disconnect
2. Flutter client implements exponential backoff (1s, 2s, 4s, 8s, max 30s)
3. Board requests new WS ticket: `POST /api/v1/board/websocket/ticket`
4. Board connects with ticket: `ws://host/ws?ticket=<ticket>`
5. Server auto-joins active session from Redis: `board:session:{board_id}`
6. Board receives `board_connected` or full sync payload

### Verifying Board Connectivity

```bash
# Check if board is connected
curl http://localhost:8000/api/v1/ws/status
# Expected: board_count >= 1 for each active board
```

---

## 5. Faculty Recovery

### recoverState()

When a faculty client reconnects:
1. Client calls `GET /api/v1/session/current-state` — always the source of truth
2. Returns: `{active_sessions, faculty_id, server_time}`
3. Faculty re-joins their attendance room via WebSocket
4. SmartBoard pushes latest `student_verified` events

### Verifying Faculty State

```bash
# Simulate a faculty state recovery
curl -H "Authorization: Bearer <token>" http://localhost:8000/api/v1/session/current-state
```

---

## 6. Student Recovery

### recoverState()

Students don't maintain persistent WS connections in School OS mode.
Recovery is implicit:
1. Student opens app → fetches latest attendance from PostgreSQL
2. GET `/api/v1/attendance/history` returns canonical record
3. No WebSocket reconnection needed

---

## 7. Full-Stack Restore

In the event of total server failure:

1. **Provision**: New Linux server with Docker
2. **Deploy**: `docker compose -f docker-compose.prod.yml up -d`
3. **Restore DB**: `./backend/scripts/pg_restore.sh <latest backup>`
4. **Verify**: `curl http://localhost:8000/api/v1/health`
5. **Update DNS**: Point to new server IP

---

## 8. Contact

- Primary SRE: [Name]
- Infra Support: [Handle]
