"""Firmware staged rollout: stage -> activate -> ramp -> rollback."""

from __future__ import annotations

import json

import pytest

from app.modules.platform import service
from app.services.board import board_update_service as updates


@pytest.fixture
def _update_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(updates, "UPDATE_DIR", tmp_path / "updates")
    monkeypatch.setattr(updates, "STATIC_SMARTBOARD_DIR", tmp_path / "static")
    monkeypatch.setattr(updates, "LATEST_JSON", tmp_path / "updates" / "latest.json")
    (tmp_path / "updates").mkdir(parents=True, exist_ok=True)

    # apply_manifest writes through its own session factory; in tests we
    # capture the manifest it would apply instead of touching a real DB.
    from app.services.board.board_config_service import BoardConfigService

    applied: list[dict] = []

    async def _fake_set_force_update(**kwargs):
        applied.append(kwargs.get("update"))

    monkeypatch.setattr(BoardConfigService, "set_force_update", _fake_set_force_update)
    return tmp_path


def _manifest(tmp_path):
    path = tmp_path / "updates" / "latest.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


async def _stage(session, version: str, pct: int):
    return await service.create_firmware_release(
        session, version=version, release_notes=f"notes {version}",
        force=True, rollout_percentage=pct, content=b"fake-installer-" + version.encode(),
        actor_id="op-1", actor_email="op@x.edu",
    )


@pytest.mark.asyncio
async def test_staged_rollout_lifecycle(db_session, _update_dirs):
    tmp = _update_dirs

    # Stage v1: stored, but the live manifest is untouched.
    v1 = await _stage(db_session, "1.0.0.1", 10)
    assert v1["status"] == "staged" and v1["rollout_percentage"] == 10
    assert _manifest(tmp) is None
    assert (tmp / "updates" / v1["filename"]).exists()

    # Duplicate version is rejected.
    with pytest.raises(Exception) as exc:
        await _stage(db_session, "1.0.0.1", 10)
    assert getattr(exc.value, "status_code", None) == 409

    # Activate at 10%: manifest goes live at 10%.
    active = await service.activate_firmware_release(
        db_session, release_id=v1["id"], rollout_percentage=10,
        actor_id="op-1", actor_email=None,
    )
    assert active["status"] == "active"
    manifest = _manifest(tmp)
    assert manifest["rollout_percentage"] == 10
    assert manifest["minimum_version"] == "1.0.0+1"

    # Stage + activate v2 at 100%: v1 superseded.
    v2 = await _stage(db_session, "1.0.0.2", 100)
    await service.activate_firmware_release(
        db_session, release_id=v2["id"], rollout_percentage=100,
        actor_id="op-1", actor_email=None,
    )
    releases = {r["version"]: r for r in await service.list_firmware_releases(db_session)}
    assert releases["1.0.0.1"]["status"] == "superseded"
    assert releases["1.0.0.2"]["status"] == "active"
    assert _manifest(tmp)["rollout_percentage"] == 100

    # Ramp back down.
    await service.set_firmware_rollout(
        db_session, release_id=v2["id"], rollout_percentage=25,
        actor_id="op-1", actor_email=None,
    )
    assert _manifest(tmp)["rollout_percentage"] == 25

    # Rollback restores v1 as active at its stored percentage.
    out = await service.rollback_firmware(
        db_session, release_id=v2["id"], actor_id="op-1", actor_email=None,
    )
    assert out["status"] == "rolled_back"
    assert out["restored_version"] == "1.0.0.1"
    manifest = _manifest(tmp)
    assert manifest["minimum_version"] == "1.0.0+1"
    assert manifest["rollout_percentage"] == 10

    releases = {r["version"]: r for r in await service.list_firmware_releases(db_session)}
    assert releases["1.0.0.1"]["status"] == "active"
    assert releases["1.0.0.2"]["status"] == "rolled_back"
