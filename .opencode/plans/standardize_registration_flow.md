# Implementation Plan: Standardize Student/Faculty Registration Flow

## 📋 Objective
Make student and faculty registration flows identical since both roles are pre-provisioned with Firebase accounts.

---

## 🔧 Change 1: `backend/app/api/v1/auth.py`

### Location: Lines 149-172 (Student `/complete` endpoint)

**CURRENT CODE:**
```python
@router.post("/student/register/complete")
@router.post("/Student/register/complete", include_in_schema=False)
async def complete_student_registration(request: RegistrationCompleteRequest):
    """
    Step 3: Student sets password and binds device hardware (v3.2).
    Returns the canonical profile so the mobile client can stop relying on
    optimistic local state for `is_registered`.
    """
    profile = await RegistrationService.complete_registration(
        email_input=request.email,
        password=request.password,
        device_info=request.device_info.model_dump(),
        role="student",
    )
```

**REPLACE WITH:**
```python
@router.post("/student/register/complete")
@router.post("/Student/register/complete", include_in_schema=False)
async def complete_student_registration(
    http_request: Request, request: RegistrationCompleteRequest
):
    """
    Step 3: Student sets password and binds device hardware (v3.2).

    Students can satisfy the auth gate with a Firebase ID token (passed as
    `Authorization: Bearer <token>`); the legacy PIN gate still applies if the
    header is absent so existing tooling and tests continue to work.
    """
    firebase_id_token = _extract_bearer_token(http_request)

    profile = await RegistrationService.complete_registration(
        email_input=request.email,
        password=request.password,
        device_info=request.device_info.model_dump(),
        role="student",
        firebase_id_token=firebase_id_token,
    )
```

**EXACT CHANGES:**
1. Add `http_request: Request` parameter to function signature (line 151)
2. Update docstring (lines 152-160)
3. Add `firebase_id_token = _extract_bearer_token(http_request)` (line 161)
4. Add `firebase_id_token=firebase_id_token,` parameter to service call (line 167)

---

## 🔧 Change 2: `backend/app/services/registration_service.py`

### Location: Line 268

**CURRENT:**
```python
if role == "faculty" and firebase_id_token:
```

**REPLACE WITH:**
```python
if firebase_id_token:
```

---

### Location: Lines 272-274 (Log message)

**CURRENT:**
```python
logger.warning(
    "🚫 Faculty Firebase token rejected for %s: %s", email, token_err
)
```

**REPLACE WITH:**
```python
logger.warning(
    "🚫 Firebase token rejected for %s: %s", email, token_err
)
```

---

### Location: Lines 285-288 (Log message)

**CURRENT:**
```python
logger.warning(
    "🚫 Faculty token email mismatch: token=%s, payload=%s",
    token_email,
    email,
)
```

**REPLACE WITH:**
```python
logger.warning(
    "🚫 Token email mismatch: token=%s, payload=%s",
    token_email,
    email,
)
```

---

### Location: Lines 309-313 (Comment)

**CURRENT:**
```python
if firebase_uid_from_token:
    # Faculty Firebase identity satisfies the verification gate.
```

**REPLACE WITH:**
```python
if firebase_uid_from_token:
    # Firebase identity satisfies the verification gate.
```

---

### Location: Lines 319-322 (Error message)

**CURRENT:**
```python
"PIN verification required. Faculty clients must "
"instead pass a valid Firebase ID token."
```

**REPLACE WITH:**
```python
"PIN verification required. Provide a valid Firebase ID token "
"or complete PIN verification first."
```

---

## 🔧 Change 3: `backend/tests/test_identity_standardization.py`

### Location: End of file (after line 376)

**APPEND THIS NEW TEST CLASS:**

```python
# ── 4. Student Firebase token gate (standardized with faculty) ──────────────

class TestStudentFirebaseGate:
    """
    Student with a valid Firebase ID token must bypass pin_verified_at.
    Student without any token and without pin_verified_at must be rejected.
    Invalid token must be rejected with 401.
    Token with mismatched email must be rejected with 403.
    """

    def _make_auth_mock(self, email: str = STUDENT_EMAIL, uid: str = "fb-uid-student"):
        auth_mock = MagicMock()
        auth_mock.verify_id_token = MagicMock(
            return_value={"email": email, "uid": uid, "email_verified": True}
        )
        return auth_mock

    @pytest.mark.asyncio
    async def test_valid_firebase_token_bypasses_pin(self):
        db_mock, doc_ref, batch = _build_db_mock(
            users_doc_data={"name": "Test Student"},  # no pin_verified_at
            canonical_doc_data=None,
        )
        written_profile = {
            "email": STUDENT_EMAIL,
            "name": "Test Student",
            "role": "student",
            "is_registered": True,
        }
        doc_ref.get = AsyncMock(
            side_effect=[
                _make_doc_snap(False),
                _make_doc_snap(True, {"name": "Test Student"}),
                _make_doc_snap(True, written_profile),
            ]
        )

        auth_mock = self._make_auth_mock(email=STUDENT_EMAIL)

        with (
            patch("app.services.registration_service.db", db_mock),
            patch("app.services.registration_service.RegistrationService.resolve_identifier",
                  new=AsyncMock(return_value=STUDENT_EMAIL)),
            patch("app.core.security.get_password_hash_async",
                  new=AsyncMock(return_value="hashed")),
            patch("app.services.audit_service.AuditService.log_action", new=AsyncMock()),
            patch("app.core.firebase.auth", auth_mock),
        ):
            from fastapi import HTTPException
            from app.services.registration_service import RegistrationService

            result = await RegistrationService.complete_registration(
                email_input=STUDENT_EMAIL,
                password="Password1!",
                device_info=SAMPLE_DEVICE_INFO,
                role="student",
                firebase_id_token="valid.student.token",
            )

        auth_mock.verify_id_token.assert_called_once_with("valid.student.token")
        assert result is not None

    @pytest.mark.asyncio
    async def test_no_token_no_pin_rejects(self):
        db_mock, doc_ref, _ = _build_db_mock(
            users_doc_data={"name": "Test Student"},
            canonical_doc_data=None,
        )
        doc_ref.get = AsyncMock(
            side_effect=[
                _make_doc_snap(False),
                _make_doc_snap(True, {"name": "Test Student"}),
            ]
        )

        with (
            patch("app.services.registration_service.db", db_mock),
            patch("app.services.registration_service.RegistrationService.resolve_identifier",
                  new=AsyncMock(return_value=STUDENT_EMAIL)),
        ):
            from fastapi import HTTPException
            from app.services.registration_service import RegistrationService

            with pytest.raises(HTTPException) as exc_info:
                await RegistrationService.complete_registration(
                    email_input=STUDENT_EMAIL,
                    password="Password1!",
                    device_info=SAMPLE_DEVICE_INFO,
                    role="student",
                    firebase_id_token=None,
                )

        assert exc_info.value.status_code == 400
        assert exc_info.value.detail["error_code"] == "PIN_VERIFICATION_REQUIRED"

    @pytest.mark.asyncio
    async def test_invalid_token_rejects_with_401(self):
        db_mock, doc_ref, _ = _build_db_mock(
            users_doc_data={"name": "Test Student"},
            canonical_doc_data=None,
        )
        doc_ref.get = AsyncMock(return_value=_make_doc_snap(False))

        auth_mock = MagicMock()
        auth_mock.verify_id_token = MagicMock(side_effect=Exception("Token expired"))

        with (
            patch("app.services.registration_service.db", db_mock),
            patch("app.services.registration_service.RegistrationService.resolve_identifier",
                  new=AsyncMock(return_value=STUDENT_EMAIL)),
            patch("app.core.firebase.auth", auth_mock),
        ):
            from fastapi import HTTPException
            from app.services.registration_service import RegistrationService

            with pytest.raises(HTTPException) as exc_info:
                await RegistrationService.complete_registration(
                    email_input=STUDENT_EMAIL,
                    password="Password1!",
                    device_info=SAMPLE_DEVICE_INFO,
                    role="student",
                    firebase_id_token="expired.student.token",
                )

        assert exc_info.value.status_code == 401

    @pytest.mark.asyncio
    async def test_token_email_mismatch_rejects_with_403(self):
        db_mock, doc_ref, _ = _build_db_mock(
            users_doc_data={},
            canonical_doc_data=None,
        )
        doc_ref.get = AsyncMock(return_value=_make_doc_snap(False))

        auth_mock = MagicMock()
        auth_mock.verify_id_token = MagicMock(
            return_value={"email": "someoneelse@mrcet.ac.in", "uid": "other-uid"}
        )

        with (
            patch("app.services.registration_service.db", db_mock),
            patch("app.services.registration_service.RegistrationService.resolve_identifier",
                  new=AsyncMock(return_value=STUDENT_EMAIL)),
            patch("app.core.firebase.auth", auth_mock),
        ):
            from fastapi import HTTPException
            from app.services.registration_service import RegistrationService

            with pytest.raises(HTTPException) as exc_info:
                await RegistrationService.complete_registration(
                    email_input=STUDENT_EMAIL,
                    password="Password1!",
                    device_info=SAMPLE_DEVICE_INFO,
                    role="student",
                    firebase_id_token="mismatched.student.token",
                )

        assert exc_info.value.status_code == 403
```

---

## ✅ Verification Steps

After applying all changes:

```bash
# Run all tests
cd backend
pytest tests/test_identity_standardization.py -v

# Expected: 11 tests passing (7 existing + 4 new)
```

---

## 📊 Impact Summary

| Aspect | Before | After |
|--------|--------|-------|
| Student endpoint Bearer token | ❌ Ignored | ✅ Accepted |
| Student with Firebase token | ❌ Fails | ✅ Works |
| Student with PIN only | ✅ Works | ✅ Works (backward compatible) |
| Faculty with Firebase token | ✅ Works | ✅ Works |
| Code consistency | ❌ Role-specific | ✅ Role-agnostic |

---

## 🎯 Final State

Both `/student/register/complete` and `/faculty/register/complete` will:
1. Accept optional `Authorization: Bearer <firebase-id-token>` header
2. Validate token if provided (bypass PIN check)
3. Fall back to PIN verification if no token
4. Use identical service logic (no hardcoded role checks)
