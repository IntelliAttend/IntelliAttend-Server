# IntelliAttend School OS — Tech Stack

---

## Architecture Style

**K-12 school attendance system**, teacher-driven, real-time SmartBoard display, parent notifications.

---

## Frontend Stack

### SmartBoard Web App

**Platform:** Web (Chrome / Edge kiosk mode)  
**Framework:** Vanilla JavaScript (ES6+) + HTML5 Canvas  
**Communication:** WebSocket client (`/ws/board/{room_id}`)  
**Purpose:** Live attendance grid, period display, teacher authentication

### Faculty Mobile App (optional)

**Platform:** Android / iOS  
**Framework:** Flutter  
**Key features:** Session initiation, attendance marking, live roster view

### Admin Dashboard

**Framework:** Vanilla JavaScript (ES6+) + HTML5 CSS3  
**Roles:** Super Admin, School Admin

---

## Backend Stack

### Core Backend

**Runtime:** Python 3.11+ (FastAPI)  
**Server:** Uvicorn (production via Docker Compose, `--workers 4`)  
**Patterns:** Layered Architecture with Repository Pattern, RBAC, Dependency Injection

**Key components:**
| Service | Path | Responsibility |
|---------|------|----------------|
| Auth Service | `services/auth/` | Registration, login, OTP |
| Attendance | `services/attendance/` | Teacher session management, record keeping |
| Academic | `services/academic/` | Period timetable, room assignment |
| System | `services/system/` | WebSocket manager, heartbeat monitoring |

### Real-Time Engine

| Tech | Purpose |
|------|---------|
| WebSockets (`/ws/`) | Live roster push to SmartBoards, faculty session status |
| Redis Pub/Sub | WebSocket backplane for multi-worker broadcast |

---

## Authentication & Identity

| Layer | Technology |
|-------|------------|
| Identity Provider | Firebase Authentication |
| Session Auth | JWT (short-lived) + Firebase ID tokens |
| RBAC | `role_checker` dependency on every protected route |

**Roles:** Super Admin → School Admin → Teacher → Board

---

## Database & Storage

| System | Purpose |
|--------|---------|
| PostgreSQL | Primary database — all attendance, timetable, user data |
| Redis | Fast cache — session state, WebSocket backplane |
| Cloud Storage | Student photos, teacher images, reports (PDF/CSV) |

---

## Deployment & Infrastructure

| Component | Technology |
|-----------|------------|
| Backend | Python FastAPI + Uvicorn |
| Database | PostgreSQL 16 (local MacBook for dev) |
| Cache | Redis (optional, local) |
| Monitoring | Prometheus + Grafana |
| Notifications | Firebase Cloud Messaging (FCM) |

---

## Key Security Features

- JWT + Firebase Auth for all API access
- RBAC on every protected route
- Audit logging for all attendance operations
