from typing import Any, Optional

from pydantic import BaseModel, Field


class FeatureFlags(BaseModel):
    enable_analytics: bool = True
    enable_documents: bool = True
    enable_notifications: bool = True
    enable_workspace: bool = True
    enable_video_background: bool = False
    kiosk_mode: str = "fullscreen"
    qr_rotation_interval_ms: int = 5000
    session_window_seconds: int = 300
    debug_buttons_hidden: bool = True


class ForceUpdate(BaseModel):
    minimum_version: str
    download_url: str
    sha256: str | None = None
    force: bool = False
    rollout_percentage: int = 100
    release_notes: str | None = None
    published_at: str | None = None


class BoardConfigResponse(BaseModel):
    config_version: int
    issued_at: str
    flags: FeatureFlags | None = None
    ui: dict[str, Any] | None = None
    force_update: ForceUpdate | None = None


class BoardConfigSetFlagsRequest(BaseModel):
    institution_id: str | None = None
    board_ids: list[str] | None = None
    flags: dict[str, Any]


class BoardConfigForceUpdateRequest(BaseModel):
    institution_id: str | None = None
    board_ids: list[str] | None = None
    update: ForceUpdate


class BoardVersionInfo(BaseModel):
    board_id: str
    current_version: str | None = None
    status: str | None = None
    last_update_at: str | None = None
    rollback_count: int = 0
    stable_startups: int = 0
