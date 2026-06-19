# Database Documentation

## PostgreSQL (Primary - IntelliAttend Server)

> **🔴 CRITICAL CONFIG:** If you're reading this because auth/login/OTP requests are failing with 401s or "relation does not exist" errors, skip to [Troubleshooting](#postgresql-troubleshooting) below.

### Architecture

The server connects to PostgreSQL via a `DATABASE_URL` in `backend/.env`. There are **two PostgreSQL instances** in the development environment:

| Instance | Port | Tables | When to use |
|----------|------|--------|-------------|
| **Local** (runs natively on Mac) | `5432` | ~17 (basic) | Schema work, offline dev, alembic migrations |
| **Remote** (developer server `192.168.0.11`) | `15433` via SSH tunnel | 30 (full) | Testing smart board, mobile apps, real data |

### Connection Details

- **User:** `intelliattend`
- **Password:** `intelliattend_dev`
- **Database:** `intelliattend`
- **SSH Tunnel Command:**
  ```bash
  ssh -L 15433:localhost:5432 anji@192.168.0.11
  ```

### Which Database Has What

**Local DB (`:5432`) is missing these tables:**
- `board_profiles` — no smart board registrations
- `board_heartbeats` — no board telemetry
- `board_drift_logs` — no drift history
- `otp_verifications` — no OTP flow
- `audit_logs` — no audit trail
- `security_events` — no security events
- Various other supporting tables

**Remote DB (`:15433`) has all 30 tables** with real user data, board profiles, device registrations, and attendance records.

### Choosing the Right Port

If you change the port in `.env`, **restart the server** (`pkill -f gunicorn && ./start.sh`).

### PostgreSQL Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| `POST /device/register/login` → **401** | Server on local DB (`:5432`) — board profile doesn't exist | Switch to `:15433`, restart |
| `relation "otp_verifications" does not exist` | Same — local DB missing OTP table | Switch to `:15433`, restart |
| `POST /faculty/sync` → **401** | User `auth_status` not `active`, or DB port wrong | Check port + run `UPDATE users SET auth_status='active' WHERE ...` |
| `GET /student/hydrate` → **400** | `section_id` missing in student profile | Check `student_profiles.section_id` for that user |
| Everything was working then stopped | Server restarted with wrong port | Check `.env` `DATABASE_URL`, restart |

---

## Firestore (Legacy)

IntelliAttend previously used **Google Cloud Firestore** (NoSQL). Migration to PostgreSQL is in progress. The Firestore docs below are kept for reference but most active development targets PostgreSQL.

---

## Technology Stack

- **Database:** Google Cloud Firestore (NoSQL Document Database)
- **SDK:** `firebase-admin` (Python)
- **Client:** `google.cloud.firestore.AsyncClient` (async/await)
- **Data Access:** Repository Pattern (see `/backend/app/repositories/`)

---

## Collections

### 1. `users`

**Purpose:** Stores all user accounts (students, faculty, admins)

**Document ID:** Email address or auto-generated ID

**Schema:**
```json
{
  "id": "string (document ID)",
  "email": "string (unique)",
  "name": "string",
  "role": "student | faculty | admin",
  "password_hash": "string (pbkdf2_sha256)",
  "phone_number": "string (optional)",
  "created_at": "timestamp",
  "updated_at": "timestamp"
}
```

**Indexes:**
- Single field: `email` (ASC)
- Single field: `role` (ASC)
- Composite: `email` (ASC) + `role` (ASC)

**Access Patterns:**
- Get user by email and role
- Get user by ID
- Authentication queries

---

### 2. `students`

**Purpose:** Extended student information

**Document ID:** Student roll number (e.g., "23N31A6645")

**Schema:**
```json
{
  "roll_number": "string (document ID)",
  "email": "string",
  "name": "string",
  "section_id": "string (reference to sections)",
  "class_id": "string",
  "department": "string",
  "year": "number",
  "phone_number": "string",
  "emergency_contact_name": "string",
  "emergency_contact_phone": "string",
  "emergency_contact_relationship": "string",
  "created_at": "timestamp",
  "status": "active | suspended | graduated"
}
```

**Indexes:**
- Single field: `email` (ASC)
- Single field: `section_id` (ASC)
- Composite: `section_id` (ASC) + `status` (ASC)

**Access Patterns:**
- Get student by roll number
- Get students by section
- Resolve roll number to email

---

### 3. `sessions`

**Purpose:** Attendance session records

**Document ID:** Auto-generated

**Schema:**
```json
{
  "id": "string (auto-generated)",
  "faculty_id": "string",
  "faculty_name": "string",
  "course_id": "string",
  "course_name": "string",
  "section_id": "string",
  "class_id": "string",
  "room_id": "string (reference to rooms)",
  "slot_id": "string (optional)",
  "status": "active | ended | cancelled",
  "created_at": "timestamp",
  "started_at": "timestamp",
  "ended_at": "timestamp (nullable)",
  "expected_latitude": "number",
  "expected_longitude": "number",
  "expected_radius_meters": "number",
  "calibration_mode": "boolean",
  "total_students_present": "number",
  "total_students_enrolled": "number"
}
```

**Indexes:**
- Single field: `faculty_id` (ASC) + `created_at` (DESC)
- Single field: `section_id` (ASC) + `created_at` (DESC)
- Single field: `status` (ASC) + `created_at` (DESC)
- Composite: `faculty_id` (ASC) + `status` (ASC)

**Access Patterns:**
- Get active sessions by faculty
- Get sessions by section
- Historical session queries

---

### 4. `ActiveSessions`

**Purpose:** Real-time active sessions with QR tokens

**Document ID:** Session ID (matches `sessions` collection)

**Schema:**
```json
{
  "session_id": "string (document ID)",
  "faculty_id": "string",
  "room_id": "string",
  "current_token": "string (IATT::base64::signature)",
  "current_token_generated_at": "timestamp",
  "current_token_expires_at": "timestamp",
  "current_token_sequence": "number",
  "status": "active | expired",
  "created_at": "timestamp",
  "last_rotation_at": "timestamp",
  "rotation_count": "number"
}
```

**Indexes:**
- Single field: `faculty_id` (ASC)
- Single field: `status` (ASC)

**Access Patterns:**
- Get active session by ID
- Get all active sessions (for scheduler)
- Token rotation queries

---

### 5. `student_attendance`

**Purpose:** Individual attendance records

**Document ID:** Auto-generated

**Schema:**
```json
{
  "id": "string (auto-generated)",
  "student_id": "string",
  "session_id": "string (reference to sessions)",
  "status": "present | suspicious | rejected",
  "trust_score": "number (0-100)",
  "trust_qr_score": "number",
  "trust_gps_score": "number",
  "trust_wifi_score": "number",
  "trust_ble_score": "number",
  "trust_gps_distance": "number (meters)",
  "trust_flags": ["string array (e.g., LOW_GPS_ACCURACY)"],
  "marked_at": "timestamp",
  "location_gps_latitude": "number",
  "location_gps_longitude": "number",
  "location_gps_accuracy": "number",
  "location_wifi_bssid": "string",
  "location_bluetooth_beacons": ["array of beacon UUIDs"]
}
```

**Indexes:**
- Composite: `student_id` (ASC) + `session_id` (ASC) [UNIQUE]
- Composite: `session_id` (ASC) + `marked_at` (DESC)
- Composite: `student_id` (ASC) + `marked_at` (DESC)
- Single field: `status` (ASC)

**Access Patterns:**
- Check duplicate attendance
- Get session attendance list
- Get student attendance history

---

### 6. `device_bindings`

**Purpose:** Student device registration (BYOD security)

**Document ID:** Student ID

**Schema:**
```json
{
  "student_id": "string (document ID)",
  "device_fingerprint_hash": "string (SHA-256)",
  "device_manufacturer": "string",
  "device_model": "string",
  "device_os_version": "string",
  "device_app_version": "string",
  "registered_at": "timestamp",
  "status": "active | pending_approval | suspended",
  "pending_device_hash": "string (nullable)",
  "change_requested_at": "timestamp (nullable)"
}
```

**Indexes:**
- Single field: `status` (ASC)

**Access Patterns:**
- Get device binding by student ID
- Verify device fingerprint
- List pending device changes

---

### 7. `rooms`

**Purpose:** Classroom/location information

**Document ID:** Room identifier (e.g., "CI-BLOCK-301")

**Schema:**
```json
{
  "room_id": "string (document ID)",
  "name": "string",
  "building": "string",
  "floor": "number",
  "capacity": "number",
  "latitude": "number",
  "longitude": "number",
  "campus_id": "string",
  "wifi_bssids": ["array of registered BSSIDs"],
  "wifi_ssids": ["array of registered SSIDs"],
  "ble_uuids": ["array of beacon UUIDs"],
  "smartboard_id": "string",
  "wifi_router_id": "string",
  "bluetooth_beacon_id": "string",
  "status": "active | maintenance | disabled"
}
```

**Indexes:**
- Single field: `building` (ASC)
- Single field: `status` (ASC)

---

### 8. `security_audit_log`

**Purpose:** Security events and audit trail

**Document ID:** Auto-generated

**Schema:**
```json
{
  "event_type": "string (e.g., DEVICE_MISMATCH, SUSPICIOUS_ATTENDANCE)",
  "student_id": "string",
  "session_id": "string (optional)",
  "severity": "INFO | WARNING | CRITICAL",
  "metadata": {
    "any": "additional context"
  },
  "timestamp": "timestamp",
  "ip_address": "string (optional)"
}
```

**Indexes:**
- Composite: `student_id` (ASC) + `timestamp` (DESC)
- Composite: `severity` (ASC) + `timestamp` (DESC)
- Single field: `event_type` (ASC) + `timestamp` (DESC)

---

## Required Composite Indexes

### Critical Indexes (Manual Creation Required)

Firebase automatically creates single-field indexes, but composite indexes must be created manually:

```bash
# 1. users: email + role
gcloud firestore indexes composite create \
  --collection-group=users \
  --field-config field-path=email,order=ascending \
  --field-config field-path=role,order=ascending

# 2. student_attendance: student_id + session_id (UNIQUE)
gcloud firestore indexes composite create \
  --collection-group=student_attendance \
  --field-config field-path=student_id,order=ascending \
  --field-config field-path=session_id,order=ascending

# 3. student_attendance: session_id + marked_at
gcloud firestore indexes composite create \
  --collection-group=student_attendance \
  --field-config field-path=session_id,order=ascending \
  --field-config field-path=marked_at,order=descending

# 4. sessions: faculty_id + status
gcloud firestore indexes composite create \
  --collection-group=sessions \
  --field-config field-path=faculty_id,order=ascending \
  --field-config field-path=status,order=ascending
```

**Alternative:** Create via Firebase Console → Firestore → Indexes tab

---

## Data Access Pattern

### Repository Layer

All database access goes through repository classes (never direct Firestore calls in services):

```python
# ❌ BAD: Direct Firestore in services
db = firestore.client()
doc = db.collection('users').document(user_id).get()

# ✅ GOOD: Repository pattern
user_repo = UserRepository()
user = await user_repo.get_by_id(user_id)
```

**Repository Classes:**
- `BaseRepository` - Generic CRUD operations
- `UserRepository` - User queries
- `StudentRepository` - Student queries
- `SessionRepository` - Session management
- `AttendanceRepository` - Attendance records
- `DeviceRepository` - Device bindings

See `/backend/app/repositories/` for implementations.

---

## Data Retention Policies

| Collection | Retention | Notes |
|------------|-----------|-------|
| `users` | Indefinite | Archived on graduation |
| `students` | Indefinite | Marked as graduated |
| `sessions` | 2 years | Historical analysis |
| `student_attendance` | 2 years | Compliance requirement |
| `security_audit_log` | 1 year | Security compliance |
| `ActiveSessions` | Auto-cleanup | Expired after 24 hours |

---

## Migration from PostgreSQL

**Previous:** PostgreSQL with SQLAlchemy + Alembic
**Current:** Firestore with AsyncClient + Repository Pattern

**Breaking Changes:**
- No SQL queries - use Firestore queries
- No joins - denormalize data
- No transactions across collections (limited to 500 documents)
- Async/await required for all operations

---

## Performance Optimization

### Best Practices

1. **Batch Reads:** Use `get_all()` for multiple documents
2. **Query Optimization:** Create composite indexes for common queries
3. **Denormalization:** Store frequently accessed data redundantly
4. **Pagination:** Use `.limit()` and `.offset()` for large result sets
5. **Avoid `.stream()`:** Use `.get()` when possible (fewer round trips)

### Monitoring

```python
# Log slow queries
import time
start = time.time()
result = await repo.find_many(filters)
duration = time.time() - start
if duration > 1.0:
    logger.warning(f"Slow query: {duration:.2f}s")
```

---

## Backup & Recovery

**Automated Backups:** Enabled via Firebase Console
**Frequency:** Daily
**Retention:** 30 days
**Location:** Same region as Firestore database

**Manual Export:**
```bash
gcloud firestore export gs://[BUCKET_NAME] \
  --collection-ids=users,students,student_attendance
```

---

## Security Rules

Firestore security rules are defined in `firestore.rules`:

```javascript
service cloud.firestore {
  match /databases/{database}/documents {
    // Users can only read their own data
    match /users/{userId} {
      allow read: if request.auth.uid == userId;
      allow write: if request.auth.uid == userId;
    }

    // Students can only read their own attendance
    match /student_attendance/{docId} {
      allow read: if request.auth.uid == resource.data.student_id;
      allow create: if request.auth.uid == request.resource.data.student_id;
    }

    // Faculty can manage sessions
    match /sessions/{sessionId} {
      allow read: if true; // Public read
      allow create, update: if request.auth.token.role == 'faculty';
    }
  }
}
```

**Note:** Backend uses Admin SDK which bypasses security rules.

---

## Troubleshooting

### Common Issues

**Issue:** "Missing index" error
**Solution:** Create composite index as shown above

**Issue:** "Deadline exceeded" on queries
**Solution:** Add indexes, reduce query complexity, or paginate

**Issue:** "Permission denied"
**Solution:** Check security rules or Admin SDK initialization

---

## Contact

For database questions: See [CONTRIBUTING.md](../../CONTRIBUTING.md)
