import json
import logging
import os
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select

from app.core import redis as redis_core
from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.board_config import BoardConfig
from app.schemas.board_config_schema import (
    BoardConfigResponse,
    FeatureFlags,
    ForceUpdate,
)

logger = logging.getLogger(__name__)

CACHE_TTL = 300


def board_config_key(board_id: str, institution_id: str | None = None) -> str | None:
    """Return the tenant-scoped board config cache key, or None if tenant is unknown."""
    from app.core.tenancy.context import get_tenant_context

    ctx = get_tenant_context()
    tenant_id = institution_id or (ctx.tenant_id if ctx else None)
    if not tenant_id or tenant_id == "*":
        return None
    return f"t:{tenant_id}:board:config:{board_id}"


async def flush_board_config_cache(institution_id: str | None = None) -> None:
    """Flush board config cache entries for one tenant only (never globally)."""
    from app.core.tenancy.context import get_tenant_context

    ctx = get_tenant_context()
    tenant_id = institution_id or (ctx.tenant_id if ctx else None)
    if not tenant_id or tenant_id == "*" or not redis_core.redis_client:
        logger.warning("No tenant context — skipping board config cache flush")
        return
    pattern = f"t:{tenant_id}:board:config:*"
    try:
        cursor = 0
        while True:
            cursor, keys = await redis_core.redis_client.scan(
                cursor=cursor, match=pattern, count=100
            )
            if keys:
                await redis_core.redis_client.delete(*keys)
            if cursor == 0:
                break
    except Exception as e:
        logger.warning("Failed to flush tenant board config caches: %s", e)


def _env_default_flags() -> dict[str, Any]:
    """Read feature flag defaults from environment variables.
    Called fresh every time — no restart needed for env var changes.
    """
    return {
        "enable_analytics": True,
        "enable_documents": os.environ.get("ENABLE_DOCUMENTS", "true").lower() == "true",
        "enable_notifications": os.environ.get("ENABLE_NOTIFICATIONS", "true").lower() == "true",
        "enable_workspace": os.environ.get("ENABLE_WORKSPACE", "true").lower() == "true",
        "enable_video_background": os.environ.get("ENABLE_VIDEO_BACKGROUND", "false").lower()
        == "true",
        "kiosk_mode": "fullscreen",
        "qr_rotation_interval_ms": int(os.environ.get("QR_ROTATION_INTERVAL_MS", "5000")),
        "session_window_seconds": int(os.environ.get("SESSION_WINDOW_SECONDS", "300")),
        "debug_buttons_hidden": True,
    }


def _build_ui_from_env() -> dict[str, Any]:
    return {
        "branding": {
            "title": os.environ.get("BRANDING_TITLE", "IntelliAttend SmartBoard"),
        },
        "labels": {
            "welcome_text": os.environ.get("WELCOME_TEXT", "Welcome to Smart Class"),
            "footer_text": os.environ.get("FOOTER_TEXT", "v5.5.0"),
        },
    }


def _build_force_update_from_env() -> dict[str, Any] | None:
    min_version = os.environ.get("UPDATE_MINIMUM_VERSION")
    if not min_version:
        return None
    # Convert 4-dot format (5.5.0.25) to Flutter format (5.5.0+25)
    from .board_update_service import BoardUpdateService

    flutter_version = BoardUpdateService._to_flutter_version(min_version)
    return {
        "minimum_version": flutter_version,
        "download_url": os.environ.get("UPDATE_DOWNLOAD_URL", ""),
        "sha256": os.environ.get("UPDATE_SHA256"),
        "force": os.environ.get("UPDATE_FORCE", "true").lower() == "true",
        "rollout_percentage": int(os.environ.get("UPDATE_ROLLOUT_PERCENTAGE", "100")),
        "release_notes": os.environ.get("UPDATE_RELEASE_NOTES"),
        "published_at": datetime.now(UTC).isoformat(),
    }


class BoardConfigService:
    @staticmethod
    async def resolve_config(
        board_id: str,
        institution_id: str | None = None,
    ) -> dict[str, Any]:
        cache_key = board_config_key(board_id, institution_id)
        if cache_key and redis_core.redis_client:
            try:
                cached = await redis_core.redis_client.get(cache_key)
                if cached:
                    return json.loads(cached)  # type: ignore[no-any-return]
            except Exception as e:
                logger.warning("Failed to read board config cache for %s: %s", board_id, e)

        config = await BoardConfigService._build_config(board_id, institution_id)

        if cache_key and redis_core.redis_client and config:
            try:
                await redis_core.redis_client.setex(cache_key, CACHE_TTL, json.dumps(config))
            except Exception as e:
                logger.warning("Failed to write board config cache for %s: %s", board_id, e)

        return config

    @staticmethod
    async def _build_config(
        board_id: str,
        institution_id: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(UTC).isoformat()

        result: dict[str, Any] = {
            "config_version": 1,
            "issued_at": now,
            "flags": _env_default_flags(),
            "ui": _build_ui_from_env(),
            "force_update": _build_force_update_from_env(),
        }

        try:
            factory = get_session_factory()
            async with factory() as session:
                configs: list[BoardConfig] = []

                # Level 0: Global config from upload-update (no board_id, no institution_id)
                global_stmt = (
                    scope_select(select(BoardConfig), BoardConfig)
                    .where(
                        BoardConfig.board_id.is_(None),
                        BoardConfig.institution_id.is_(None),
                    )
                    .order_by(BoardConfig.config_version.desc())
                    .limit(1)
                )
                global_rows = (await session.execute(global_stmt)).scalars().all()
                configs.extend(global_rows)

                if institution_id:
                    stmt = (
                        scope_select(select(BoardConfig), BoardConfig)
                        .where(
                            BoardConfig.institution_id == institution_id,
                            BoardConfig.board_id.is_(None),
                        )
                        .order_by(BoardConfig.config_version.desc())
                        .limit(1)
                    )
                    rows = (await session.execute(stmt)).scalars().all()
                    configs.extend(rows)

                stmt = (
                    scope_select(select(BoardConfig), BoardConfig)
                    .where(BoardConfig.board_id == board_id)
                    .order_by(BoardConfig.config_version.desc())
                    .limit(1)
                )
                rows = (await session.execute(stmt)).scalars().all()
                configs.extend(rows)

                base_flags = dict(result["flags"])
                for cfg in configs:
                    if cfg.config_version > result["config_version"]:
                        result["config_version"] = cfg.config_version
                        result["issued_at"] = cfg.updated_at.isoformat() if cfg.updated_at else now
                    if cfg.flags:
                        merged = dict(base_flags)
                        merged.update(cfg.flags)
                        result["flags"] = merged
                    if cfg.ui_overrides:
                        ui = dict(result.get("ui") or {})
                        ui.update(cfg.ui_overrides)
                        result["ui"] = ui
                    if cfg.force_update:
                        fu = dict(result.get("force_update") or {})
                        fu.update(cfg.force_update)
                        result["force_update"] = fu

        except Exception as e:
            logger.warning("Failed to load board config: %s", e)

        return result

    @staticmethod
    async def get_institution_flags(institution_id: str | None = None) -> dict[str, Any]:
        """Return the latest institution-level persisted flags (or empty dict)."""
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(BoardConfig), BoardConfig)
                .where(
                    BoardConfig.institution_id == institution_id,
                    BoardConfig.board_id.is_(None),
                )
                .order_by(BoardConfig.config_version.desc())
                .limit(1)
            )
            row = (await session.execute(stmt)).scalars().first()
        return dict(row.flags) if row and row.flags else {}

    @staticmethod
    async def set_flags(
        institution_id: str | None = None,
        board_id: str | None = None,
        flags: dict[str, Any] | None = None,
    ) -> BoardConfig:
        factory = get_session_factory()
        async with factory() as session:
            max_ver = await session.scalar(select(func.max(BoardConfig.config_version)))
            config = BoardConfig(
                board_id=board_id,
                institution_id=institution_id,
                flags=flags or {},
                config_version=(max_ver or 0) + 1,
                updated_at=datetime.now(UTC),
            )
            session.add(config)
            await session.commit()
            await session.refresh(config)

        cache_key = board_config_key(board_id, institution_id) if board_id else None
        if cache_key and redis_core.redis_client:
            try:
                await redis_core.redis_client.delete(cache_key)
            except Exception as e:
                logger.warning("Failed to invalidate board config cache for %s: %s", board_id, e)

        if board_id is None:
            await flush_board_config_cache(institution_id)

        return config

    @staticmethod
    async def set_force_update(
        institution_id: str | None = None,
        board_id: str | None = None,
        update: dict[str, Any] | None = None,
        audit_event_ids: list[str] | None = None,
    ) -> BoardConfig:
        factory = get_session_factory()
        async with factory() as session:
            max_ver = await session.scalar(select(func.max(BoardConfig.config_version)))
            config = BoardConfig(
                board_id=board_id,
                institution_id=institution_id,
                force_update=update or {},
                config_version=(max_ver or 0) + 1,
                updated_at=datetime.now(UTC),
            )
            session.add(config)
            if audit_event_ids:
                # Platform-context commits require an audit marker in this
                # session (enforce_platform_audit). Callers that already
                # recorded the audit in their own transaction (e.g. firmware
                # activation) propagate the marker ids here.
                session.info["platform_audit_event_ids"] = list(audit_event_ids)
            await session.commit()
            await session.refresh(config)

        if board_id is None:
            await flush_board_config_cache(institution_id)
        else:
            cache_key = board_config_key(board_id, institution_id)
            if cache_key and redis_core.redis_client:
                try:
                    await redis_core.redis_client.delete(cache_key)
                except Exception as e:
                    logger.warning(
                        "Failed to invalidate board config cache for %s: %s", board_id, e
                    )

        return config

    @staticmethod
    async def get_version_distribution() -> list[dict[str, Any]]:
        from sqlalchemy import func

        from app.models.board_update_log import BoardUpdateLog

        factory = get_session_factory()
        async with factory() as session:
            latest_per_board = (
                scope_select(select(
                    BoardUpdateLog.board_id,
                    func.max(BoardUpdateLog.recorded_at).label("max_ts"),
                ), BoardUpdateLog)
                .group_by(BoardUpdateLog.board_id)
                .subquery()
            )

            stmt = scope_select(select(BoardUpdateLog), BoardUpdateLog).join(
                latest_per_board,
                (BoardUpdateLog.board_id == latest_per_board.c.board_id)
                & (BoardUpdateLog.recorded_at == latest_per_board.c.max_ts),
            )
            rows = (await session.execute(stmt)).scalars().all()

        return [
            {
                "board_id": row.board_id,
                "current_version": row.current_version,
                "status": row.status,
                "last_update_at": row.recorded_at.isoformat() if row.recorded_at else None,
                "rollback_count": row.rollback_count,
                "stable_startups": row.stable_startups,
            }
            for row in rows
        ]
