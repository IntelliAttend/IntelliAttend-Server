# Database Architecture

## Overview

IntelliAttend uses **PostgreSQL 16** as its primary database. There is exactly **one application database** with production data — everything else is auxiliary infrastructure.

---

## Database Instances

### 1. PRIMARY — IntelliAttend Application Database

This is the **only** database with real user data, attendance records, and board registrations.

| Field | Value |
|---|---|
| **Location** | `192.168.0.11` (bare-metal, systemd) |
| **Port** | `5432` |
| **Database** | `intelliattend` |
| **User** | `intelliattend` |
| **Password** | `intelliattend_dev` |
| **Tables** | 32 (see below) |
| **Auth** | `scram-sha-256` on `127.0.0.1/32` |

**Data volume:**
| Table | Rows |
|---|---|
| `users` | 378 |
| `attendance_records` | 29,325 |
| `attendance_sessions` | 510 |
| `enrollments` | 5,865 |
| `attendance_summary` | 5,865 |
| `student_profiles` | 345 |
| `faculty_profiles` | 29 |
| `courses` | 11 |
| `rooms` | 12 |
| `sections` | 5 |
| `devices` | 2 |
| `timetable_slots` | 180 |
| `audit_logs` | 4,769 |
| *(others)* | ~21 tables with supporting data |

#### Access via SSH Tunnel

The database is **not** exposed to the network. Access it through an SSH tunnel:

```bash
ssh -L 15433:localhost:5432 anji@192.168.0.11
```

Then connect to `localhost:15433`:
```
postgresql+asyncpg://intelliattend:intelliattend_dev@localhost:15433/intelliattend
```

#### Docker Connectivity

Inside Docker containers, use `host.docker.internal:15433` with the tunnel running:
```
DATABASE_URL=postgresql+asyncpg://intelliattend:intelliattend_dev@host.docker.internal:15433/intelliattend
```

The tunnel must bind `0.0.0.0` (not `127.0.0.1`) for Docker to reach it:
```bash
ssh -L 0.0.0.0:15433:localhost:5432 anji@192.168.0.11
```

---

### 2. GlitchTip — Error Tracking

A separate PostgreSQL 15 instance running in Docker exclusively for GlitchTip error tracking.

| Field | Value |
|---|---|
| **Container** | `titan-glitchtip-postgres-prod` |
| **Database** | `glitchtip` |
| **User** | `glitchtip` |
| **Purpose** | Error tracking only — no application data |

---

### 3. Local `intelliattend-db` (Development Only)

A local PostgreSQL container in `docker-compose.yml` for offline schema work and Alembic migrations. **It does NOT contain production data** and the application should not point to it for normal operation.

---

## Alembic Migrations

- Migration head: `0788e73a2cb7`
- The primary database (`192.168.0.11`) is already stamped to this head.
- Run new migrations against the primary database (via SSH tunnel, port `15433`):
  ```bash
  alembic upgrade head
  ```

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `Connection refused` on `:15433` | SSH tunnel is down | Run the SSH tunnel command above |
| `connection_lost()` during SSL | PostgreSQL not running on remote | `ssh 192.168.0.11 sudo systemctl start postgresql` |
| `relation "..." does not exist` | Pointing at wrong DB instance | Check `DATABASE_URL` port — must be `15433` |
| `FATAL: password authentication failed` | Wrong credentials | Use `intelliattend` / `intelliattend_dev` |

---

## Removed Instances

- **`intelliattend-pg`** (Docker, postgres:16-alpine) — Previously ran on `192.168.0.11` but had broken container networking. Data was migrated to the bare-metal PostgreSQL and the container was removed.
