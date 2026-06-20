# SmartBoard Auth Unification

## Problem Statement

SmartBoard authentication was implemented as a completely separate code path
from faculty/student authentication, causing:

1. **401 errors after ~1 hour** — board stopped sending valid Firebase JWT
2. **Misleading log identities** — middleware fabricated `board:24b7fc146fc07bb7`
   from the device ID header instead of showing the actual authenticated user
3. **Missing security features** — no JTI blacklist, no global revocation,
   no hardware binding checks on board endpoints
4. **Two code paths for the same thing** — `get_current_board()` duplicated
   logic from `get_current_user()` but with omissions

## Root Cause

### Before 10:09 AM (working)

```
SmartBoard ──Bearer Firebase JWT──▶ get_current_board()
                                    ├─ firebase_auth.verify_id_token() ✅
                                    ├─ lookup smart_boards collection ✅
                                    ├─ status == "ACTIVE" ✅
                                    └─ return 200
Log: User: iasb-4208@smartboard.intelliattend.com
     ↑ email decoded from JWT payload (no verification needed)
```

### After 10:09 AM (failing)

```
SmartBoard ──Bearer <non-JWT token>──▶ get_current_board()
                                       ├─ firebase_auth.verify_id_token() ❌
                                       └─ return 401
Log: User: board:24b7fc146fc07bb7
     ↑ FALLBACK: device_id[:16]
     middleware couldn't decode → invented identity from header
```

The board stopped sending a Firebase ID Token and sent a different credential
instead. The server rejected it as expected (401), but the **logging middleware
silently invented a fake user identity** from the device header, making the
logs confusing.

## What Existed (Before Fix)

### 1. `get_current_board()` — Duplicate Auth Path

**File:** `app/core/security.py:86-172`

| Feature | `get_current_user()` (faculty/student) | `get_current_board()` (board) |
|---------|---------------------------------------|-------------------------------|
| Token verification | `firebase_auth.verify_id_token()` | `firebase_auth.verify_id_token()` |
| User storage | `users` collection | `smart_boards` collection |
| Return type | `UserProfile` (Pydantic) | `dict` (raw) |
| JTI blacklist | ✅ | ❌ |
| Global revocation | ✅ | ❌ |
| Hardware binding | ✅ X-Device-ID | ❌ |
| Account status field | `account_status` | `status` |
| Role enforcement | `role_checker(["faculty"])` | None (returns dict) |

This duplication meant boards missed critical security features.

### 2. Middleware Fallback — Fabricated Identities

**File:** `app/core/observability/log_config.py:109-122`

```python
# FALLBACK 1 — Decode JWT without verification
if not user_id and auth_header.startswith("Bearer "):
    claims = json.loads(base64.urlsafe_b64decode(...))
    user_id = claims.get("email") or claims.get("uid")

# FALLBACK 2 — Use device ID as user identity
if not user_id:
    if device_id_header != "MISSING":
        user_id = f"board:{device_id_header[:16]}"
    else:
        user_id = "anonymous"
```

Fallback 1 decodes JWTs without verifying them — any base64 string gets
"decoded" and presented as a user. Fallback 2 invents a user identity from
a hardware header. Both make logs unreliable.

## The Fix

### Principle

> SmartBoard uses **exactly the same authentication** as faculty and student
> mobile applications. There is no difference. No special JWT. No special
> token. No special collection. No fallback.

### Changes

#### A. Remove `get_current_board()` + `get_current_board_optional()`

Delete `app/core/security.py` lines 86-195. Boards authenticate exactly like
everyone else.

#### B. Remove Middleware Fallbacks

Replace `log_config.py:109-122` with:

```python
user_id = getattr(request.state, "user_id", "anonymous")
```

No JWT decoding. No device ID fallback. If the user is not authenticated,
log them as `"anonymous"`.

#### C. Extend `UserProfile` Schema

Add `board_id` to `UserProfile` so board handlers can access it through the
standard typed model:

```python
class UserProfile(BaseModel):
    id: str
    user_id: str
    name: str
    email: str
    role: str
    section_id: str | None = None
    board_id: str | None = None   # ← added for board
```

#### D. Board in `users` Collection

Board users live in the `users` collection with `role: "board"`, exactly like:

| User type | Collection | `role` field | Additional fields |
|-----------|-----------|--------------|-------------------|
| Student | `users` | `"student"` | `section_id` |
| Faculty | `users` | `"faculty"` | `section_id` |
| **Board** | `users` | `"board"` | `board_id`, `room_id` |

#### E. Board Router Uses `role_checker(["board"])`

Replace every `Depends(get_current_board)` with the standard pattern:

```python
# Before
@router.post("/heartbeat")
async def board_heartbeat(board_data: dict = Depends(get_current_board)):

# After — identical to faculty pattern
@router.post("/heartbeat")
async def board_heartbeat(current_user: UserProfile = Depends(role_checker(["board"]))):
```

Handlers access `current_user.board_id` instead of `board_data.get("board_id")`.

## Request/Response Flow After Fix

```
SmartBoard ──Bearer Firebase JWT──▶ get_current_user()
   │                                ├─ firebase_auth.verify_id_token() ✅
   │                                ├─ lookup users collection (role="board") ✅
   │                                ├─ JTI blacklist check ✅
   │                                ├─ global revocation check ✅
   │                                ├─ hardware binding (X-Device-ID) ✅
   │                                ├─ account status check ✅
   │                                └─ return UserProfile(role="board")
   │
   └──▶ role_checker(["board"])
        └─ current_user.role == "board" ✅ → allow

Log: User: iasb-4208@smartboard.intelliattend.com
     ↑ only from request.state.user_id, set by get_current_user
     NO fallback, NO fabrication, NO device ID leak
```

## Summary of Changes

| File | Change |
|------|--------|
| `app/core/security.py` | Delete `get_current_board()` and `get_current_board_optional()` (lines 86-195) |
| `app/core/observability/log_config.py` | Remove JWT decode fallback + device ID fallback (lines 109-122) |
| `app/schemas/auth_schema.py` | Add `board_id: str \| None = None` to `UserProfile` |
| `app/api/v1/board.py` | Replace `Depends(get_current_board)` with `Depends(role_checker(["board"]))`; adapt handlers to use `current_user.board_id` |
