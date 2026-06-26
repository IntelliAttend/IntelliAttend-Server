# IntelliAttend School OS

**FastAPI + PostgreSQL backend** for K-12 school attendance management with **SmartBoard live display**, **teacher-led attendance marking**, **period-based timetable**, and **parent notification** support.

**Branches:** `school-dev` (active development) · `school-main` (production)

---

## What is IntelliAttend School OS?

A school operating system built for **K-12 schools** where students do not carry phones, teachers manage attendance per period, SmartBoards display live classroom status, and parents receive automatic attendance reports.

**Core workflows:**

- **Period-based timetable** — fixed daily schedule of periods; teachers move between rooms, students stay in homeroom
- **Teacher marks attendance** — via SmartBoard touch or faculty phone; bulk mark present, then mark absentees
- **SmartBoard live display** — shows current period, class roster, attendance status, teacher verification
- **Parent notifications** — automatic SMS/email alerts for absent students each period
- **Reporting** — daily registers, monthly summaries, term-wise reports, education department exports

---

## Quick Start (Development)

```bash
cd backend
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # edit with school database credentials
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

Swagger at `http://localhost:8000/docs`.

---

## Project Layout

```
backend/
├── app/
│   ├── api/v1/          # Routes: faculty, board, session, timetable
│   ├── core/            # Config, database, redis, observability
│   ├── repositories/    # Data access layer (SQLAlchemy)
│   ├── services/        # Business logic (academic, attendance, auth)
│   │   ├── attendance/  # Teacher session management, records
│   │   ├── academic/    # Timetable, periods, room assignment
│   │   ├── auth/        # Registration, login, OTP
│   │   └── system/      # WebSocket manager, heartbeat monitor
│   ├── schemas/         # Pydantic models
│   └── utils/           # QR, TOTP, helpers
├── scripts/             # ensure_admin.py
├── config/              # Firebase credentials
└── main.py
```

---

## Architecture

- **PostgreSQL primary** — all attendance, timetable, and profile data
- **WebSocket real-time** — SmartBoard receives live period/roster updates, faculty receives session status
- **Teacher-driven flow** — teacher authenticates, selects subject/period, marks attendance on SmartBoard or phone
- **Firebase** — Authentication only + FCM for push notifications to teachers and parents
- **Offline-capable SmartBoard** — caches current period roster locally, syncs when connectivity returns

---

## School Features

| Feature | Description |
|---------|-------------|
| Period Timetable | Fixed daily periods, teacher-subject assignment per class |
| Homeroom Management | Each class assigned to a room, class teacher oversees |
| SmartBoard Display | Live period, roster, attendance grid, QR for teacher login |
| Teacher Attendance Mark | Bulk mark / individual mark with late/absent reason codes |
| Parent Notifications | SMS/email for absent students automatically |
| Daily Register | Per-class daily attendance summary |
| Term Reports | Periodic reports for parents and education department |
| Education Dept Export | Standardized data export for compliance |

---

## Documentation

Full documentation index at [docs/index.md](docs/index.md).

---

## Testing

```bash
cd backend
pytest tests/ -v
```
