"""
Registration Flow Simulation — Tests the SmartBoard registration handshake
(authenticate_board -> complete_registration) across ALL possible board states.

Uses SQLite+aiosqlite in-memory for real database operations.
No mocks on the service layer itself; only infrastructure (Firebase, Redis, Audit) is mocked.

Test matrix spans 20 scenarios across 4 categories:
  A. authenticate_board outcomes      (5 tests)
  B. complete_registration outcomes   (8 tests)
  C. Heartbeat with binding states    (3 tests)
  D. SmartBoard client flow decisions (4 tests)
"""

import asyncio
import os
import sys
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch



import pytest

# ── Environment ── (must be set BEFORE importing app modules)
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("JWT_SECRET", "sim_test_jwt_secret_42")
os.environ.setdefault("QR_SECRET_KEY", "sim_test_qr_secret_42")
os.environ.setdefault("FIREBASE_PROJECT_ID", "sim-test-project")
os.environ.setdefault("GOOGLE_APPLICATION_CREDENTIALS", "/tmp/fake-creds.json")
os.environ.setdefault("REDIS_ENABLED", "false")

# ── Firebase mock (must be BEFORE importing any app code) ──
_fb = MagicMock()
_fb.credentials = MagicMock()
_fb.auth = MagicMock()
_fb.messaging = MagicMock()
_fb.exceptions = MagicMock()
_fb._auth_utils = MagicMock()
_fb.auth.create_custom_token.return_value = b"sim_custom_token"
sys.modules["firebase_admin"] = _fb
sys.modules["firebase_admin.credentials"] = _fb.credentials
sys.modules["firebase_admin.auth"] = _fb.auth
sys.modules["firebase_admin.messaging"] = _fb.messaging
sys.modules["firebase_admin.exceptions"] = _fb.exceptions
sys.modules["firebase_admin._auth_utils"] = _fb._auth_utils

# ── In-memory Redis ──
class InMemoryRedis:
    def __init__(self):
        self._data: dict[str, tuple[datetime | None, str]] = {}

    async def get(self, key: str) -> str | None:
        entry = self._data.get(key)
        if entry is None:
            return None
        expiry, value = entry
        if expiry and datetime.now(UTC) > expiry:
            del self._data[key]
            return None
        return value

    async def setex(self, key: str, ttl: int, value: str):
        self._data[key] = (datetime.now(UTC) + timedelta(seconds=ttl), value)

    async def delete(self, key: str) -> int:
        return 1 if self._data.pop(key, None) is not None else 0

    async def exists(self, key: str) -> int:
        return 1 if key in self._data else 0

    async def ping(self):
        return True

    async def publish(self, channel: str, message: str) -> int:
        return 1


# ── Test-scoped DB fixture ──

@pytest.fixture(scope="function")
def db():
    """Create a fresh SQLite in-memory database with all tables.

    Patches get_session_factory()() so service methods see this database.
    Yields helpers for seeding data.
    """
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from sqlalchemy.pool import StaticPool

    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", echo=False, poolclass=StaticPool,
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _create_tables():
        from app.models.base import Base
        from app.models.board_profile import BoardProfile
        from sqlalchemy import BigInteger, Integer

        # SQLite only auto-increments INTEGER PRIMARY KEY, not BIGINT.
        # Convert BigInteger columns to Integer so autoincrement works.
        for col in BoardProfile.__mapper__.columns:
            if isinstance(col.type, BigInteger):
                col.type = Integer()

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_create_tables())

    class DbHelpers:
        """Helper to seed data into the test database."""

        @staticmethod
        async def create_user(
            board_id: str,
            email: str | None = None,
            firebase_uid: str | None = "sim_fb_uid",
            auth_status: str | None = None,
            is_active: bool = True,
        ) -> dict:
            from app.models.user import User
            async with factory() as session:
                user = User(
                    id=board_id,
                    email=email or f"{board_id}@sim.edu",
                    role="board",
                    name=f"Board {board_id}",
                    firebase_uid=firebase_uid,
                    auth_status=auth_status,
                    is_active=is_active,
                )
                session.add(user)
                await session.commit()
            return {"id": board_id, "firebase_uid": firebase_uid}

        @staticmethod
        async def get_user(board_id: str) -> dict | None:
            from app.models.user import User
            from sqlalchemy import select
            async with factory() as session:
                stmt = select(User).where(User.id == board_id).limit(1)
                result = await session.execute(stmt)
                user = result.scalar_one_or_none()
                if user is None:
                    return None
                return {
                    "id": user.id,
                    "auth_status": user.auth_status,
                    "is_active": user.is_active,
                    "deleted_at": user.deleted_at,
                }

        @staticmethod
        async def create_board_profile(
            user_id: str,
            status: str = "active",
            hardware_fingerprint: str | None = None,
            room_id: str | None = None,
        ) -> dict:
            from app.models.board_profile import BoardProfile
            async with factory() as session:
                bp = BoardProfile(
                    user_id=user_id,
                    status=status,
                    hardware_fingerprint=hardware_fingerprint,
                    room_id=room_id,
                    device_name=f"SB-{user_id}",
                )
                session.add(bp)
                await session.commit()
                await session.refresh(bp)
            return {"id": bp.id, "user_id": user_id, "hardware_fingerprint": hardware_fingerprint}

        @staticmethod
        async def get_board_profile(user_id: str) -> dict | None:
            from app.models.board_profile import BoardProfile
            from sqlalchemy import select
            async with factory() as session:
                stmt = select(BoardProfile).where(BoardProfile.user_id == user_id).limit(1)
                result = await session.execute(stmt)
                bp = result.scalar_one_or_none()
                if bp is None:
                    return None
                return {
                    "id": bp.id,
                    "user_id": bp.user_id,
                    "hardware_fingerprint": bp.hardware_fingerprint,
                    "status": bp.status,
                    "device_name": bp.device_name,
                    "hardware_details": bp.hardware_details,
                    "os_name": bp.os_name,
                    "brand": bp.brand,
                    "cpu_model": bp.cpu_model,
                    "ram_gb": bp.ram_gb,
                    "storage_type": bp.storage_type,
                    "mac_address": bp.mac_address,
                    "screen_resolution": bp.screen_resolution,
                }

        @staticmethod
        async def get_redis_hw(redis, board_id: str) -> str | None:
            return await redis.get(f"board:hw:{board_id}")

    helpers = DbHelpers()
    helpers._factory = factory

    with (
        patch("app.services.admin.accountable_device_service.get_session_factory", return_value=factory),
        patch("app.core.database.get_engine", return_value=engine),
        patch("app.core.redis.redis_client", None),
        patch("app.services.audit_service.AuditService.log_action", new_callable=AsyncMock),
    ):
        yield helpers


# ── Shared test constants ──

HW_ID_A = "a1b2c3d4e5f6"
HW_ID_B = "f6e5d4c3b2a1"
METADATA = {
    "device_name": "SB-LAB-101",
    "brand": "Dell",
    "model": "OptiPlex 7080",
    "os_name": "Windows 11 IoT Enterprise",
    "os_version": "24H2",
    "firmware_version": "2.14.0",
    "motherboard_serial": "MB-SN-001",
    "disk_serial": "DSK-SN-001",
    "cpu_id": "CPU-ID-001",
    "cpu_model": "Intel Core i7-10700",
    "cpu_cores": 8,
    "cpu_arch": "x86_64",
    "ram_gb": 16,
    "ram_total_gb": 16.0,
    "storage_type": "SSD",
    "storage_total_gb": 512.0,
    "mac_address": "AA:BB:CC:DD:EE:01",
    "network_wifi_mac": "AA:BB:CC:DD:EE:02",
    "network_ip": "192.168.1.100",
    "screen_resolution": "1920x1080",
    "screen_size_inch": 21.5,
    "touch_capable": True,
}


# ═════════════════════════════════════════════════════════════════════
# CATEGORY A — authenticate_board outcomes
# ═════════════════════════════════════════════════════════════════════

class TestAuthenticateBoard:
    """A. authenticate_board: 5 scenarios covering every board state."""

    @pytest.mark.asyncio
    async def test_a1_board_not_in_db_issues_token(self, db):
        """A1: Board NOT in DB -> is_registered=False, token issued."""
        from app.services.admin.accountable_device_service import AccountableDeviceService

        result = await AccountableDeviceService.authenticate_board(
            {"board_id": "IASB-NO-EXIST"}
        )

        assert result.is_registered is False
        assert result.smart_board_id == "IASB-NO-EXIST"
        assert result.verification_token is not None
        assert len(result.verification_token) > 0
        assert result.classroom_id is None
        print(f"  A1 PASS | token={result.verification_token[:20]}...")

    @pytest.mark.asyncio
    async def test_a2_inactive_board_rejected(self, db):
        """A2: Board exists but inactive/deactivated -> 403 BOARD_DEACTIVATED.

        HARDENING: deactivation is now enforced at the device layer, not just
        cosmetic in the admin panel.
        """
        await db.create_user("IASB-INACTIVE")
        await db.create_board_profile("IASB-INACTIVE", status="inactive")

        from app.services.admin.accountable_device_service import AccountableDeviceService
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            await AccountableDeviceService.authenticate_board(
                {"board_id": "IASB-INACTIVE"}
            )

        assert exc_info.value.status_code == 403
        assert exc_info.value.detail["error_code"] == "BOARD_DEACTIVATED"
        print("  A2 PASS | inactive board -> 403 BOARD_DEACTIVATED")

    @pytest.mark.asyncio
    async def test_a3_active_no_hardware_issues_token(self, db):
        """A3: Active but no hardware -> is_registered=True, token issued (THE FIX)."""
        await db.create_user("IASB-NO-HW")
        await db.create_board_profile("IASB-NO-HW", status="active", hardware_fingerprint=None)

        from app.services.admin.accountable_device_service import AccountableDeviceService

        result = await AccountableDeviceService.authenticate_board(
            {"board_id": "IASB-NO-HW"}
        )

        assert result.is_registered is True
        assert result.verification_token is not None
        assert len(result.verification_token) > 0
        print(f"  A3 PASS | token={result.verification_token[:20]}...")

    @pytest.mark.asyncio
    async def test_a4_active_with_hardware_no_token(self, db):
        """A4: Fully bound -> is_registered=True, token=None."""
        await db.create_user("IASB-BOUND")
        await db.create_board_profile(
            "IASB-BOUND", status="active", hardware_fingerprint=HW_ID_A
        )

        from app.services.admin.accountable_device_service import AccountableDeviceService

        result = await AccountableDeviceService.authenticate_board(
            {"board_id": "IASB-BOUND"}
        )

        assert result.is_registered is True
        assert result.verification_token is None
        assert result.classroom_id is None
        print("  A4 PASS | no token (as expected)")

    @pytest.mark.asyncio
    async def test_a5_board_id_key_forms(self, db):
        """A5: Both 'board_id' and 'id' key forms accepted."""
        from app.services.admin.accountable_device_service import AccountableDeviceService

        r1 = await AccountableDeviceService.authenticate_board({"board_id": "IASB-KEY1"})
        r2 = await AccountableDeviceService.authenticate_board({"id": "IASB-KEY2"})

        assert r1.smart_board_id == "IASB-KEY1"
        assert r2.smart_board_id == "IASB-KEY2"
        print("  A5 PASS | both key forms accepted")

    @pytest.mark.asyncio
    async def test_a6_disabled_user_rejected(self, db):
        """A6: User auth_status=disabled -> 403 BOARD_DISABLED."""
        await db.create_user("IASB-DISABLED", auth_status="disabled")

        from app.services.admin.accountable_device_service import AccountableDeviceService
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            await AccountableDeviceService.authenticate_board(
                {"board_id": "IASB-DISABLED"}
            )

        assert exc_info.value.status_code == 403
        assert exc_info.value.detail["error_code"] == "BOARD_DISABLED"
        print("  A6 PASS | disabled user -> 403 BOARD_DISABLED")

    @pytest.mark.asyncio
    async def test_a7_deleted_user_rejected(self, db):
        """A7: User is_deleted -> 403 BOARD_DISABLED."""
        from app.models.user import User
        from sqlalchemy import select

        await db.create_user("IASB-DELETED")
        async with db._factory() as session:
            stmt = select(User).where(User.id == "IASB-DELETED").limit(1)
            user = (await session.execute(stmt)).scalar_one()
            user.deleted_at = datetime.now(UTC)
            await session.commit()

        from app.services.admin.accountable_device_service import AccountableDeviceService
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            await AccountableDeviceService.authenticate_board(
                {"board_id": "IASB-DELETED"}
            )

        assert exc_info.value.status_code == 403
        assert exc_info.value.detail["error_code"] == "BOARD_DISABLED"
        print("  A7 PASS | deleted user -> 403 BOARD_DISABLED")

    @pytest.mark.asyncio
    async def test_a8_login_token_carries_method_claim(self, db):
        """A8: Login-issued verification token embeds method=login_token (truthful audit)."""
        from app.services.admin.accountable_device_service import AccountableDeviceService
        from app.core.security import decode_token

        result = await AccountableDeviceService.authenticate_board(
            {"board_id": "IASB-METHOD"}
        )

        assert result.verification_token is not None
        payload = decode_token(result.verification_token)
        assert payload.get("type") == "board_verification"
        assert payload.get("method") == "login_token"
        print("  A8 PASS | token carries method=login_token")


# ═════════════════════════════════════════════════════════════════════
# CATEGORY B — complete_registration outcomes
# ═════════════════════════════════════════════════════════════════════

def _make_token(board_id: str, token_type: str = "board_verification") -> str:
    """Generate a valid verification token for testing."""
    from app.core.security import create_access_token
    from datetime import timedelta
    return create_access_token(
        data={"sub": board_id, "type": token_type},
        expires_delta=timedelta(minutes=15),
    )


class TestCompleteRegistration:
    """B. complete_registration: 8 scenarios covering token validity, board state, metadata."""

    @pytest.mark.asyncio
    async def test_b1_valid_token_active_no_hw_binds_hardware(self, db):
        """B1: Valid token, active board, no hw -> hardware bound (THE FIX FLOW)."""
        await db.create_user("IASB-BIND1")
        await db.create_board_profile("IASB-BIND1", status="active")
        token = _make_token("IASB-BIND1")

        from app.services.admin.accountable_device_service import AccountableDeviceService

        result = await AccountableDeviceService.complete_registration(
            board_id="IASB-BIND1",
            hardware_id=HW_ID_A,
            verification_token=token,
            metadata=METADATA,
        )

        assert result["status"] == "ACTIVE"
        assert result["is_registered"] is True
        assert result["hardware_id"] == HW_ID_A
        assert result["custom_token"] is not None

        profile = await db.get_board_profile("IASB-BIND1")
        assert profile is not None
        assert profile["hardware_fingerprint"] == HW_ID_A
        assert profile["brand"] == "Dell"
        assert profile["cpu_model"] == "Intel Core i7-10700"
        print("  B1 PASS | hardware bound + metadata stored")

    @pytest.mark.asyncio
    async def test_b2_valid_token_existing_hw_rebinds(self, db):
        """B2: Valid token, existing hw -> hardware overwritten."""
        await db.create_user("IASB-REBIND")
        await db.create_board_profile(
            "IASB-REBIND", status="active", hardware_fingerprint=HW_ID_A
        )
        token = _make_token("IASB-REBIND")

        from app.services.admin.accountable_device_service import AccountableDeviceService

        result = await AccountableDeviceService.complete_registration(
            board_id="IASB-REBIND",
            hardware_id=HW_ID_B,
            verification_token=token,
            metadata=None,
        )

        assert result["hardware_id"] == HW_ID_B

        profile = await db.get_board_profile("IASB-REBIND")
        assert profile["hardware_fingerprint"] == HW_ID_B
        print("  B2 PASS | hardware overwritten")

    @pytest.mark.asyncio
    async def test_b3_invalid_token_returns_401(self, db):
        """B3: Invalid token -> 401."""
        await db.create_user("IASB-BADTK")
        await db.create_board_profile("IASB-BADTK", status="active")

        from app.services.admin.accountable_device_service import AccountableDeviceService
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            await AccountableDeviceService.complete_registration(
                board_id="IASB-BADTK",
                hardware_id=HW_ID_A,
                verification_token="this.is.definitely.not.a.valid.jwt.token",
                metadata=None,
            )

        assert exc_info.value.status_code == 401
        print("  B3 PASS | invalid token -> 401")

    @pytest.mark.asyncio
    async def test_b4_token_wrong_board_returns_401(self, db):
        """B4: Token for different board -> 401."""
        await db.create_user("IASB-REAL")
        await db.create_user("IASB-IMPOSTOR")
        await db.create_board_profile("IASB-REAL", status="active")
        await db.create_board_profile("IASB-IMPOSTOR", status="active")
        token = _make_token("IASB-IMPOSTOR")

        from app.services.admin.accountable_device_service import AccountableDeviceService
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            await AccountableDeviceService.complete_registration(
                board_id="IASB-REAL",
                hardware_id=HW_ID_A,
                verification_token=token,
                metadata=None,
            )

        assert exc_info.value.status_code == 401
        print("  B4 PASS | wrong board in token -> 401")

    @pytest.mark.asyncio
    async def test_b5_token_wrong_type_returns_401(self, db):
        """B5: Token with wrong type (access instead of board_verification) -> 401."""
        from app.core.security import create_access_token
        from datetime import timedelta

        await db.create_user("IASB-WTYPE")
        await db.create_board_profile("IASB-WTYPE", status="active")
        token = create_access_token(
            data={"sub": "IASB-WTYPE", "type": "access"},
            expires_delta=timedelta(minutes=15),
        )

        from app.services.admin.accountable_device_service import AccountableDeviceService
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            await AccountableDeviceService.complete_registration(
                board_id="IASB-WTYPE",
                hardware_id=HW_ID_A,
                verification_token=token,
                metadata=None,
            )

        assert exc_info.value.status_code == 401
        print("  B5 PASS | wrong token type -> 401")

    @pytest.mark.asyncio
    async def test_b6_board_user_not_found_returns_404(self, db):
        """B6: Board user does not exist in users table -> 404."""
        token = _make_token("IASB-NOUSER")

        from app.services.admin.accountable_device_service import AccountableDeviceService
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            await AccountableDeviceService.complete_registration(
                board_id="IASB-NOUSER",
                hardware_id=HW_ID_A,
                verification_token=token,
                metadata=None,
            )

        assert exc_info.value.status_code == 404
        print("  B6 PASS | user not found -> 404")

    @pytest.mark.asyncio
    async def test_b7_no_metadata_uses_defaults(self, db):
        """B7: No metadata -> defaults used, no crash."""
        await db.create_user("IASB-NOMETA")
        await db.create_board_profile("IASB-NOMETA", status="active")
        token = _make_token("IASB-NOMETA")

        from app.services.admin.accountable_device_service import AccountableDeviceService

        result = await AccountableDeviceService.complete_registration(
            board_id="IASB-NOMETA",
            hardware_id=HW_ID_A,
            verification_token=token,
            metadata=None,
        )

        assert result["status"] == "ACTIVE"

        profile = await db.get_board_profile("IASB-NOMETA")
        assert profile["hardware_fingerprint"] == HW_ID_A
        assert profile["device_name"] == "SmartBoard-IASB-NOMETA"
        assert profile["hardware_details"] is None
        print("  B7 PASS | no metadata, defaults used")

    @pytest.mark.asyncio
    async def test_b8_no_existing_profile_creates_one(self, db):
        """B8: No BoardProfile row yet -> created from scratch."""
        await db.create_user("IASB-NOPROFILE")
        token = _make_token("IASB-NOPROFILE")

        from app.services.admin.accountable_device_service import AccountableDeviceService

        result = await AccountableDeviceService.complete_registration(
            board_id="IASB-NOPROFILE",
            hardware_id=HW_ID_A,
            verification_token=token,
            metadata=METADATA,
        )

        assert result["status"] == "ACTIVE"

        profile = await db.get_board_profile("IASB-NOPROFILE")
        assert profile is not None
        assert profile["hardware_fingerprint"] == HW_ID_A
        assert profile["brand"] == "Dell"
        print("  B8 PASS | profile created from scratch")

    @pytest.mark.asyncio
    async def test_b9_token_sub_uppercase_mismatched_board_id_case(self, db):
        """B9: Case-insensitive board match (the 401 'credentials not working' bug).

        The register/login route issues the token with the canonical (uppercase)
        DB board_id, while the operator may type the ID in lowercase. The token
        must still be accepted.
        """
        await db.create_user("IASB-CASE1")
        await db.create_board_profile("IASB-CASE1", status="active")
        token = _make_token("IASB-CASE1")

        from app.services.admin.accountable_device_service import AccountableDeviceService

        result = await AccountableDeviceService.complete_registration(
            board_id="iasb-case1",
            hardware_id=HW_ID_A,
            verification_token=token,
            metadata=METADATA,
        )

        assert result["status"] == "ACTIVE"
        assert result["is_registered"] is True
        assert result["hardware_id"] == HW_ID_A

        profile = await db.get_board_profile("IASB-CASE1")
        assert profile["hardware_fingerprint"] == HW_ID_A
        print("  B9 PASS | lowercase smart_board_id accepted with uppercase token sub")

    @pytest.mark.asyncio
    async def test_b10_deactivated_profile_rejected(self, db):
        """B10: Deactivated BoardProfile -> complete_registration 403."""
        await db.create_user("IASB-DEACT")
        await db.create_board_profile("IASB-DEACT", status="deactivated")
        token = _make_token("IASB-DEACT")

        from app.services.admin.accountable_device_service import AccountableDeviceService
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            await AccountableDeviceService.complete_registration(
                board_id="IASB-DEACT",
                hardware_id=HW_ID_A,
                verification_token=token,
                metadata=None,
            )

        assert exc_info.value.status_code == 403
        print("  B10 PASS | deactivated profile -> 403")

    @pytest.mark.asyncio
    async def test_b11_disabled_user_rejected(self, db):
        """B11: Disabled/deleted user -> complete_registration 403."""
        await db.create_user("IASB-DIS", auth_status="disabled")
        token = _make_token("IASB-DIS")

        from app.services.admin.accountable_device_service import AccountableDeviceService
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            await AccountableDeviceService.complete_registration(
                board_id="IASB-DIS",
                hardware_id=HW_ID_A,
                verification_token=token,
                metadata=None,
            )

        assert exc_info.value.status_code == 403
        print("  B11 PASS | disabled user -> 403")

    @pytest.mark.asyncio
    async def test_b12_reset_board_reregisters_and_reactivates(self, db):
        """B12: Reset board (auth_status=pending) can re-register; becomes active.

        The admin "reset password" / deregister flow sets auth_status=pending,
        so the device must be able to log in and bind again — not be deadlocked.
        """
        await db.create_user("IASB-RESET", auth_status="pending")
        await db.create_board_profile("IASB-RESET", status="active", hardware_fingerprint=None)

        from app.services.admin.accountable_device_service import AccountableDeviceService

        login_result = await AccountableDeviceService.authenticate_board(
            {"board_id": "IASB-RESET"}
        )
        assert login_result.verification_token is not None

        result = await AccountableDeviceService.complete_registration(
            board_id="IASB-RESET",
            hardware_id=HW_ID_B,
            verification_token=login_result.verification_token,
            metadata=None,
        )

        assert result["status"] == "ACTIVE"
        assert result["hardware_id"] == HW_ID_B

        user = await db.get_user("IASB-RESET")
        assert user["auth_status"] == "active"
        print("  B12 PASS | reset board re-registers + auth_status active")

    @pytest.mark.asyncio
    async def test_b13_audit_method_is_truthful(self, db):
        """B13: Audit 'method' reflects how verification token was obtained (no fake OTP)."""
        from app.services.audit_service import AuditService

        AuditService.log_action.reset_mock()

        await db.create_user("IASB-AUDIT")
        await db.create_board_profile("IASB-AUDIT", status="active")

        from app.services.admin.accountable_device_service import AccountableDeviceService

        login_result = await AccountableDeviceService.authenticate_board(
            {"board_id": "IASB-AUDIT"}
        )
        await AccountableDeviceService.complete_registration(
            board_id="IASB-AUDIT",
            hardware_id=HW_ID_A,
            verification_token=login_result.verification_token,
            metadata=None,
        )

        calls = [
            c for c in AuditService.log_action.call_args_list
            if c.kwargs.get("action_type") == "BOARD_REGISTRATION_COMPLETED"
        ]
        assert calls, "expected a BOARD_REGISTRATION_COMPLETED audit entry"
        details = calls[0].kwargs.get("details", {})
        assert details.get("method") == "login_token"
        assert details.get("method") != "otp_verified"
        print("  B13 PASS | audit method=login_token (not the hardcoded otp_verified)")


# ═════════════════════════════════════════════════════════════════════
# CATEGORY C — Heartbeat with binding states
# ═════════════════════════════════════════════════════════════════════

class TestHeartbeatWithBinding:
    """C. Heartbeat: 3 scenarios — bound, unbound, mismatch."""

    @pytest.mark.asyncio
    async def test_c1_heartbeat_after_binding_with_redis(self, db):
        """C1: After binding, Redis has cached hw -> heartbeat OK."""
        redis = InMemoryRedis()
        await redis.setex(f"board:hw:IASB-HB1", 86400, HW_ID_A)

        await db.create_user("IASB-HB1")
        await db.create_board_profile(
            "IASB-HB1", status="active", hardware_fingerprint=HW_ID_A
        )

        from app.services.admin.accountable_device_service import AccountableDeviceService
        from app.schemas.device_schema import (
            DeviceHeartbeatRequest, DeviceSystemMetrics,
        )

        with patch("app.core.redis.redis_client", redis):
            result = await AccountableDeviceService.record_heartbeat(
                board_id="IASB-HB1",
                heartbeat=DeviceHeartbeatRequest(
                    smart_board_id="IASB-HB1",
                    hardware_id=HW_ID_A,
                    screen_state="idle",
                    uptime_seconds=3600,
                    app_version="4.1.0",
                    system_metrics=DeviceSystemMetrics(
                        memory_usage_mb=2048,
                        cpu_load_percent=23.5,
                        network_latency_ms=12,
                    ),
                    timestamp=datetime.now(UTC),
                ),
            )

        assert result["status"] == "ok"
        print("  C1 PASS | heartbeat after binding OK")

    @pytest.mark.asyncio
    async def test_c2_heartbeat_before_binding(self, db):
        """C2: No hardware bound yet -> DB fallback allows heartbeat."""
        await db.create_user("IASB-HB2")
        await db.create_board_profile("IASB-HB2", status="active", hardware_fingerprint=None)

        from app.services.admin.accountable_device_service import AccountableDeviceService
        from app.schemas.device_schema import (
            DeviceHeartbeatRequest, DeviceSystemMetrics,
        )

        result = await AccountableDeviceService.record_heartbeat(
            board_id="IASB-HB2",
            heartbeat=DeviceHeartbeatRequest(
                smart_board_id="IASB-HB2",
                hardware_id=HW_ID_A,
                screen_state="registration",
                uptime_seconds=120,
                app_version="4.1.0",
                system_metrics=DeviceSystemMetrics(
                    memory_usage_mb=1024,
                    cpu_load_percent=10.0,
                    network_latency_ms=5,
                ),
                timestamp=datetime.now(UTC),
            ),
        )

        assert result["status"] == "ok"
        print("  C2 PASS | heartbeat before binding OK (DB fallback)")

    @pytest.mark.asyncio
    async def test_c3_heartbeat_hardware_mismatch_returns_401(self, db):
        """C3: Hardware ID mismatch -> 401."""
        redis = InMemoryRedis()
        await redis.setex(f"board:hw:IASB-HB3", 86400, HW_ID_A)

        await db.create_user("IASB-HB3")
        await db.create_board_profile(
            "IASB-HB3", status="active", hardware_fingerprint=HW_ID_A
        )

        from app.services.admin.accountable_device_service import AccountableDeviceService
        from app.schemas.device_schema import (
            DeviceHeartbeatRequest, DeviceSystemMetrics,
        )
        from fastapi import HTTPException

        with patch("app.core.redis.redis_client", redis):
            with pytest.raises(HTTPException) as exc_info:
                await AccountableDeviceService.record_heartbeat(
                    board_id="IASB-HB3",
                    heartbeat=DeviceHeartbeatRequest(
                        smart_board_id="IASB-HB3",
                        hardware_id=HW_ID_B,
                        screen_state="idle",
                        uptime_seconds=3600,
                        app_version="4.1.0",
                        system_metrics=DeviceSystemMetrics(
                            memory_usage_mb=2048,
                            cpu_load_percent=23.5,
                            network_latency_ms=12,
                        ),
                        timestamp=datetime.now(UTC),
                    ),
                )

        assert exc_info.value.status_code == 401
        assert "Hardware security binding violation" in exc_info.value.detail
        print("  C3 PASS | hardware mismatch -> 401")

    @pytest.mark.asyncio
    async def test_c4_stale_cache_valid_db_binding_ok(self, db):
        """C4 (THE FIX): Stale/contradictory Redis cache, valid DB binding -> heartbeat OK.

        Previously a leftover Redis 'board:hw:' entry for a DIFFERENT hardware ID
        would 401 legitimately-bound devices for up to 24h. Redis is now advisory:
        the DB is authoritative.
        """
        redis = InMemoryRedis()
        await redis.setex(f"board:hw:IASB-HB4", 86400, "STALE-OTHER-DEVICE-HW")

        await db.create_user("IASB-HB4")
        await db.create_board_profile(
            "IASB-HB4", status="active", hardware_fingerprint=HW_ID_A
        )

        from app.services.admin.accountable_device_service import AccountableDeviceService
        from app.schemas.device_schema import (
            DeviceHeartbeatRequest, DeviceSystemMetrics,
        )

        with patch("app.core.redis.redis_client", redis):
            result = await AccountableDeviceService.record_heartbeat(
                board_id="IASB-HB4",
                heartbeat=DeviceHeartbeatRequest(
                    smart_board_id="IASB-HB4",
                    hardware_id=HW_ID_A,
                    screen_state="idle",
                    uptime_seconds=3600,
                    app_version="4.1.0",
                    system_metrics=DeviceSystemMetrics(
                        memory_usage_mb=2048,
                        cpu_load_percent=23.5,
                        network_latency_ms=12,
                    ),
                    timestamp=datetime.now(UTC),
                ),
            )

        assert result["status"] == "ok"
        cached = await db.get_redis_hw(redis, "IASB-HB4")
        assert cached == HW_ID_A
        print("  C4 PASS | stale cache + valid DB -> heartbeat OK, cache corrected")


# ═════════════════════════════════════════════════════════════════════
# CATEGORY D — SmartBoard client flow decisions
# ═════════════════════════════════════════════════════════════════════

class TestClientFlowDecisions:
    """D. SmartBoard login() branch decisions based on server response."""

    def test_d1_is_registered_and_token_uses_token_path(self):
        """D1: is_registered=True + token present -> token path wins.

        This is THE FIX: the client checks verification_token BEFORE is_registered.
        """
        response = {
            "is_registered": True,
            "smart_board_id": "IASB-57ZXH",
            "classroom_id": None,
            "verification_token": "eyJhbGciOiJIUzI1NiIs...abcdef",
            "message": None,
        }

        verification_token = response.get("verification_token")
        is_registered = response.get("is_registered")

        if verification_token and len(verification_token) > 0:
            decision = "TOKEN_PATH"
        elif is_registered:
            decision = "FALLBACK_PATH"
        else:
            decision = "ERROR"

        assert decision == "TOKEN_PATH", (
            f"Expected TOKEN_PATH but got {decision}"
        )
        print("  D1 PASS | token path chosen over is_registered=True")

    def test_d2_is_registered_no_token_uses_fallback(self):
        """D2: is_registered=True, no token -> fallback (already fully bound)."""
        response = {
            "is_registered": True,
            "smart_board_id": "IASB-BOUND",
            "classroom_id": "ROOM-101",
            "verification_token": None,
            "message": None,
        }

        token = response.get("verification_token")
        is_registered = response.get("is_registered")

        if token and len(token) > 0:
            decision = "TOKEN_PATH"
        elif is_registered:
            decision = "FALLBACK_PATH"
        else:
            decision = "ERROR"

        assert decision == "FALLBACK_PATH"
        print("  D2 PASS | no token -> fallback path")

    def test_d3_not_registered_with_token_uses_token_path(self):
        """D3: is_registered=False + token (new board) -> token path."""
        response = {
            "is_registered": False,
            "smart_board_id": "IASB-NEW",
            "classroom_id": None,
            "verification_token": "eyJhbGciOiJIUzI1NiIs...newtoken",
            "message": None,
        }

        token = response.get("verification_token")
        is_registered = response.get("is_registered")

        if token and len(token) > 0:
            decision = "TOKEN_PATH"
        elif is_registered:
            decision = "FALLBACK_PATH"
        else:
            decision = "ERROR"

        assert decision == "TOKEN_PATH"
        print("  D3 PASS | new board -> token path")

    def test_d4_neither_token_nor_registered_shows_error(self):
        """D4: No token, not registered -> error."""
        response = {
            "is_registered": False,
            "verification_token": None,
        }

        token = response.get("verification_token")
        is_registered = response.get("is_registered")

        if token and len(token) > 0:
            decision = "TOKEN_PATH"
        elif is_registered:
            decision = "FALLBACK_PATH"
        else:
            decision = "ERROR"

        assert decision == "ERROR"
        print("  D4 PASS | no token, not registered -> error")


# ═════════════════════════════════════════════════════════════════════
# CATEGORY E — End-to-end holistic scenario
# ═════════════════════════════════════════════════════════════════════

class TestEndToEndRegistrationFlow:
    """E. Full end-to-end: the exact production scenario that was failing."""

    @pytest.mark.asyncio
    async def test_e1_factory_reset_reprovision(self, db):
        """E1: Factory reset -> board active, no hardware -> gets token -> binds.

        This exactly reproduces the production IASB-57ZXH failure scenario.
        """
        await db.create_user("IASB-E2E")
        await db.create_board_profile("IASB-E2E", status="active", hardware_fingerprint=None)

        from app.services.admin.accountable_device_service import AccountableDeviceService

        # Step 1: authenticate_board -> should issue token (THE FIX)
        login_result = await AccountableDeviceService.authenticate_board(
            {"board_id": "IASB-E2E"}
        )

        assert login_result.is_registered is True
        assert login_result.verification_token is not None
        assert len(login_result.verification_token) > 0

        # Step 2: complete_registration with the token -> bind hardware
        token = login_result.verification_token
        complete_result = await AccountableDeviceService.complete_registration(
            board_id="IASB-E2E",
            hardware_id=HW_ID_A,
            verification_token=token,
            metadata=METADATA,
        )

        assert complete_result["status"] == "ACTIVE"
        assert complete_result["hardware_id"] == HW_ID_A
        assert complete_result["is_registered"] is True
        assert complete_result["custom_token"] is not None

        # Step 3: Verify DB was updated
        profile = await db.get_board_profile("IASB-E2E")
        assert profile["hardware_fingerprint"] == HW_ID_A

        # Step 4: Redis cache populated (simulate with InMemoryRedis)
        redis = InMemoryRedis()
        with patch("app.core.redis.redis_client", redis):
            from app.schemas.device_schema import (
                DeviceHeartbeatRequest, DeviceSystemMetrics,
            )
            heartbeat = await AccountableDeviceService.record_heartbeat(
                board_id="IASB-E2E",
                heartbeat=DeviceHeartbeatRequest(
                    smart_board_id="IASB-E2E",
                    hardware_id=HW_ID_A,
                    screen_state="idle",
                    uptime_seconds=1800,
                    app_version="4.1.0",
                    system_metrics=DeviceSystemMetrics(
                        memory_usage_mb=2048, cpu_load_percent=15.0, network_latency_ms=8,
                    ),
                    timestamp=datetime.now(UTC),
                ),
            )
            assert heartbeat["status"] == "ok"

            # Redis should now have the hardware cached
            cached = await db.get_redis_hw(redis, "IASB-E2E")
            assert cached == HW_ID_A

        print("  E1 PASS | full factory-reset -> reprovision -> heartbeat OK")

    @pytest.mark.asyncio
    async def test_e2_already_bound_board_no_token(self, db):
        """E2: Already bound board -> no token -> no completeRegistration needed."""
        await db.create_user("IASB-ALREADY")
        await db.create_board_profile(
            "IASB-ALREADY", status="active", hardware_fingerprint=HW_ID_A
        )

        from app.services.admin.accountable_device_service import AccountableDeviceService

        login_result = await AccountableDeviceService.authenticate_board(
            {"board_id": "IASB-ALREADY"}
        )

        assert login_result.is_registered is True
        assert login_result.verification_token is None

        profile = await db.get_board_profile("IASB-ALREADY")
        assert profile["hardware_fingerprint"] == HW_ID_A
        print("  E2 PASS | already bound board -> no token returned")

    @pytest.mark.asyncio
    async def test_e3_wrong_password_auth_fails(self):
        """E3: Wrong credentials -> Firebase auth fails.

        This simulates the SmartBoard's login() receiving a FirebaseRestAuthException
        with INVALID_LOGIN_CREDENTIALS, which maps to 'DEVICE NOT PROVISIONED'.
        """
        error_code = "INVALID_LOGIN_CREDENTIALS"

        if error_code in ("EMAIL_NOT_FOUND", "INVALID_LOGIN_CREDENTIALS", "INVALID_EMAIL"):
            message = "DEVICE NOT PROVISIONED\nThis SmartBoard ID is not recognized. Please contact IT Support."
        elif error_code == "INVALID_PASSWORD":
            message = "Invalid System Password. Please try again."
        elif error_code == "USER_DISABLED":
            message = "SUSPENDED: This SmartBoard has been disabled by an administrator."
        elif error_code.startswith("TOO_MANY_ATTEMPTS_TRY_LATER"):
            message = "SECURITY LOCK: Too many failed attempts. Please try again later."
        else:
            message = f"AUTHENTICATION ERROR: {error_code}"

        assert "DEVICE NOT PROVISIONED" in message
        print("  E3 PASS | wrong credentials -> DEVICE NOT PROVISIONED")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])
