"""Tests for the staging deploy env renderer."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[3] / "scripts" / "staging_render_env.py"
)
spec = importlib.util.spec_from_file_location("render_staging_env", SCRIPT)
render = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(render)

R2 = {
    "STAGING_R2_ACCOUNT_ID": "acct-123",
    "STAGING_R2_ACCESS_KEY_ID": "access-key",
    "STAGING_R2_SECRET_ACCESS_KEY": "secret-key",
    "STAGING_R2_BUCKET_NAME": "intelliattend-staging-assets",
}


def _original_env() -> str:
    return "\n".join(
        [
            "ENVIRONMENT=staging",
            "JWT_SECRET=keep-me",
            "STORAGE_ADAPTER=local",
            "STORAGE_LOCAL_PATH=/tmp/intelliattend-artifacts",
            "R2_ACCOUNT_ID=old-account",
            "R2_BUCKET_NAME=intelliattend-assets",
            'CORS_ORIGINS=["http://localhost:5173"]',
            "PUBLIC_APP_URL=http://localhost:5173",
            "DATABASE_URL=postgresql+asyncpg://u:p@db:5432/staging",
        ]
    )


def _env_map(output: str) -> dict[str, str]:
    return dict(
        line.split("=", 1) for line in output.splitlines() if "=" in line
    )


def test_render_injects_r2_and_removes_local_fallback():
    output = render.render_staging_env(_original_env(), R2)
    values = _env_map(output)

    assert values["STORAGE_ADAPTER"] == "r2"
    assert "STORAGE_LOCAL_PATH" not in values
    assert values["R2_ACCOUNT_ID"] == "acct-123"
    assert values["R2_ACCESS_KEY_ID"] == "access-key"
    assert values["R2_SECRET_ACCESS_KEY"] == "secret-key"
    assert values["R2_BUCKET_NAME"] == "intelliattend-staging-assets"
    assert values["PUBLIC_APP_URL"] == render.STAGING_ADMIN_ORIGIN
    assert values["JWT_SECRET"] == "keep-me"
    assert (
        values["DATABASE_URL"]
        == "postgresql+asyncpg://u:p@db:5432/staging"
    )

    origins = json.loads(values["CORS_ORIGINS"])
    assert origins == ["http://localhost:5173", render.STAGING_ADMIN_ORIGIN]
    assert "STORAGE_ADAPTER=local" not in output
    assert output.count("STORAGE_ADAPTER=") == 1
    assert output.count("R2_BUCKET_NAME=") == 1


def test_render_is_idempotent_and_does_not_duplicate_origin():
    once = render.render_staging_env(_original_env(), R2)
    twice = render.render_staging_env(once, R2)

    assert twice == once
    origins = json.loads(_env_map(once)["CORS_ORIGINS"])
    assert origins.count(render.STAGING_ADMIN_ORIGIN) == 1


@pytest.mark.parametrize("missing", render.R2_ENV_VARS)
def test_missing_r2_value_is_rejected_with_name(missing):
    broken = dict(R2)
    broken[missing] = "   "

    with pytest.raises(ValueError, match=missing):
        render.validate_staging_r2_env(broken)


@pytest.mark.parametrize(
    "bucket",
    ["intelliattend-assets", "intelliattend-production-assets", "other-bucket"],
)
def test_production_or_non_staging_bucket_is_rejected_for_staging(bucket):
    broken = dict(R2, STAGING_R2_BUCKET_NAME=bucket)

    with pytest.raises(ValueError, match="staging-only bucket"):
        render.validate_staging_r2_env(broken)


@pytest.mark.parametrize("bucket", ["", "Bad_Bucket", "-leading", "ab"])
def test_invalid_staging_bucket_is_rejected(bucket):
    broken = dict(R2, STAGING_R2_BUCKET_NAME=bucket)

    with pytest.raises(ValueError, match="STAGING_R2_BUCKET_NAME"):
        render.validate_staging_r2_env(broken)


def test_newlines_in_r2_values_are_rejected():
    broken = dict(R2, STAGING_R2_SECRET_ACCESS_KEY="secret\nINJECTED=1")

    with pytest.raises(ValueError, match="single-line"):
        render.validate_staging_r2_env(broken)


def test_cli_check_mode_validates_without_output(
    monkeypatch, capsys, tmp_path
):
    for name, value in R2.items():
        monkeypatch.setenv(name, value)

    assert render.main(["--check"]) == 0
    assert "configuration complete" in capsys.readouterr().out

    monkeypatch.delenv("STAGING_R2_SECRET_ACCESS_KEY")
    assert render.main(["--check"]) == 1
    assert "STAGING_R2_SECRET_ACCESS_KEY" in capsys.readouterr().err


def test_cli_renders_output_file(monkeypatch, tmp_path):
    for name, value in R2.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("ENV_FILE", _original_env())
    output = tmp_path / ".env.staging"

    assert render.main(["--output", str(output)]) == 0
    rendered = output.read_text(encoding="utf-8")
    assert "STORAGE_ADAPTER=r2" in rendered
    assert "STORAGE_ADAPTER=local" not in rendered
    assert "R2_BUCKET_NAME=intelliattend-staging-assets" in rendered


def test_staging_workflow_has_no_local_fallback_and_verifies_live_r2():
    workflow = (
        Path(__file__).resolve().parents[3]
        / ".github"
        / "workflows"
        / "deploy-staging.yml"
    ).read_text(encoding="utf-8")

    assert "scripts/staging_render_env.py --check" in workflow
    assert "scripts/staging_render_env.py --output" in workflow
    assert "verify_r2_storage.py --expect-environment staging" in workflow
    assert "STORAGE_ADAPTER=local" not in workflow
    assert "STORAGE_LOCAL_PATH" not in workflow
    assert "falls back to local object storage" not in workflow
