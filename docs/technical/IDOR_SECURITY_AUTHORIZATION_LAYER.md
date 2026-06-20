# 🔒 IDOR Prevention & Authorization Layer

## Overview

Insecure Direct Object Reference (IDOR) occurs when an application exposes a direct reference to an internal object (e.g., a user ID, session ID, faculty ID) without verifying the requesting user is authorized to access that specific object.

This document defines the authorization architecture that prevents IDOR in the IntelliAttend system. Every route that references a resource by ID **must** verify the requester owns or is permitted to access that resource.

---

## Core Principle

> **Authentication proves who you are. Authorization proves what you can access.**

The system has three authorization patterns, each enforced at the route level:

| Pattern | Mechanism | Used When |
| :--- | :--- | :--- |
| **Role Gate** | `role_checker([...])` | The endpoint requires a specific role (e.g., only admin can onboard students) |
| **Ownership Gate** | Manual `current_user.id == resource_owner_id` | Users can only access their own resources (e.g., faculty views own schedule) |
| **Admin Override** | `current_user.role in ("admin", "super_admin")` skip ownership check | Admins can view any resource, non-admins are restricted to own |

---

## Authorization Patterns

### Pattern 1: `role_checker()` — Role-Based Access Control

Used for administrative and management endpoints where a specific role is required.

```python
from app.core.security import role_checker

# Only admins and super_admins can onboard students
@router.post("/students")
async def onboard_student(
    data: StudentOnboarding,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    ...
```

**File:** `backend/app/core/security.py:398`

### Pattern 2: Self-or-Admin Ownership Check

Used for endpoints where a user accesses their own data, but admins can access any.

```python
from app.core.security import get_current_user

@router.get("/faculty/{faculty_id}/summary")
async def get_faculty_summary(
    faculty_id: str,
    current_user: UserProfile = Depends(get_current_user),
):
    # Step 1: Role gate — who is allowed at all?
    if current_user.role not in ("faculty", "hod", "admin", "super_admin"):
        raise HTTPException(status_code=403, detail="Access denied.")

    # Step 2: Ownership gate — is this YOUR data?
    if current_user.role in ("faculty", "hod") \
            and current_user.id != faculty_id \
            and current_user.email != faculty_id:
        raise HTTPException(status_code=403, detail="You can only view your own analytics.")

    return await AnalyticsService.get_faculty_summary(faculty_id, days)
```

### Pattern 3: Session Ownership Verification (Shared Helper)

Used in `session.py` and `faculty.py` for session-scoped operations. A shared helper `_verify_session_ownership()` looks up the session, checks if `faculty_id` matches `current_user`, and allows admin override.

```python
async def _verify_session_ownership(session_id: str, current_user: UserProfile):
    session = await SessionService().get_session_details(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")

    if current_user.role in ("admin", "super_admin"):
        return session  # Admin override — can access any session

    session_faculty = session.get("faculty_id", "")
    if current_user.id != session_faculty \
            and current_user.email != session_faculty \
            and current_user.user_id != session_faculty:
        raise HTTPException(status_code=403, detail="You do not own this session.")

    return session
```

**Key insight:** The helper checks three fields (`id`, `email`, `user_id`) because the `faculty_id` field in sessions may store different identifier types depending on the session's origin.

### Pattern 4: Authenticated Action with Admin Override (Inline)

Used in `faculty.py` for direct operations like manual attendance marking, device unlock, and session reconciliation.

```python
# Step 1: Verify session exists
session_doc = await db.collection("sessions").document(session_id).get()
session_data = session_doc.to_dict() or {}

# Step 2: Ownership check with admin bypass
if current_user.role != "admin" \
        and session_data.get("faculty_id") != current_user.email:
    raise HTTPException(status_code=403, detail="Not your session")
```

---

## Route Authorization Map

Every route in the API is categorized below. Routes **without** auth are documented with an explicit rationale.

### `analytics.py` — 12 endpoints

| Route | Auth | Ownership Check |
| :--- | :--- | :--- |
| `GET /faculty/{id}/summary` | `get_current_user` | Faculty/HOD: own only. Admin: any. |
| `GET /faculty/{email}/stats` | `get_current_user` | Faculty/HOD: own only. Admin: any. |
| `GET /session/{id}/report` | `get_current_user` | Faculty/HOD/Admin |
| `GET /student/{id}/behavior` | `get_current_user` | Faculty/HOD/Admin |
| `GET /subject/{id}/attendance` | `get_current_user` | Faculty/HOD/Admin |
| `GET /section/{id}/trends` | `get_current_user` | Faculty/HOD/Admin |
| `GET /course/{id}/performance` | `get_current_user` | Faculty/HOD/Admin |
| `GET /heatmap` | `get_current_user` | Faculty/HOD/Admin |
| `GET /classroom/{id}/efficiency` | `get_current_user` | Admin/InfraAdmin |
| `GET /suspicious` | `get_current_user` | Admin/SuperAdmin only |
| `GET /pulse` | `get_current_user` | Admin/SuperAdmin only |
| `GET /intelligence/report` | `get_current_user` | Admin/SuperAdmin only |

### `admin.py` — 22 endpoints

| Route | Auth | Notes |
| :--- | :--- | :--- |
| `POST /institutions` | `role_checker(["super_admin"])` | Tenant creation — highest privilege |
| `POST /departments` | `role_checker(["admin", "super_admin"])` | |
| `GET /departments` | `role_checker(["admin", "super_admin"])` | |
| `POST /students` | `role_checker(["admin", "super_admin"])` | |
| `POST /faculty` | `role_checker(["admin", "super_admin"])` | |
| `GET /students` | Manual `admin/super_admin` check | Pre-existing, unchanged |
| `GET /faculty` | Manual `admin/super_admin` check | Pre-existing, unchanged |
| `POST /infrastructure/rooms` | `role_checker(["admin", "super_admin", "infrastructure_admin"])` | |
| `POST /infrastructure/blocks` | `role_checker(["admin", "super_admin", "infrastructure_admin"])` | |
| `POST /academic/sections` | `role_checker(["admin", "super_admin"])` | |
| `POST /academic/subjects` | `role_checker(["admin", "super_admin"])` | |
| `GET /snapshot` | `role_checker(["admin", "super_admin"])` | Full DB dump — highly sensitive |
| `POST /academic/assign-faculty` | `role_checker(["admin", "super_admin"])` | |
| `POST /timetable/slot` | `role_checker(["admin", "super_admin"])` | |
| `GET /timetable/master` | `role_checker(["admin", "super_admin"])` | |
| `POST /timetable/substitute` | `role_checker(["admin", "super_admin"])` | |
| `POST /timetable/cancel` | `role_checker(["admin", "super_admin"])` | |
| `GET /infrastructure/smartboards` | `role_checker(["admin", "super_admin", "infrastructure_admin"])` | |
| `POST /infrastructure/smartboards/{id}/status` | Manual `admin/super_admin` | Pre-existing, unchanged |
| `POST /recovery/*` (7 routes) | Manual `admin/super_admin` | Pre-existing, unchanged |
| `POST /maintenance/sweep-expired-sessions` | Manual `admin/super_admin` | Pre-existing, unchanged |
| `GET /qr-keys/status` | Manual `admin/super_admin` | Pre-existing, unchanged |
| `POST /qr-keys/rotate` | Manual `admin/super_admin` | Pre-existing, unchanged |

### `admin_device.py` — 5 endpoints

| Route | Auth | Notes |
| :--- | :--- | :--- |
| `GET /device-change-requests` | `role_checker(["admin", "super_admin"])` | |
| `POST /device-change-requests/{id}/approve` | `role_checker(["admin", "super_admin"])` | **IDOR fix:** Uses `current_user.id`, NOT `request.admin_id` |
| `POST /device-change-requests/{id}/reject` | `role_checker(["admin", "super_admin"])` | **IDOR fix:** Uses `current_user.id`, NOT `request.admin_id` |
| `GET /students/{id}/device-history` | `role_checker(["admin", "super_admin"])` | |
| `GET /device-change-requests/stats` | `role_checker(["admin", "super_admin"])` | |

### `session.py` — 8 endpoints

| Route | Auth | Notes |
| :--- | :--- | :--- |
| `GET /time` | None | Public — returns server time only |
| `GET /active` | `role_checker` + role check | Any faculty/admin can list active sessions |
| `GET /active/{room_id}` | `get_current_user` | Authenticated (room-level scope TBD) |
| `GET /{session_id}` | `get_current_user` + `_verify_session_ownership` | |
| `POST /{session_id}/end` | `get_current_user` + `_verify_session_ownership` | |
| `PATCH /{session_id}/status` | `role_checker` + `_verify_session_ownership` | |
| `POST /{session_id}/rescue-seed` | `role_checker` + `_verify_session_ownership` | |
| `POST /sync/vault` | `get_current_user` + role check | Faculty/admin only |

### `faculty.py` — 14 endpoints

All endpoints use `role_checker` + session ownership checks where applicable. Pre-existing, unchanged.

### `student.py` — 13 endpoints

| Route | Auth | Notes |
| :--- | :--- | :--- |
| `GET /{student_id}/full-profile` | `get_current_user` + ownership check | Students: own only. Faculty/Admin: any. |
| `GET /active-session` | `get_current_user` + role=student | Auto-scoped to student's section |
| `GET /session/stream` | `get_current_user` + ownership check | Student can only stream own events |
| `POST /keystore/enroll` | `get_current_user` + role=student | |
| `GET /keystore/status` | `get_current_user` | |
| `GET /timetable` | `get_current_user` + role=student | Auto-scoped via JWT section_id |
| `POST /register/initiate` | None | Deliberate — pre-auth registration |
| `POST /register/verify` | None | Deliberate — pre-auth registration |
| `POST /register/complete` | None | Deliberate — pre-auth registration |
| `POST /register-device` | None | Deliberate — device binding |
| `POST /device/compromised` | None | Deliberate — Poison Pill (token revoked before call) |
| `GET /nonce` | None | Deliberate — stateless anti-replay nonce |
| `GET /enrollment/challenge` | None | Deliberate — stateless attestation challenge |

### `board.py` — 9 endpoints

| Route | Auth | Notes |
| :--- | :--- | :--- |
| `GET /timetable` | `get_current_board` | Board identity via Firebase token |
| `GET /preflight` | `get_current_board` + classroom match | Board can only preflight own classroom |
| `GET /time` | `get_current_board` | |
| `GET /ready` | `get_current_board` | Boot canary |
| `POST /heartbeat` | `get_current_board` | |
| `POST /telemetry` | `get_current_board` | |
| `POST /session/initiate` | `get_current_board` | |
| ~~`POST /session/attendance/record-live`~~ | ~~`get_current_board`~~ | |
| `POST /session/terminate` | `get_current_board` + classroom match | Board can only terminate own sessions |
| `POST /sync/vault` | `get_current_board` + classroom match | Board can only sync own vault |

---

## Security Audit Trail

All authorization failures are logged via `AuditService.log_action()` with:
- `actor_id`: The authenticated user's ID
- `action_type`: Brief description of the violation attempt
- `resource`: The resource type (e.g., "SESSION", "ANALYTICS")
- `resource_id`: The specific resource ID that was accessed

Additionally, hardware binding violations (device ID mismatch) produce a `HARDWARE_MISMATCH` audit event with the expected vs. received device ID.

---

## The Four IDOR Anti-Patterns (and Their Fixes)

### Anti-Pattern 1: No Auth at All
**Vulnerable:** `GET /api/v1/analytics/student/{id}/behavior` — anyone could access any student's behavior data.
**Fix:** Added `Depends(get_current_user)` + role check + ownership check.

### Anti-Pattern 2: Client-Supplied Identity
**Vulnerable:** `POST /api/v1/admin/device-change-requests/{id}/approve` — the body contained `admin_id` that the server blindly trusted.
**Fix:** Server now uses `current_user.id` from the JWT token, ignoring the body field.

### Anti-Pattern 3: Auth Present, No Ownership Check
**Vulnerable:** `GET /api/v1/analytics/faculty/{id}/summary` — authenticated user could view any faculty's data.
**Fix:** Added `current_user.id != faculty_id` enforcement for non-admin users.

### Anti-Pattern 4: Auth Present, Wrong Auth Type
**Vulnerable:** `GET /api/v1/board/timetable` — used by boards but had no board auth.
**Fix:** Added `Depends(get_current_board)` to validate board identity.

---

## Testing Authorization

When adding a new endpoint, verify the four cases:

| Test Case | Expected Result |
| :--- | :--- |
| Unauthenticated request (no token) | `401 Unauthorized` |
| Authenticated as wrong user (User A accesses User B's resource) | `403 Forbidden` |
| Authenticated as admin accessing anyone's resource | `200 OK` |
| Authenticated as the resource owner | `200 OK` |

---

## Deliberately Unauthenticated Endpoints

The following endpoints have **no authentication** by design:

| Endpoint | Rationale |
| :--- | :--- |
| `GET /session/time` | Returns server time only. No sensitive data. |
| `POST /student/register/*` | Registration flow — user has no credentials yet. |
| `POST /student/register-device` | Device binding — user may not have JWT yet. |
| `POST /student/device/compromised` | Poison Pill — phone revokes its own token before calling. |
| `GET /student/nonce` | Stateless anti-replay nonce. |
| `GET /student/enrollment/challenge` | Stateless attestation challenge. |
| `POST /smartboard/register` | SmartBoard first contact — no credentials yet. |
| `GET /health` | Infrastructure health check. |
