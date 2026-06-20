"""
V2 Version Check API — Force Update / Brick Wall for Outdated Clients.

The mobile app calls this on every boot. If the installed version is below
MINIMUM_REQUIRED_VERSION the response includes `update_required: true` and
the app shows a full-screen lockout with a download button.
"""

import logging

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.core.config import settings

logger = logging.getLogger(__name__)

router = APIRouter()


class VersionCheckRequest(BaseModel):
    app_version: str = Field(..., description="Version string from the mobile app (e.g. 1.0.0)")
    platform: str | None = Field(None, description="android or ios")
    device_model: str | None = Field(None, description="Device model string")


class VersionCheckResponse(BaseModel):
    success: bool = True
    update_required: bool = Field(..., description="True if the client MUST update before using the app")
    minimum_required_version: str = Field(..., description="The oldest version allowed")
    latest_version: str = Field(..., description="The current latest published version")
    download_url: str | None = Field(None, description="URL to download the new APK (set only when update_required)")
    force_update: bool = Field(True, description="If true the app shows a brick-wall screen")
    message: str = Field("", description="Human-readable advisory for the lock screen")


def _compare_versions(installed: str, minimum: str) -> bool:
    """True if installed >= minimum (semver comparison)."""
    try:
        inst_parts = [int(x) for x in installed.split(".")]
        min_parts = [int(x) for x in minimum.split(".")]
        max_len = max(len(inst_parts), len(min_parts))
        while len(inst_parts) < max_len:
            inst_parts.append(0)
        while len(min_parts) < max_len:
            min_parts.append(0)
        return inst_parts >= min_parts
    except (ValueError, AttributeError):
        return False


@router.post("/system/version-check", response_model=VersionCheckResponse)
async def version_check(req: VersionCheckRequest):
    minimum = settings.MINIMUM_REQUIRED_VERSION
    latest = settings.LATEST_VERSION

    is_valid = _compare_versions(req.app_version, minimum)

    if not is_valid:
        logger.info(
            "Version check rejected",
            extra={
                "app_version": req.app_version,
                "minimum_required": minimum,
                "platform": req.platform,
            },
        )
        return VersionCheckResponse(
            success=True,
            update_required=True,
            minimum_required_version=minimum,
            latest_version=latest,
            download_url=settings.APK_DOWNLOAD_URL if settings.APK_DOWNLOAD_URL else None,
            force_update=True,
            message=(
                f"Your app version ({req.app_version}) is no longer supported. "
                f"Please update to the latest version ({latest}) to continue."
            ),
        )

    return VersionCheckResponse(
        success=True,
        update_required=False,
        minimum_required_version=minimum,
        latest_version=latest,
        download_url=None,
        force_update=False,
        message="",
    )
