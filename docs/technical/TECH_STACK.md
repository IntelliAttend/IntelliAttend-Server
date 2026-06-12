# IntelliAttend — Tech Stack

---

## Architecture Style

**Cloud-native, multi-tenant SaaS, event-driven**

Core principles: zero-trust security, tenant isolation, mobile-first, fail-safe design.

---

## Frontend Stack

### Student Mobile App

**Platform:** Android (Primary), iOS (Phase 2)  
**Framework:** Flutter  
**Key APIs:** Camera, GPS/Location, Biometric (local_auth), Google Play Integrity  
**Security:** Device integrity check, biometric auth, root/emulator detection

### Faculty Mobile App

**Platform:** Android / iOS  
**Framework:** Flutter  
**Key features:** Session initiation, OTP generation, live attendance view

### SmartBoard Web App

**Platform:** Web (Chrome / Edge kiosk mode)  
**Framework:** Vanilla JavaScript (ES6+) + HTML5 Canvas  
**Communication:** WebSocket client (`/ws/board/{room_id}`)  
**Purpose:** Display rotating QR (pushed every 5s via WebSocket), live seating grid

### Admin Dashboards

**Framework:** Vanilla JavaScript (ES6+) + HTML5 CSS3  
**Roles:** Super Admin (full system control), College Admin (per-college management)

---

## Backend Stack

### Core Backend

**Runtime:** Python 3.11+ (FastAPI)  
**Server:** Uvicorn (production via Docker Compose, `--workers 4`)  
**Patterns:** Layered Architecture with Repository Pattern, RBAC, Dependency Injection

**Key components:**
| Service | Path | Responsibility |
|---------|------|----------------|
| Auth Service | `services/auth/` | Registration, login, OTP, device binding |
| Attendance | `services/attendance/` | Trust scoring, scan validation, pending audit |
| Academic | `services/academic/` | Timetable hydration, schedule lookup |
| Monitoring | `services/monitoring/` | Redis warming cron, health checks |

### Real-Time Engine

| Tech | Purpose |
|------|---------|
| WebSockets (`/ws/`) | QR rotation push (every 5s), live broadcast to SmartBoards |
| Redis Pub/Sub | WebSocket backplane for multi-worker broadcast |
| Firestore listeners | Seating grid updates, session status changes (client-side) |

---

## Authentication & Identity

| Layer | Technology |
|-------|------------|
| Identity Provider | Firebase Authentication |
| Session Auth | JWT (short-lived) + Firebase ID tokens |
| Device Trust | Device fingerprint (SHA-256), Play Integrity (fail-open) |
| RBAC | `role_checker` dependency on every protected route |

**Roles:** Super Admin → College Admin → Faculty → Student

---

## Database & Storage

| System | Purpose |
|--------|---------|
| Firestore | Primary database — sessions, attendance, users, profiles, audit logs |
| Redis | Fast cache — session seeds, device rosters, TOTP validation, timetable cache |
| Cloud Storage | Student photos, faculty images, reports (PDF/CSV) |

**Redis-first reads:** Timetable hydration at 8:30 AM IST daily via `WarmingService`. Firestore fallback on cache miss.

---

## Deployment & Infrastructure

### Production (Current)

| Component | Technology |
|-----------|------------|
| Host | Linux PC (Ubuntu 24.04), Docker Compose |
| Exposure | Cloudflare tunnel (`intelliattend` → `localhost:8000`) |
| Backend container | Python FastAPI + Uvicorn (4 workers) |
| Cache | Redis container (sidecar) |
| Monitoring | Prometheus + Grafana + Loki + Promtail + GlitchTip (self-hosted Docker) |
| Domain | `intelliattend.balaseetharamanjaneyulu.com` |

### CI/CD

- **Current:** Manual `git pull` + `docker compose up -d --build` on Linux server
- **Future:** GitHub Actions workflows exist (`deploy-backend.yml`, `deploy-presence.yml`) targeting GCP Cloud Run (blocked by missing secrets)

---

## Monitoring & Observability

| Tool | Role |
|------|------|
| Prometheus | Metrics collection (request count, latency, active WebSockets, CPU/RAM) |
| Grafana | Dashboards (port 3000) |
| Loki + Promtail | Docker log aggregation |
| GlitchTip | Error tracking (Sentry-compatible, port 9000) |
| Jaeger | Distributed tracing |

---

## Key Security Features

- Rotating QR (pushed every 5s via WebSocket, HMAC-SHA256)
- TOTP with asymmetric window (client 3s, server 10s)
- Device binding via SHA-256 fingerprint
- GPS geofencing (default 50m radius)
- Nonce-based replay protection
- RBAC on every protected route
- Audit logging for all sensitive operations
