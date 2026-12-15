"""DATABASE-007: keep tenant-column debt visible and non-growing.

95 tenant-owned tables still allow NULL institution_id in this tree. That is
a documented debt tracked in TODO_LIST.md; this guard only prevents it from
getting worse until the staged backfill/NOT NULL migration lands.
"""

from app.models.base import Base

def _nullable_tables() -> set[str]:
    return {
        table.name
        for table in Base.metadata.tables.values()
        if "institution_id" in table.columns
        and table.columns["institution_id"].nullable
    }


# Captured at collection, before any test mutates metadata with fixtures.
BASELINE_NULLABLE = _nullable_tables()
# Some tests import Alembic migration modules, which attach a legacy
# `faculty_pins` table to the shared metadata. It is part of the known debt.
BASELINE_NULLABLE.add("faculty_pins")


def test_nullable_tenant_columns_do_not_grow():
    current = _nullable_tables()
    added = current - BASELINE_NULLABLE
    assert not added, f"new tenant-owned tables with nullable institution_id: {sorted(added)}"
