"""
Part A — Identity Standardisation Tests.

Covers the three critical invariants introduced in Phase A1:

  1. Idempotency  — calling /complete twice returns the same 200 with the
                     existing profile instead of re-running side-effects.
  2. Faculty gate — a valid Firebase ID token satisfies the auth gate without
                     a PIN; a missing or invalid token is rejected.
  3. Write target — on a fresh registration, the canonical collections
                     (`faculties` / `students`) receive the write; the
                     legacy collections also receive a write during the
                     dual-write migration window.
"""

from __future__ import annotations

import sys
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ── Helpers ──────────────────────────────────────────────────────────────────

FACULTY_EMAIL = "fac03@mrcet.ac.in"
STUDENT_EMAIL = "21eg106f06@mrcet.ac.in"

SAMPLE_DEVICE_INFO = {
    "device_id": "test-device-id-abc123",
    "device_fingerprint": "fp-sha256-abcdef",
    "brand": "Google",
    "model": "Pixel 7",
    "manufacturer": "Google",
    "os_version": "14",
    "is_rooted": False,
    "biometrics_enabled": True,
}

REGISTERED_PROFILE = {
    "email": FACULTY_EMAIL,
    "name": "Dr. Test Faculty",
    "role": "faculty",
    "department": "CSE",
    "designation": "Professor",
    "is_registered": True,
    "account_status": "ACTIVE",
}


def _make_doc_snap(exists: bool, data: dict | None = None):
    snap = MagicMock()
    snap.exists = exists
    snap.to_dict = MagicMock(return_value=data or {})
    return snap


def _build_db_mock(
    users_doc_data: dict,
    canonical_doc_data: dict | None = None,
    existing_users_query: list | None = None,
):
    """
    Return a fake `db` that simulates Firestore calls. Callers control what
    users/{email} returns and what the canonical profile doc contains.

    existing_users_query: list of user dicts returned by where().get()
                          for the duplicate device binding check.
                          Defaults to [] (no existing users with same device_id).
    """
    db = MagicMock()

    users_snap = _make_doc_snap(True, users_doc_data)
    canonical_snap = _make_doc_snap(
        canonical_doc_data is not None,
        canonical_doc_data,
    )

    batch = MagicMock()
    batch.set = MagicMock()
    batch.commit = AsyncMock()
    db.batch = MagicMock(return_value=batch)

    # Mock for duplicate device binding check: where().get()
    if existing_users_query is not None:
        existing_docs = []
        for user_data in existing_users_query:
            doc = MagicMock()
            doc.to_dict = MagicMock(return_value=user_data)
            existing_docs.append(doc)
        query_mock = MagicMock()
        query_mock.docs = existing_docs
        query_mock.get = AsyncMock(return_value=existing_docs)
        query_mock.__iter__ = MagicMock(return_value=iter(existing_docs))

        def mock_where(*args, **kwargs):
            return query_mock
    else:
        # Default: no existing users with same device_id
        empty_query = MagicMock()
        empty_query.docs = []
        empty_query.get = AsyncMock(return_value=[])

        def mock_where(*args, **kwargs):
            return empty_query

    # Users collection mock
    users_col = MagicMock()
    users_doc_ref = MagicMock()
    users_doc_ref.get = AsyncMock(return_value=users_snap)
    users_doc_ref.set = AsyncMock()
    users_doc_ref.update = AsyncMock()
    users_col.document = MagicMock(return_value=users_doc_ref)
    users_col.where = MagicMock(side_effect=mock_where)

    # Canonical/legacy collection mock
    other_col = MagicMock()
    other_doc_ref = MagicMock()
    other_doc_ref.get = AsyncMock(side_effect=[canonical_snap, canonical_snap])
    other_doc_ref.set = AsyncMock()
    other_doc_ref.update = AsyncMock()
    other_col.document = MagicMock(return_value=other_doc_ref)

    def mock_collection(name):
        if name == "users":
            return users_col
        return other_col

    db.collection = MagicMock(side_effect=mock_collection)

    # Expose other_doc_ref on the returned tuple for tests that need to
    # override the canonical collection's document reads.
    users_doc_ref._other_doc_ref = other_doc_ref

    return db, users_doc_ref, batch


# ── 1. Idempotency ────────────────────────────────────────────────────────────


class TestIdempotency:
    """
    If the canonical doc already has is_registered=True, complete_registration
    must return the existing profile without touching Firebase Auth or Firestore
    batch writes again.
    """

    @pytest.mark.asyncio
    async def test_already_registered_returns_existing_profile_no_batch(self):
        db_mock, doc_ref, batch = _build_db_mock(
            users_doc_data={"pin_verified_at": datetime.utcnow()},
            canonical_doc_data=REGISTERED_PROFILE,
        )

        with (
            patch("app.services.auth.registration_service.db", db_mock),
            patch(
                "app.services.auth.registration_service.RegistrationService.resolve_identifier",
                new=AsyncMock(return_value=FACULTY_EMAIL),
            ),
        ):
            from app.services.auth.registration_service import RegistrationService

            result = await RegistrationService.complete_registration(
                email_input=FACULTY_EMAIL,
                password="AnyPassword1!",
                device_info=SAMPLE_DEVICE_INFO,
                role="faculty",
            )

        assert result["is_registered"] is True
        assert result["email"] == FACULTY_EMAIL
        # Batch commit must NOT have been called — idempotent path exits early
        batch.commit.assert_not_called()

    @pytest.mark.asyncio
    async def test_password_hash_stripped_from_profile(self):
        profile_with_hash = {**REGISTERED_PROFILE, "password_hash": "bcrypt_hash_here"}
        db_mock, _, _ = _build_db_mock(
            users_doc_data={},
            canonical_doc_data=profile_with_hash,
        )

        with (
            patch("app.services.auth.registration_service.db", db_mock),
            patch(
                "app.services.auth.registration_service.RegistrationService.resolve_identifier",
                new=AsyncMock(return_value=FACULTY_EMAIL),
            ),
        ):
            from app.services.auth.registration_service import RegistrationService

            result = await RegistrationService.complete_registration(
                email_input=FACULTY_EMAIL,
                password="AnyPassword1!",
                device_info=SAMPLE_DEVICE_INFO,
                role="faculty",
            )

        assert "password_hash" not in result


# ── 2. Faculty Firebase token gate ───────────────────────────────────────────


class TestFacultyFirebaseGate:
    """
    Faculty with a valid Firebase ID token must bypass pin_verified_at.
    Faculty without any token and without pin_verified_at must be rejected.
    Invalid token must be rejected with 401.
    Token with mismatched email must be rejected with 403.
    """

    def _make_auth_mock(self, email: str = FACULTY_EMAIL, uid: str = "fb-uid-001"):
        auth_mock = MagicMock()
        auth_mock.verify_id_token = MagicMock(
            return_value={"email": email, "uid": uid, "email_verified": True}
        )
        return auth_mock

    @pytest.mark.asyncio
    async def test_valid_firebase_token_bypasses_pin(self):
        db_mock, doc_ref, batch = _build_db_mock(
            users_doc_data={"name": "Dr. Test"},  # no pin_verified_at
            canonical_doc_data=None,
        )
        # After the batch commit, the canonical doc now exists
        written_profile = {**REGISTERED_PROFILE}
        # Canonical collection: idempotency check (False) → post-write read (True)
        doc_ref._other_doc_ref.get = AsyncMock(
            side_effect=[
                _make_doc_snap(False),  # idempotency check — not registered yet
                _make_doc_snap(True, written_profile),  # post-write read
            ]
        )
        # Users collection: user doc fetch
        doc_ref.get = AsyncMock(return_value=_make_doc_snap(True, {"name": "Dr. Test"}))

        auth_mock = self._make_auth_mock(email=FACULTY_EMAIL)

        with (
            patch("app.services.auth.registration_service.db", db_mock),
            patch("app.services.auth.registration_service.RegistrationService.resolve_identifier",
                  new=AsyncMock(return_value=FACULTY_EMAIL)),
            patch("app.core.security.get_password_hash_async",
                  new=AsyncMock(return_value="hashed")),
            patch("app.services.audit_service.AuditService.log_action", new=AsyncMock()),
            patch("app.core.firebase.auth", auth_mock),
        ):
            from fastapi import HTTPException
            from app.services.auth.registration_service import RegistrationService

            result = await RegistrationService.complete_registration(
                email_input=FACULTY_EMAIL,
                password="Password1!",
                device_info=SAMPLE_DEVICE_INFO,
                role="faculty",
                firebase_id_token="valid.firebase.token",
            )

        auth_mock.verify_id_token.assert_called_once_with("valid.firebase.token")
        assert result is not None

    @pytest.mark.asyncio
    async def test_no_token_no_pin_rejects(self):
        db_mock, doc_ref, _ = _build_db_mock(
            users_doc_data={"name": "Dr. Test"},  # no pin_verified_at
            canonical_doc_data=None,
        )
        # Canonical collection: idempotency check (False)
        doc_ref._other_doc_ref.get = AsyncMock(return_value=_make_doc_snap(False))
        # Users collection: user doc fetch
        doc_ref.get = AsyncMock(return_value=_make_doc_snap(True, {"name": "Dr. Test"}))

        with (
            patch("app.services.auth.registration_service.db", db_mock),
            patch("app.services.auth.registration_service.RegistrationService.resolve_identifier",
                  new=AsyncMock(return_value=FACULTY_EMAIL)),
        ):
            from fastapi import HTTPException
            from app.services.auth.registration_service import RegistrationService

            with pytest.raises(HTTPException) as exc_info:
                await RegistrationService.complete_registration(
                    email_input=FACULTY_EMAIL,
                    password="Password1!",
                    device_info=SAMPLE_DEVICE_INFO,
                    role="faculty",
                    firebase_id_token=None,
                )

        assert exc_info.value.status_code == 400
        assert exc_info.value.detail["error_code"] == "PIN_VERIFICATION_REQUIRED"

    @pytest.mark.asyncio
    async def test_invalid_token_rejects_with_401(self):
        db_mock, doc_ref, _ = _build_db_mock(
            users_doc_data={"name": "Dr. Test"},
            canonical_doc_data=None,
        )
        doc_ref.get = AsyncMock(return_value=_make_doc_snap(False))

        auth_mock = MagicMock()
        auth_mock.verify_id_token = MagicMock(side_effect=Exception("Token expired"))

        with (
            patch("app.services.auth.registration_service.db", db_mock),
            patch("app.services.auth.registration_service.RegistrationService.resolve_identifier",
                  new=AsyncMock(return_value=FACULTY_EMAIL)),
            patch("app.core.firebase.auth", auth_mock),
        ):
            from fastapi import HTTPException
            from app.services.auth.registration_service import RegistrationService

            with pytest.raises(HTTPException) as exc_info:
                await RegistrationService.complete_registration(
                    email_input=FACULTY_EMAIL,
                    password="Password1!",
                    device_info=SAMPLE_DEVICE_INFO,
                    role="faculty",
                    firebase_id_token="expired.token",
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
            patch("app.services.auth.registration_service.db", db_mock),
            patch("app.services.auth.registration_service.RegistrationService.resolve_identifier",
                  new=AsyncMock(return_value=FACULTY_EMAIL)),
            patch("app.core.firebase.auth", auth_mock),
        ):
            from fastapi import HTTPException
            from app.services.auth.registration_service import RegistrationService

            with pytest.raises(HTTPException) as exc_info:
                await RegistrationService.complete_registration(
                    email_input=FACULTY_EMAIL,
                    password="Password1!",
                    device_info=SAMPLE_DEVICE_INFO,
                    role="faculty",
                    firebase_id_token="mismatched.token",
                )

        assert exc_info.value.status_code == 403


# ── 3. Write target assertions ────────────────────────────────────────────────


class TestWriteTarget:
    """
    During the dual-write migration window, complete_registration must write
    to BOTH the canonical collection and the legacy collection so existing
    clients that still read the legacy name keep working.
    """

    @pytest.mark.asyncio
    async def test_faculty_writes_to_faculties_and_legacy(self):
        db_mock, doc_ref, batch = _build_db_mock(
            users_doc_data={"name": "Dr. Test", "pin_verified_at": datetime.utcnow()},
            canonical_doc_data=None,
            existing_users_query=[],  # No existing users with same device_id
        )

        # Override doc refs to simulate the full flow
        written_snap = _make_doc_snap(True, REGISTERED_PROFILE)
        # Canonical collection: idempotency check (False) → post-write read (True)
        doc_ref._other_doc_ref.get = AsyncMock(
            side_effect=[_make_doc_snap(False), written_snap]
        )
        # Users collection: user doc fetch
        doc_ref.get = AsyncMock(
            return_value=_make_doc_snap(True, {"name": "Dr. Test", "pin_verified_at": datetime.utcnow()})
        )

        with (
            patch("app.services.auth.registration_service.db", db_mock),
            patch("app.services.auth.registration_service.RegistrationService.resolve_identifier",
                  new=AsyncMock(return_value=FACULTY_EMAIL)),
            patch("app.core.security.get_password_hash_async",
                  new=AsyncMock(return_value="hashed")),
            patch("app.services.audit_service.AuditService.log_action", new=AsyncMock()),
            patch("app.core.firebase.auth", MagicMock()),
        ):
            from app.services.auth.registration_service import RegistrationService

            await RegistrationService.complete_registration(
                email_input=FACULTY_EMAIL,
                password="Password1!",
                device_info=SAMPLE_DEVICE_INFO,
                role="faculty",
                firebase_id_token=None,  # uses PIN path (pin_verified_at in users doc)
            )

        # The batch must have received exactly 3 set() calls:
        # users/{email}, faculties/{email}, faculty_profiles/{email}
        assert batch.set.call_count == 3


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
        doc_ref._other_doc_ref.get = AsyncMock(
            side_effect=[
                _make_doc_snap(False),
                _make_doc_snap(True, written_profile),
            ]
        )
        doc_ref.get = AsyncMock(return_value=_make_doc_snap(True, {"name": "Test Student"}))

        auth_mock = self._make_auth_mock(email=STUDENT_EMAIL)

        with (
            patch("app.services.auth.registration_service.db", db_mock),
            patch("app.services.auth.registration_service.RegistrationService.resolve_identifier",
                  new=AsyncMock(return_value=STUDENT_EMAIL)),
            patch("app.core.security.get_password_hash_async",
                  new=AsyncMock(return_value="hashed")),
            patch("app.services.audit_service.AuditService.log_action", new=AsyncMock()),
            patch("app.core.firebase.auth", auth_mock),
        ):
            from fastapi import HTTPException
            from app.services.auth.registration_service import RegistrationService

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
        doc_ref._other_doc_ref.get = AsyncMock(return_value=_make_doc_snap(False))
        doc_ref.get = AsyncMock(return_value=_make_doc_snap(True, {"name": "Test Student"}))

        with (
            patch("app.services.auth.registration_service.db", db_mock),
            patch("app.services.auth.registration_service.RegistrationService.resolve_identifier",
                  new=AsyncMock(return_value=STUDENT_EMAIL)),
        ):
            from fastapi import HTTPException
            from app.services.auth.registration_service import RegistrationService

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
            patch("app.services.auth.registration_service.db", db_mock),
            patch("app.services.auth.registration_service.RegistrationService.resolve_identifier",
                  new=AsyncMock(return_value=STUDENT_EMAIL)),
            patch("app.core.firebase.auth", auth_mock),
        ):
            from fastapi import HTTPException
            from app.services.auth.registration_service import RegistrationService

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
            patch("app.services.auth.registration_service.db", db_mock),
            patch("app.services.auth.registration_service.RegistrationService.resolve_identifier",
                  new=AsyncMock(return_value=STUDENT_EMAIL)),
            patch("app.core.firebase.auth", auth_mock),
        ):
            from fastapi import HTTPException
            from app.services.auth.registration_service import RegistrationService

            with pytest.raises(HTTPException) as exc_info:
                await RegistrationService.complete_registration(
                    email_input=STUDENT_EMAIL,
                    password="Password1!",
                    device_info=SAMPLE_DEVICE_INFO,
                    role="student",
                    firebase_id_token="mismatched.student.token",
                )

        assert exc_info.value.status_code == 403


# ── 5. Duplicate Device Binding ──────────────────────────────────────────────

class TestDuplicateDeviceBinding:
    """
    Prevent same device from registering multiple accounts.
    Same user re-registering should succeed (idempotency).
    Different user on same device should fail with 403.
    """

    @pytest.mark.asyncio
    async def test_different_user_same_device_rejected(self):
        """A device already bound to fac01 cannot register fac02."""
        FAC02_EMAIL = "fac02@mrcet.ac.in"

        db_mock, _, _ = _build_db_mock(
            users_doc_data={"name": "Dr. Test Fac02", "pin_verified_at": datetime.utcnow()},
            canonical_doc_data=None,
            existing_users_query=[{"email": FACULTY_EMAIL, "name": "Dr. Test"}],
        )

        with (
            patch("app.services.auth.registration_service.db", db_mock),
            patch("app.services.auth.registration_service.RegistrationService.resolve_identifier",
                  new=AsyncMock(return_value=FAC02_EMAIL)),
        ):
            from fastapi import HTTPException
            from app.services.auth.registration_service import RegistrationService

            with pytest.raises(HTTPException) as exc_info:
                await RegistrationService.complete_registration(
                    email_input=FAC02_EMAIL,
                    password="Password1!",
                    device_info=SAMPLE_DEVICE_INFO,
                    role="faculty",
                )

        assert exc_info.value.status_code == 403
        assert exc_info.value.detail["error_code"] == "DEVICE_ALREADY_BOUND"
        assert FACULTY_EMAIL in exc_info.value.detail["message"]

    @pytest.mark.asyncio
    async def test_same_user_same_device_allowed(self):
        """Same user re-registering on same device should succeed (idempotent)."""
        db_mock, doc_ref, batch = _build_db_mock(
            users_doc_data={"pin_verified_at": datetime.utcnow()},
            canonical_doc_data=None,
            existing_users_query=[{"email": FACULTY_EMAIL, "name": "Dr. Test"}],
        )

        doc_ref._other_doc_ref.get = AsyncMock(
            side_effect=[
                _make_doc_snap(False),
                _make_doc_snap(True, REGISTERED_PROFILE),
            ]
        )
        doc_ref.get = AsyncMock(
            return_value=_make_doc_snap(True, {"pin_verified_at": datetime.utcnow(), "name": "Dr. Test"})
        )

        with (
            patch("app.services.auth.registration_service.db", db_mock),
            patch("app.services.auth.registration_service.RegistrationService.resolve_identifier",
                  new=AsyncMock(return_value=FACULTY_EMAIL)),
            patch("app.core.security.get_password_hash_async",
                  new=AsyncMock(return_value="hashed")),
            patch("app.services.audit_service.AuditService.log_action", new=AsyncMock()),
            patch("app.core.firebase.auth", MagicMock()),
        ):
            from app.services.auth.registration_service import RegistrationService

            result = await RegistrationService.complete_registration(
                email_input=FACULTY_EMAIL,
                password="Password1!",
                device_info=SAMPLE_DEVICE_INFO,
                role="faculty",
                firebase_id_token=None,
            )

        assert result is not None
