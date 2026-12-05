"""Normalize academic_year and drop the dead is_current flag.

Revision ID: 0095_academic_year_normalization
Revises: 0094_scope_nodes

A3: academic_terms.is_current was set once by 0048 and never refreshed; the
time kernel deliberately ignores it. A stale flag that nothing reads is a
trap, so it is removed. The current term comes from starts_on/ends_on.

A4: academic_year columns were String(9) while every real value is 7 chars
("2026-27"). Normalize them all to String(7) so the model, the migration and
the validator agree on one shape.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0095_academic_year_normalization"
down_revision: str | None = "0094_scope_nodes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

YEAR_COLUMNS = (
    "academic_year",
    "from_academic_year",
    "to_academic_year",
)


def _insp() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(_insp().get_table_names())

    # A3 - remove the dead partial-unique flag.
    if "academic_terms" in tables:
        cols = {c["name"] for c in _insp().get_columns("academic_terms")}
        if "uq_academic_terms_current" in {i["name"] for i in _insp().get_indexes("academic_terms")}:
            op.drop_index("uq_academic_terms_current", table_name="academic_terms")
        if "is_current" in cols:
            op.drop_column("academic_terms", "is_current")

    # A4 - one declared width for every academic-year column.
    # Staging/import queues hold untrusted raw values and are not canonical
    # entities; they keep their original width.
    skip_tables = {"enrollment_import_queue"}
    for table in sorted(tables - skip_tables):
        cols = {c["name"]: c for c in _insp().get_columns(table)}
        for name in YEAR_COLUMNS:
            if name not in cols:
                continue
            col = cols[name]
            if isinstance(col.get("type"), sa.String) and col["type"].length != 7:
                # Guard: never shrink a column containing longer values.
                too_long = bind.execute(
                    sa.text(f"SELECT count(*) FROM {table} WHERE length({name}) > 7")
                ).scalar_one()
                if too_long:
                    raise RuntimeError(
                        f"{table}.{name} has {too_long} values longer than 7 chars; "
                        "manual review required before normalization"
                    )
                op.alter_column(table, name, existing_type=sa.String(), type_=sa.String(7))


def downgrade() -> None:
    raise RuntimeError("0095 downgrade requires restoring is_current semantics; restore from backup")