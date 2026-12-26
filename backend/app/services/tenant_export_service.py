"""Dynamic, RLS-enforced tenant export.

There is deliberately **no table allowlist** here. The authoritative set of
tenant-owned tables is discovered from ``pg_class`` using the same query the
schema-classification architecture test uses: a table is tenant-owned when it
has an ``institution_id`` column AND is protected by FORCE ROW LEVEL SECURITY.
Future tables are included automatically. ``platform_audit_events`` is the one
explicit exclusion — it is the platform's internal ledger, not tenant data.

Every read runs inside a tenant-scoped RLS session with ``app.current_platform``
explicitly set to ``'false'``, so a platform flag inherited from a pooled
connection cannot turn the export into a cross-tenant dump.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import tempfile
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timezone
from decimal import Decimal
from enum import Enum
from typing import Any, BinaryIO, Iterator
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "1"
EXCLUDED_TABLES = frozenset({"platform_audit_events"})
CHUNK_BYTES = 64 * 1024

TENANT_TABLE_SQL = text(
    """
    select c.relname as name
    from pg_class c join pg_namespace n on n.oid = c.relnamespace
    where n.nspname = 'public' and c.relkind in ('r', 'p')
      and c.relname <> 'alembic_version'
      and c.relrowsecurity and c.relforcerowsecurity
      and exists (
        select 1 from information_schema.columns x
        where x.table_schema = 'public' and x.table_name = c.relname
          and x.column_name = 'institution_id'
      )
    order by c.relname
    """
)


class TenantExportError(RuntimeError):
    """The export could not be produced safely; fail closed."""


@dataclass(frozen=True)
class TenantExportBundle:
    institution_id: str
    manifest: dict[str, Any]
    manifest_sha256: str
    archive: BinaryIO

    def stream(self) -> Iterator[bytes]:
        self.archive.seek(0)
        while chunk := self.archive.read(CHUNK_BYTES):
            yield chunk
        self.archive.close()


def _json_default(value: Any) -> Any:
    """Lossless, deterministic encodings for database scalar types."""
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat()
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return base64.b64encode(bytes(value)).decode("ascii")
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, set):
        return sorted(str(item) for item in value)
    raise TypeError(f"unsupported export value: {type(value).__name__}")


def _encode(row: dict[str, Any]) -> bytes:
    return (
        json.dumps(
            row,
            default=_json_default,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        + "\n"
    ).encode("utf-8")


async def discover_tenant_tables(session: AsyncSession) -> tuple[str, ...]:
    """FORCE-RLS tenant tables from the catalog, excluding platform audit."""
    rows = (await session.execute(TENANT_TABLE_SQL)).all()
    names = tuple(
        str(row[0]) for row in rows if str(row[0]) not in EXCLUDED_TABLES
    )
    if not names:
        raise TenantExportError("no FORCE-RLS tenant tables discovered")
    return names


async def _disable_platform_bypass(session: AsyncSession) -> None:
    """Turn off the platform RLS bypass for this read transaction.

    The tenant variable itself is written only by the single authorized hook
    in ``app/core/tenant_session.py``. The caller must open this session
    inside ``tenant_scope(...)`` so ``after_begin`` sets it before any row is
    read. Here we only clear the platform flag, which a pooled connection
    could otherwise still carry.
    """
    if getattr(session.get_bind().dialect, "name", "") != "postgresql":
        # SQLite test schemas have no session variables and no RLS.
        return
    # set_config(..., true) is transaction-scoped; SET LOCAL cannot bind a
    # parameter and would abort the transaction (see core/tenant_session.py).
    await session.execute(text("SELECT set_config('app.current_platform', 'false', true)"))


async def build_export_bundle(
    session: AsyncSession, institution_id: str
) -> TenantExportBundle:
    """Stream every tenant-owned row into a ZIP in memory-bounded storage.

    Must be called inside ``tenant_scope(institution_id, ...)`` and while the
    platform identity is still available for the matching audit write. The
    ZIP is written to a spooled file, so a large campus does not consume RAM.
    """
    import zipfile

    from app.services.tenant_lifecycle_service import TenantNotFoundError

    inst = (
        await session.execute(
            text("select id, name, slug, timezone from institutions where id = :id"),
            {"id": institution_id},
        )
    ).first()
    if inst is None:
        raise TenantNotFoundError(f"Institution {institution_id!r} not found")

    await _disable_platform_bypass(session)
    tables = await discover_tenant_tables(session)

    archive = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")
    try:
        table_stats: list[dict[str, Any]] = []
        total_rows = 0
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for table in tables:
                digest = hashlib.sha256()
                rows = 0
                leak: object | None = None
                # Identifier comes only from the catalog query, never input.
                quoted = '"' + table.replace('"', '""') + '"'
                # ZIP entry is written incrementally: no per-table list in RAM.
                with zf.open(f"{table}.jsonl", "w", force_zip64=True) as entry:
                    result = await session.stream(text(f"select * from {quoted}"))
                    async for row in result:
                        mapping = dict(row._mapping)
                        tenant = mapping.get("institution_id")
                        if str(tenant) != institution_id:
                            leak = tenant
                            break
                        line = _encode(mapping)
                        entry.write(line)
                        digest.update(line)
                        rows += 1
                if leak is not None:
                    raise TenantExportError(
                        f"cross-tenant row in {table}: {leak!r}"
                    )
                table_stats.append(
                    {"table": table, "rows": rows, "sha256": digest.hexdigest()}
                )
                total_rows += rows

            manifest: dict[str, Any] = {
                "schema_version": SCHEMA_VERSION,
                "institution": {
                    "id": str(inst[0]),
                    "name": str(inst[1]),
                    "slug": str(inst[2]),
                    "timezone": str(inst[3]),
                },
                "generated_at": datetime.now(UTC).isoformat(),
                "excluded_tables": sorted(EXCLUDED_TABLES),
                "tables": table_stats,
                "total_rows": total_rows,
            }
            manifest_bytes = _encode(manifest)
            zf.writestr("manifest.json", manifest_bytes)

        manifest_digest = hashlib.sha256(manifest_bytes).hexdigest()
        return TenantExportBundle(
            institution_id=institution_id,
            manifest=manifest,
            manifest_sha256=manifest_digest,
            archive=archive,
        )
    except Exception:
        archive.close()
        raise


__all__ = [
    "SCHEMA_VERSION",
    "TenantExportBundle",
    "TenantExportError",
    "build_export_bundle",
    "discover_tenant_tables",
]
