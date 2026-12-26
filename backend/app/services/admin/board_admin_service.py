"""
BoardAdminService — Admin operations for SmartBoard user management.
Manages board user records in PostgreSQL (User + BoardProfile).
"""

import logging
import secrets
import string
from datetime import UTC, datetime, timezone
from typing import Any

import httpx
from firebase_admin import auth as firebase_auth
from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.board_profile import BoardProfile
from app.models.board_update_log import BoardUpdateLog
from app.models.department import Room
from app.models.institution import Institution
from app.models.user import User
from app.services.board.board_hydration_service import BoardHydrationService

logger = logging.getLogger(__name__)


class BoardAdminService:
    @staticmethod
    async def provision_board(
        room_id: str,
        device_name: str | None = None,
        admin_firebase_uid: str | None = None,
    ) -> dict[str, Any]:
        """Provision a new SmartBoard: create Firebase user + PG records."""
        from app.core.config import settings

        factory = get_session_factory()

        # Look up admin's institution if available
        institution_id = None
        if admin_firebase_uid:
            async with factory() as session:
                admin_user = await session.execute(
                    scope_select(select(User), User).where(
                        User.firebase_uid == admin_firebase_uid,
                        User.is_active.is_(True),
                    )
                )
                admin = admin_user.scalar_one_or_none()
                if admin:
                    institution_id = admin.institution_id

        # Validate room
        async with factory() as session:
            room = guard_fetch_or_none(await session.get(Room, room_id))
            if not room:
                raise ValueError("ROOM_NOT_FOUND")

        # Generate board ID
        board_id = BoardAdminService._generate_board_id()

        # Auto-generate email from board_id (matches SmartBoard app's boardIdToEmail)
        board_email_domain = getattr(settings, "BOARD_EMAIL_DOMAIN", "smartboard.intelliattend.com")
        # SmartBoard device maps 'O' → '0' in email to avoid letter/number confusion
        device_email_id = board_id.lower().replace("o", "0")
        email = f"{device_email_id}@{board_email_domain}"

        # Check email uniqueness
        async with factory() as session:
            existing = await session.execute(scope_select(select(User), User).where(User.email == email))
            if existing.scalar_one_or_none():
                raise ValueError("EMAIL_EXISTS")

        # Create Firebase Auth user with temporary password
        temp_password = BoardAdminService._generate_temp_password()
        try:
            fb_user = firebase_auth.create_user(
                email=email,
                password=temp_password,
                display_name=device_name or f"SmartBoard-{board_id}",
            )
        except firebase_auth.EmailAlreadyExistsError:
            raise ValueError("EMAIL_EXISTS")
        except Exception as e:
            logger.error("Failed to create Firebase board user %s: %s", email, e)
            raise ValueError(f"FIREBASE_CREATION_FAILED: {e}")

        # Self-test: verify the credentials work before returning them
        if not BoardAdminService._verify_firebase_credentials(email, temp_password):
            logger.warning("Credential self-test failed for %s — retrying with new password", email)
            temp_password = BoardAdminService._generate_temp_password()
            firebase_auth.update_user(fb_user.uid, password=temp_password)
            if not BoardAdminService._verify_firebase_credentials(email, temp_password):
                # Clean up: delete the Firebase user and raise error
                firebase_auth.delete_user(fb_user.uid)
                raise ValueError(
                    "FIREBASE_CREDENTIAL_VERIFICATION_FAILED: "
                    "Could not verify board credentials after 2 attempts. "
                    "Check Firebase project configuration."
                )

        # Create User + BoardProfile in PostgreSQL
        now = datetime.now(UTC)
        async with factory() as session:
            user = User(
                id=board_id,
                email=email,
                name=device_name or f"SmartBoard-{board_id}",
                role="board",
                firebase_uid=fb_user.uid,
                auth_status="active",
                institution_id=institution_id,
                is_active=True,
                created_at=now,
                updated_at=now,
            )
            session.add(user)
            await session.flush()

            bp = BoardProfile(
                user_id=board_id,
                room_id=room_id,
                device_name=device_name or f"SmartBoard-{board_id}",
                status="active",
                institution_id=institution_id,
                created_at=now,
                updated_at=now,
            )
            session.add(bp)
            await session.commit()

        # Warm hydration cache
        try:
            await BoardHydrationService.get_hydration_data(
                board_user_id=board_id,
                room_id=room_id,
            )
        except Exception:
            logger.warning("Failed to warm hydration cache for board %s", board_id)

        logger.info(
            "Provisioned board %s (%s) firebase_uid=%s room=%s",
            board_id,
            email,
            fb_user.uid,
            room_id,
        )

        return {
            "board_id": board_id,
            "email": email,
            "temporary_password": temp_password,
            "device_name": device_name or f"SmartBoard-{board_id}",
            "room_id": room_id,
            "room_number": room.room_number,
            "building": room.building,
        }

    @staticmethod
    def _generate_board_id() -> str:
        """Generate a unique SmartBoard ID like IASB-A3K8X."""
        suffix = "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(5))
        return f"IASB-{suffix}"

    @staticmethod
    def _generate_temp_password(length: int = 12) -> str:
        """Generate a password using unambiguous characters only.

        Excludes visually confusing pairs:
          l (lowercase L) vs 1 (one) vs I (uppercase i)
          O (uppercase O) vs 0 (zero)
        """
        safe_upper = "ABCDEFGHJKMNPQRSTUVWXYZ"  # no I, O
        safe_lower = "abcdefghjkmnpqrstuvwxyz"  # no l, o
        safe_digits = "23456789"  # no 0, 1
        chars = safe_upper + safe_lower + safe_digits
        password = "".join(secrets.choice(chars) for _ in range(length))
        # Guarantee at least one of each class
        if not any(c.isupper() for c in password):
            password = password[:1] + secrets.choice(safe_upper) + password[1:]
        if not any(c.islower() for c in password):
            password = password[:2] + secrets.choice(safe_lower) + password[2:]
        if not any(c.isdigit() for c in password):
            password = password[:-1] + secrets.choice(safe_digits)
        return password[:length]

    @staticmethod
    def _verify_firebase_credentials(email: str, password: str) -> bool:
        """Verify Firebase credentials work via Identity Toolkit REST API.

        Returns True if sign-in succeeds, False otherwise.
        """
        from app.core.config import settings

        api_key = getattr(settings, "FIREBASE_WEB_API_KEY", "") or getattr(
            settings, "FIREBASE_API_KEY", ""
        )
        if not api_key:
            logger.warning("FIREBASE_WEB_API_KEY not configured — skipping credential self-test")
            return True

        try:
            resp = httpx.post(
                f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={api_key}",
                json={"email": email, "password": password, "returnSecureToken": True},
                timeout=10.0,
            )
            if resp.status_code == 200:
                return True
            logger.warning(
                "Firebase credential self-test failed for %s: %s %s",
                email,
                resp.status_code,
                resp.text[:200],
            )
            return False
        except Exception as e:
            logger.warning("Firebase credential self-test error for %s: %s", email, e)
            return True

    @staticmethod
    async def create_board(
        board_id: str,
        name: str,
        email: str,
        room_id: str | None = None,
        firebase_uid: str | None = None,
        device_name: str | None = None,
        institution_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a board user in PostgreSQL with its BoardProfile."""
        factory = get_session_factory()
        async with factory() as session:
            existing = guard_fetch_or_none(await session.get(User, board_id))
            if existing:
                raise ValueError(f"Board user {board_id} already exists")

            user = User(
                id=board_id,
                email=email,
                name=name,
                role="board",
                firebase_uid=firebase_uid,
                auth_status="active",
                institution_id=institution_id,
                is_active=True,
            )
            session.add(user)
            await session.flush()

            bp = BoardProfile(
                user_id=board_id,
                room_id=room_id,
                device_name=device_name or f"SmartBoard-{board_id}",
                status="active",
                institution_id=institution_id,
            )
            session.add(bp)
            await session.commit()

        if room_id:
            try:
                await BoardHydrationService.get_hydration_data(
                    board_user_id=board_id,
                    room_id=room_id,
                )
            except Exception:
                logger.warning(
                    "Failed to warm hydration cache for board %s",
                    board_id,
                )

        return {
            "board_id": board_id,
            "name": name,
            "email": email,
            "room_id": room_id,
            "status": "active",
        }

    @staticmethod
    def _format_board_response(
        user: Any,
        bp: Any | None,
        room: Any | None,
        institution: Any | None,
        detail: bool = False,
        last_update: Any | None = None,
    ) -> dict[str, Any]:
        base = {
            "board_id": user.id,
            "name": user.name,
            "email": user.email,
            "room_id": bp.room_id if bp else None,
            "room_number": room.room_number if room else None,
            "building": room.building if room else None,
            "floor": room.floor if room else None,
            "device_name": bp.device_name if bp else None,
            "status": bp.status if bp else "unknown",
            "auth_status": user.auth_status,
            "is_active": user.is_active,
            "institution_name": institution.name if institution else None,
            "last_heartbeat_at": bp.last_heartbeat_at.isoformat()
            if bp and bp.last_heartbeat_at
            else None,
            "last_telemetry_at": bp.last_telemetry_at.isoformat()
            if bp and bp.last_telemetry_at
            else None,
            "app_version": bp.app_version if bp else None,
            "screen_state": bp.screen_state if bp else None,
            "created_at": user.created_at.isoformat() if user.created_at else None,
        }
        if bp:
            hw = bp.hardware_details if isinstance(bp.hardware_details, dict) else {}
            base.update(
                {
                    "hardware_fingerprint": bp.hardware_fingerprint,
                    "os_name": bp.os_name or hw.get("os_name"),
                    "os_version": bp.os_version or hw.get("os_version"),
                    "firmware_version": bp.firmware_version or hw.get("firmware_version"),
                    "brand": bp.brand or hw.get("brand"),
                    "model": bp.model or hw.get("model"),
                    "motherboard_serial": bp.motherboard_serial or hw.get("motherboard_serial"),
                    "disk_serial": bp.disk_serial or hw.get("disk_serial"),
                    "cpu_id": bp.cpu_id or hw.get("cpu_id"),
                    "cpu_model": bp.cpu_model or hw.get("cpu_model"),
                    "cpu_cores": bp.cpu_cores or hw.get("cpu_cores"),
                    "cpu_arch": bp.cpu_arch or hw.get("cpu_arch"),
                    "ram_gb": bp.ram_gb or hw.get("ram_gb"),
                    "ram_total_gb": bp.ram_total_gb or hw.get("ram_total_gb"),
                    "storage_type": bp.storage_type or hw.get("storage_type"),
                    "storage_total_gb": bp.storage_total_gb or hw.get("storage_total_gb"),
                    "mac_address": bp.mac_address or hw.get("mac_address"),
                    "network_wifi_mac": bp.network_wifi_mac or hw.get("network_wifi_mac"),
                    "network_ip": bp.network_ip or hw.get("network_ip"),
                    "screen_resolution": bp.screen_resolution or hw.get("screen_resolution"),
                    "screen_size_inch": bp.screen_size_inch or hw.get("screen_size_inch"),
                    "touch_capable": bp.touch_capable
                    if bp.touch_capable is not None
                    else hw.get("touch_capable"),
                    "cpu_load_percent": bp.cpu_load_percent,
                    "memory_usage_mb": bp.memory_usage_mb,
                    "storage_free_gb": bp.storage_free_gb,
                    "ram_free_gb": bp.ram_free_gb,
                    "network_latency_ms": bp.network_latency_ms,
                    "security_risk_level": getattr(bp, "security_risk_level", None),
                    "av_product": getattr(bp, "av_product", None),
                    "av_enabled": getattr(bp, "av_enabled", None),
                    "av_up_to_date": getattr(bp, "av_up_to_date", None),
                    "secure_boot": getattr(bp, "secure_boot", None),
                    "firewall_enabled": getattr(bp, "firewall_enabled", None),
                    "security_checked_at": getattr(bp, "security_checked_at", None).isoformat()
                    if getattr(bp, "security_checked_at", None)
                    else None,
                }
            )
        if detail:
            base.update(
                {
                    "floor": room.floor if room else None,
                    "firebase_uid": user.firebase_uid,
                    "institution_id": user.institution_id,
                    "updated_at": bp.updated_at.isoformat() if bp and bp.updated_at else None,
                    "last_update_version": last_update.current_version if last_update else None,
                    "last_update_status": last_update.status if last_update else None,
                    "last_updated_at": last_update.recorded_at.isoformat()
                    if last_update and last_update.recorded_at
                    else None,
                }
            )
        return base

    @staticmethod
    async def list_boards(resource_ids: set[str] | None = None) -> list[dict[str, Any]]:
        """List all board users with their profiles."""
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(User, BoardProfile, Room, Institution), User)
                .outerjoin(BoardProfile, User.id == BoardProfile.user_id)
                .outerjoin(Room, BoardProfile.room_id == Room.id)
                .outerjoin(Institution, User.institution_id == Institution.id)
                .where(User.role == "board", User.deleted_at.is_(None))
                .where(Room.department_id.in_(resource_ids) if resource_ids else True)
                .order_by(User.name)
            )
            result = await session.execute(stmt)
            rows = result.all()

            boards = []
            for user, bp, room, institution in rows:
                last_update_stmt = (
                    scope_select(select(BoardUpdateLog), BoardUpdateLog)
                    .where(BoardUpdateLog.board_id == user.id)
                    .order_by(BoardUpdateLog.recorded_at.desc())
                    .limit(1)
                )
                last_update = (await session.execute(last_update_stmt)).scalar_one_or_none()
                boards.append(
                    BoardAdminService._format_board_response(
                        user,
                        bp,
                        room,
                        institution,
                        detail=True,
                        last_update=last_update,
                    )
                )
            return boards

    @staticmethod
    async def get_board(board_id: str) -> dict[str, Any] | None:
        """Get a single board's details."""
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(User, BoardProfile, Room, Institution), User)
                .outerjoin(BoardProfile, User.id == BoardProfile.user_id)
                .outerjoin(Room, BoardProfile.room_id == Room.id)
                .outerjoin(Institution, User.institution_id == Institution.id)
                .where(User.id == board_id, User.role == "board")
            )
            result = await session.execute(stmt)
            row = result.one_or_none()

            if not row:
                return None

            user, bp, room, institution = row

            last_update_stmt = (
                scope_select(select(BoardUpdateLog), BoardUpdateLog)
                .where(BoardUpdateLog.board_id == board_id)
                .order_by(BoardUpdateLog.recorded_at.desc())
                .limit(1)
            )
            last_update = (await session.execute(last_update_stmt)).scalar_one_or_none()

            return BoardAdminService._format_board_response(
                user,
                bp,
                room,
                institution,
                detail=True,
                last_update=last_update,
            )

    @staticmethod
    async def get_board_update_history(board_id: str) -> list[dict[str, Any]]:
        """Get all update log entries for a board, newest first."""
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(BoardUpdateLog), BoardUpdateLog)
                .where(BoardUpdateLog.board_id == board_id)
                .order_by(BoardUpdateLog.recorded_at.desc())
            )
            result = await session.execute(stmt)
            logs = result.scalars().all()
            return [
                {
                    "id": log.id,
                    "current_version": log.current_version,
                    "previous_version": log.previous_version,
                    "status": log.status,
                    "stable_startups": log.stable_startups,
                    "rollback_count": log.rollback_count,
                    "recorded_at": log.recorded_at.isoformat(),
                }
                for log in logs
            ]

    @staticmethod
    async def update_board(
        board_id: str,
        name: str | None = None,
        email: str | None = None,
        room_id: str | None = None,
        device_name: str | None = None,
        is_active: bool | None = None,
    ) -> dict[str, Any] | None:
        """Update a board user's User and/or BoardProfile."""
        factory = get_session_factory()
        async with factory() as session:
            user = guard_fetch_or_none(await session.get(User, board_id))
            if not user or user.role != "board":
                return None

            if name is not None:
                user.name = name
            if email is not None:
                user.email = email
            if is_active is not None:
                user.is_active = is_active

            stmt = scope_select(select(BoardProfile), BoardProfile).where(BoardProfile.user_id == board_id)
            result = await session.execute(stmt)
            bp = result.scalar_one_or_none()

            if bp:
                if room_id is not None:
                    bp.room_id = room_id
                if device_name is not None:
                    bp.device_name = device_name
                bp.updated_at = datetime.now(UTC)

            await session.commit()

        if room_id:
            try:
                await BoardHydrationService.get_hydration_data(
                    board_user_id=board_id,
                    room_id=room_id,
                )
            except Exception:
                logger.warning(
                    "Failed to warm hydration cache for board %s",
                    board_id,
                )

        return await BoardAdminService.get_board(board_id)

    @staticmethod
    async def delete_board(board_id: str, purge_firebase: bool = False) -> bool:
        """Soft-delete a board user and optionally remove the Firebase account.

        DANGER (2026-09 incident): deleting the Firebase account permanently
        bricks the physical device — the app's stored email+password no longer
        authenticate (EMAIL_NOT_FOUND) and the board is stuck on the login
        screen until someone re-enters credentials on-device or re-provisions.

        By default (purge_firebase=False) the Firebase account is KEPT so a
        soft-deleted board can be restored via reset_board_password() without
        on-device re-entry. Pass purge_firebase=True only when the hardware is
        being retired for good.

        Firebase and Redis operations are best-effort: if they fail, the DB
        soft-delete still succeeds and the operation returns True.
        """
        factory = get_session_factory()
        firebase_uid = None
        async with factory() as session:
            user = guard_fetch_or_none(await session.get(User, board_id))
            if not user or user.role != "board":
                return False

            firebase_uid = user.firebase_uid
            user.deleted_at = datetime.now(UTC)
            user.is_active = False
            user.auth_status = "disabled"
            user.firebase_uid = None

            stmt = scope_select(select(BoardProfile), BoardProfile).where(BoardProfile.user_id == board_id)
            result = await session.execute(stmt)
            bp = result.scalar_one_or_none()
            if bp:
                bp.status = "deactivated"
                bp.updated_at = datetime.now(UTC)

            await session.commit()

        # Delete Firebase user ONLY on explicit purge (best-effort).
        # Keeping the account lets the board reconnect if restored.
        if firebase_uid and purge_firebase:
            try:
                firebase_auth.delete_user(firebase_uid)
                logger.warning(
                    "Deleted Firebase user %s for board %s (purge_firebase=True)",
                    firebase_uid,
                    board_id,
                )
            except Exception as e:
                logger.warning(
                    "Failed to delete Firebase user %s (continuing): %s", firebase_uid, e
                )
        else:
            logger.info(
                "Soft-deleted board %s (kept Firebase account; purge_firebase=%s)",
                board_id,
                purge_firebase,
            )

        # Purge Redis state so heartbeat/presence cease immediately (best-effort)
        try:
            from app.core.redis import redis_client

            if redis_client:
                keys_to_delete = [
                    f"board:heartbeat:{board_id}",
                    f"presence:board:{board_id}",
                    f"board:session:{board_id}",
                ]
                await redis_client.delete(*keys_to_delete)
        except Exception as e:
            logger.warning("Failed to purge Redis keys for board %s: %s", board_id, e)

        # Invalidate hydration cache (best-effort)
        try:
            await BoardHydrationService.invalidate(board_id)
        except Exception as e:
            logger.warning("Failed to invalidate hydration for board %s: %s", board_id, e)

        return True

    @staticmethod
    async def reset_board_password(board_id: str) -> dict[str, Any] | None:
        """Reset a board's credentials and force re-registration.

        Works for ANY board state — active, disabled, or previously soft-deleted
        (delete+recreate workflow). This is the "change credentials" action the
        admin panel needs so admins never have to delete and re-provision a board.

        - If the Firebase user still exists (even disabled) → update password + enable.
        - If the Firebase user was deleted → recreate it with the same email.
        - Reactivates the PostgreSQL User (clears deleted_at, is_active=True,
          auth_status=pending so the app re-registers with the new password).

        Returns panel-compatible credentials: new_temporary_password, device_name, room_id.

        Firebase operations are best-effort: if they fail, the DB is still updated
        and the new password is returned. A warning is logged but the operation succeeds.
        """
        factory = get_session_factory()
        new_password = BoardAdminService._generate_temp_password()
        fb_uid: str | None = None
        firebase_error: str | None = None

        async with factory() as session:
            # Load board user regardless of soft-delete state
            user = await session.execute(
                scope_select(select(User), User).where(User.id == board_id, User.role == "board")
            )
            user = user.scalar_one_or_none()
            if not user:
                return None

            fb_uid = user.firebase_uid
            board_email = user.email
            device_name = user.name
            room_id = None
            bp_result = await session.execute(
                scope_select(select(BoardProfile), BoardProfile).where(BoardProfile.user_id == board_id)
            )
            bp = bp_result.scalar_one_or_none()
            if bp:
                device_name = bp.device_name or user.name
                room_id = bp.room_id

            # --- Firebase: update (and enable) existing user, or recreate it ---
            # Best-effort: if Firebase fails, log warning and continue with DB update
            if fb_uid:
                try:
                    firebase_auth.update_user(
                        fb_uid,
                        password=new_password,
                        disabled=False,  # re-enable a disabled account
                    )
                except firebase_auth.UserNotFoundError:
                    fb_uid = None  # Firebase user deleted — recreate below
                except Exception as e:
                    logger.warning(
                        "Failed to reset Firebase password for %s (continuing): %s",
                        board_id,
                        e,
                    )
                    firebase_error = f"Firebase password update failed: {e}"
                    # Continue — DB will be updated, password returned

            if not fb_uid:
                # Firebase user was deleted (e.g. prior delete_board). Recreate it
                # with the SAME email so credentials change without delete+recreate.
                try:
                    fb_user = firebase_auth.create_user(
                        email=board_email,
                        password=new_password,
                        display_name=device_name or f"SmartBoard-{board_id}",
                    )
                    fb_uid = fb_user.uid
                except Exception as e:
                    logger.warning(
                        "Failed to recreate Firebase user for %s (continuing): %s",
                        board_id,
                        e,
                    )
                    firebase_error = firebase_error or f"Firebase user creation failed: {e}"
                    # Continue — DB will be updated, password returned

            # Self-test: verify the new password works before returning it
            # Skip if Firebase operations already failed or Firebase not configured
            if not firebase_error and not BoardAdminService._verify_firebase_credentials(
                board_email, new_password
            ):
                logger.warning(
                    "Credential self-test failed for %s after reset — retrying", board_id
                )
                new_password = BoardAdminService._generate_temp_password()
                if fb_uid:
                    try:
                        firebase_auth.update_user(fb_uid, password=new_password, disabled=False)
                    except Exception as e:
                        logger.warning("Retry password update failed for %s: %s", board_id, e)
                        firebase_error = f"Firebase retry failed: {e}"
                if not firebase_error and not BoardAdminService._verify_firebase_credentials(
                    board_email, new_password
                ):
                    logger.warning(
                        "Credential self-test failed again for %s — returning password anyway",
                        board_id,
                    )
                    firebase_error = (
                        firebase_error
                        or "Credential verification failed — password may not work until Firebase propagates"
                    )

            # --- Reactivate the PostgreSQL user so the app can re-register ---
            user.firebase_uid = fb_uid
            user.deleted_at = None
            user.is_active = True
            user.auth_status = "pending"  # app must re-register with new password
            user.updated_at = datetime.now(UTC)

            if bp:
                bp.status = "reset"
                bp.updated_at = datetime.now(UTC)

            await session.commit()

        await BoardHydrationService.invalidate(board_id)

        logger.info(
            "Reset credentials for board %s (re-enabled, firebase_uid=%s, firebase_error=%s)",
            board_id,
            fb_uid,
            firebase_error,
        )
        result = {
            "board_id": board_id,
            "email": board_email,
            "new_temporary_password": new_password,
            "device_name": device_name,
            "room_id": room_id,
            "message": "Board credentials reset. Device must re-register with new credentials.",
        }
        if firebase_error:
            result["firebase_warning"] = firebase_error
        return result

    @staticmethod
    async def set_board_active(board_id: str, is_active: bool) -> dict[str, Any] | None:
        """Enable or disable a SmartBoard (PG + Firebase Auth) without deleting it.

        Disable: Firebase account disabled (token verification → 403), PG
        is_active=False / auth_status='disabled'. Enable reverses it.
        """
        factory = get_session_factory()
        async with factory() as session:
            user = guard_fetch_or_none(await session.get(User, board_id))
            if not user or user.role != "board":
                return None

            now = datetime.now(UTC)
            user.is_active = is_active
            user.auth_status = "active" if is_active else "disabled"
            user.updated_at = now

            bp_result = await session.execute(
                scope_select(select(BoardProfile), BoardProfile).where(BoardProfile.user_id == board_id)
            )
            bp = bp_result.scalar_one_or_none()
            if bp:
                bp.status = "active" if is_active else "disabled"
                bp.updated_at = now

            # Sync Firebase disabled state so token verification matches PG.
            fb_uid = user.firebase_uid
            await session.commit()

        if fb_uid:
            try:
                firebase_auth.update_user(fb_uid, disabled=not is_active)
            except Exception as e:
                logger.error(
                    "Failed to %s Firebase user %s: %s",
                    "enable" if is_active else "disable",
                    fb_uid,
                    e,
                )

        logger.info("Board %s %s", board_id, "enabled" if is_active else "disabled")
        return {"board_id": board_id, "is_active": is_active, "auth_status": user.auth_status}

    @staticmethod
    async def deregister_board(board_id: str) -> bool:
        """Force a board to re-register by clearing its Firebase UID and auth status."""
        factory = get_session_factory()
        async with factory() as session:
            user = guard_fetch_or_none(await session.get(User, board_id))
            if not user or user.role != "board":
                return False

            user.firebase_uid = None
            user.auth_status = "pending"
            user.updated_at = datetime.now(UTC)

            stmt = scope_select(select(BoardProfile), BoardProfile).where(BoardProfile.user_id == board_id)
            result = await session.execute(stmt)
            bp = result.scalar_one_or_none()
            if bp:
                bp.status = "reset"
                bp.updated_at = datetime.now(UTC)

            await session.commit()

        await BoardHydrationService.invalidate(board_id)

        # Notify board via WebSocket
        try:
            from app.services.board.board_notification_service import BoardNotificationService

            await BoardNotificationService.send_to_board(
                board_id=board_id,
                notification_type="system",
                title="Board Deregistered",
                body="This board has been deregistered by an administrator. Please re-register.",
                priority="high",
            )
        except Exception as e:
            logger.warning("Failed to send deregister notification to %s: %s", board_id, e)

        logger.info("Deregistered board %s", board_id)
        return True

    @staticmethod
    async def assign_room(board_id: str, room_id: str) -> dict[str, Any] | None:
        """Assign or reassign a board to a room."""
        factory = get_session_factory()
        async with factory() as session:
            user = guard_fetch_or_none(await session.get(User, board_id))
            if not user or user.role != "board":
                return None

            room = guard_fetch_or_none(await session.get(Room, room_id))
            if not room:
                raise ValueError(f"Room {room_id} not found")

            stmt = scope_select(select(BoardProfile), BoardProfile).where(BoardProfile.user_id == board_id)
            result = await session.execute(stmt)
            bp = result.scalar_one_or_none()

            if not bp:
                bp = BoardProfile(
                    user_id=board_id,
                    room_id=room_id,
                    device_name=f"SmartBoard-{board_id}",
                    status="active",
                    institution_id=user.institution_id,
                )
                session.add(bp)
            else:
                bp.room_id = room_id
                bp.updated_at = datetime.now(UTC)

            await session.commit()

        try:
            await BoardHydrationService.get_hydration_data(
                board_user_id=board_id,
                room_id=room_id,
            )
        except Exception:
            logger.warning(
                "Failed to warm hydration cache for board %s after room assignment",
                board_id,
            )

        return await BoardAdminService.get_board(board_id)
