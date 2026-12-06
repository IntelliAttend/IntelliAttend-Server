"""Handover HTTP surface guards and replay contract."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from app.services.onboarding.onboarding_service import HandoverResult

ROUTER = (
    Path(__file__).resolve().parents[2]
    / "app" / "modules" / "platform" / "router.py"
).read_text(encoding="utf-8")
MAIN = (
    Path(__file__).resolve().parents[2] / "main.py"
).read_text(encoding="utf-8")


def test_handover_routes_and_raw_secret_handler_are_mounted():
    assert '"/api/v1/platform/setup/handover"' in ROUTER
    assert '"/api/v1/platform/setup/handover/{institution_id}"' in ROUTER
    assert '"error_code": "HANDOVER_GATE_BLOCKED"' in ROUTER
    assert "@app.exception_handler(RawSecretRejectedError)" in MAIN
    assert "HTTP_422_UNPROCESSABLE_ENTITY" in MAIN


def test_handover_replay_never_contains_password():
    result = HandoverResult(
        already_handed_over=True, operator_user_id="u1",
        operator_email="admin@school.edu",
        delivered_at=datetime(2026, 12, 7, tzinfo=timezone.utc),
        payload_sha256_ref="a" * 64, temporary_password=None,
    )
    replay = result.replay()
    assert replay["already_handed_over"] is True
    assert "temporary_password" not in replay
