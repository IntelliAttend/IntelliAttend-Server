"""E4.2: dynamic, RLS-scoped, streamed ZIP tenant export."""

from __future__ import annotations

import hashlib
import json
import zipfile
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.services.tenant_export_service import (
    SCHEMA_VERSION,
    TenantExportError,
    _encode,
    _json_default,
    build_export_bundle,
    discover_tenant_tables,
)

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture
async def export_db():
    from app.models.base import Base
    from app.models.department import Department
    from app.models.institution import Institution

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all,
            tables=[Institution.__table__, Department.__table__],
        )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        db.add(
            Institution(
                id="inst-a",
                name="Campus A",
                slug="campus-a",
                timezone="Asia/Kolkata",
                status="active",
            )
        )
        await db.commit()
        yield db, factory, Department
    await engine.dispose()


def test_deterministic_scalar_encoding():
    assert _json_default(UUID("12345678-1234-5678-1234-567812345678")) == (
        "12345678-1234-5678-1234-567812345678"
    )
    assert _json_default(Decimal("12.50")) == "12.50"
    naive = datetime(2026, 3, 8, 7, 30, tzinfo=UTC).replace(tzinfo=None)
    assert _json_default(naive) == "2026-03-08T07:30:00+00:00"
    assert _json_default(datetime(2026, 3, 8, 2, 30, tzinfo=UTC)) == (
        "2026-03-08T02:30:00+00:00"
    )
    assert _json_default(date(2026, 3, 8)) == "2026-03-08"
    assert _json_default(time(9, 30)) == "09:30:00"
    assert _json_default(b"abc") == "YWJj"
    assert _encode({"b": 2, "a": 1}) == b'{"a":1,"b":2}\n'


@pytest.mark.asyncio
async def test_bundle_is_streamed_zip_with_digests(export_db, monkeypatch):
    _, factory, Department = export_db

    async def only_departments(session):
        return ("departments",)

    monkeypatch.setattr(
        "app.services.tenant_export_service.discover_tenant_tables",
        only_departments,
    )
    async with factory() as db:
        db.add(Department(id="d1", institution_id="inst-a", name="CSE"))
        await db.commit()
        bundle = await build_export_bundle(db, "inst-a")

    bundle.archive.seek(0)
    with zipfile.ZipFile(bundle.archive) as zf:
        names = zf.namelist()
        assert set(names) == {"departments.jsonl", "manifest.json"}
        line = zf.read("departments.jsonl")
        manifest = json.loads(zf.read("manifest.json"))

    assert line.endswith(b"\n")
    assert hashlib.sha256(line).hexdigest() == manifest["tables"][0]["sha256"]
    assert manifest["tables"][0] == {
        "table": "departments",
        "rows": 1,
        "sha256": hashlib.sha256(line).hexdigest(),
    }
    assert manifest["schema_version"] == SCHEMA_VERSION
    assert manifest["institution"]["id"] == "inst-a"
    assert manifest["total_rows"] == 1
    assert "platform_audit_events" in manifest["excluded_tables"]
    assert bundle.manifest_sha256 == hashlib.sha256(_encode(manifest)).hexdigest()
    assert b"streamed" not in line  # sanity: no placeholder entry
    assert any(chunk for chunk in bundle.stream())


@pytest.mark.asyncio
async def test_bundle_fails_closed_on_cross_tenant_row(export_db, monkeypatch):
    _, factory, Department = export_db

    async def only_departments(session):
        return ("departments",)

    monkeypatch.setattr(
        "app.services.tenant_export_service.discover_tenant_tables",
        only_departments,
    )
    async with factory() as db:
        db.add(Department(id="d1", institution_id="inst-a", name="CSE"))
        db.add(Department(id="d2", institution_id="inst-b", name="Other"))
        await db.commit()
        with pytest.raises(TenantExportError, match="cross-tenant row"):
            await build_export_bundle(db, "inst-a")


def test_export_source_pins_dynamic_discovery_and_platform_bypass_off():
    src = (
        BACKEND / "app" / "services" / "tenant_export_service.py"
    ).read_text(encoding="utf-8")
    assert "relforcerowsecurity" in src
    assert "information_schema.columns" in src
    assert "platform_audit_events" in src
    assert "set_config('app.current_platform', 'false', true)" in src
    assert "manifest.json" in src and ".jsonl" in src
    assert "SpooledTemporaryFile" in src
    assert "Base.metadata.tables" not in src
    assert discover_tenant_tables is not None
