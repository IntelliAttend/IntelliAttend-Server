# Faculty Session API — Mobile App Integration

## Base URL
```
https://intelliattend.balaseetharamanjaneyulu.com/api/v1/faculty
```

## Authentication
All requests require `Authorization: Bearer <Firebase ID Token>` header.

The token is obtained from `FirebaseAuth.instance.currentUser.getIdToken()`.

## 1. Start Session (Ignition)

**Do NOT use** `/api/v1/ignition/ignite` — that endpoint was deleted.

### Request
```
POST /api/v1/faculty/start_session
```

### Headers
| Header | Value | Required |
|--------|-------|----------|
| `Authorization` | `Bearer <Firebase ID Token>` | Yes |
| `Content-Type` | `application/json` | Yes |

### Body
```json
{
  "slot_id": "SLOT_CSE-AIML-A_2025_Tuesday_P1"
}
```

### Response `200 OK`
```json
{
  "otp": "371571",
  "expires_at": "2026-05-12T18:07:00Z",
  "current_time": "2026-05-12T18:05:00Z",
  "seconds_remaining": 120,
  "session_id": "33dca24bda7fc8202202"
}
```

| Field | Type | Description |
|-------|------|-------------|
| `otp` | string | 6-digit OTP displayed to faculty (120s TTL) |
| `expires_at` | datetime | OTP expiry timestamp |
| `current_time` | datetime | Server current time |
| `seconds_remaining` | int | Seconds before OTP expires |
| `session_id` | string | Pre-allocated session ID (matches SmartBoard) |

### Error Responses
| Code | Error | Cause |
|------|-------|-------|
| 400 | `MISSING_SLOT_ID` | `slot_id` not provided |
| 403 | `SLOT_OWNERSHIP_MISMATCH` | Slot belongs to different faculty |
| 404 | `SLOT_NOT_FOUND` | Invalid `slot_id` |
| 409 | `SLOT_INCOMPLETE` | Slot missing required fields |
| 409 | `BOARD_UNBOUND` | No SmartBoard assigned to classroom |

---

## 2. Refresh OTP
```
POST /api/v1/faculty/refresh_otp
```
```json
{ "session_id": "33dca24bda7fc8202202" }
```
Returns same `OTPResponse` shape.

---

## 3. Generate QR Token
```
POST /api/v1/faculty/generate_qr
```
```json
{
  "session_id": "33dca24bda7fc8202202",
  "otp": "371571"
}
```
Generates QR for student scanning (requires valid OTP).

---

## Flow Summary

```
1. Faculty app gets slot_id from timetable/schedule
       ↓
2. POST /api/v1/faculty/start_session  ←── THIS IS THE ONLY CORRECT ENDPOINT
       ↓
3. Server returns OTP + session_id
       ↓
4. Faculty enters OTP on SmartBoard (or OTP auto-displays)
       ↓
5. SmartBoard activates session
       ↓
6. Faculty can now generate QR for students
```

## Deleted Endpoints (do NOT use)
| Endpoint | Reason |
|----------|--------|
| `POST /api/v1/ignition/ignite` | Removed — duplicate of `/faculty/start_session` |
| `POST /api/v1/session/ignite` | Removed — duplicate of `/faculty/start_session` |
