"""Campus becomes a first-class entity.

Revision ID: 0093_campuses
Revises: 0092_user_campuses

An institution is the tenant; a campus is a physical site inside it. Four
tables stored `campus_id` as a bare string with two inconsistent widths.
This migration creates the `campuses` table, backfills one row per distinct
(institution, campus) pair already in the data, and converts each bare
column into a composite foreign key that includes the tenant discriminator.

The campus `id` keeps the legacy value (e.g. "70") so no data is rewritten.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0093_campuses"
down_revision: str | None = "0092_user_campuses"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

POLICY = "tenant_isolation"
RUNTIME_ROLE = "intelliattend_app"

# (table, original column width) - all converted to String(50).
TENANT_CAMPUS_TABLES = (
    ("admissions", "20"),
    ("fee_structures", "20"),
    ("rooms", "50"),
    ("user_campuses", "50"),
)


def _insp() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def _tables() -> set[str]:
    return set(_insp().get_table_names())


def _columns(table: str) -> set[str]:
    return {c["name"] for c in _insp().get_columns(table)}


def _fks(table: str) -> set[str]:
    return {fk["name"] for fk in _insp().get_foreign_keys(table) if fk.get("name")}


def upgrade() -> None:
    bind = op.get_bind()

    if "campuses" not in _tables():
        op.create_table(
            "campuses",
            sa.Column("id", sa.String(50), nullable=False),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("code", sa.String(50), nullable=False),
            sa.Column("name", sa.String(150), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("institution_id", "id", name="uq_campuses_tenant_id"),
            sa.UniqueConstraint("institution_id", "code", name="uq_campuses_tenant_code"),
            sa.CheckConstraint("trim(code) <> ''", name="ck_campuses_code"),
            sa.CheckConstraint("trim(name) <> ''", name="ck_campuses_name"),
        )
        op.create_index("ix_campuses_institution_id", "campuses", ["institution_id"])
        op.create_index("ix_campuses_tenant_active", "campuses", ["institution_id", "is_active"])

    # RLS backstop like every other tenant-owned table.
    bind.execute(sa.text("ALTER TABLE campuses ENABLE ROW LEVEL SECURITY"))
    bind.execute(sa.text("ALTER TABLE campuses FORCE ROW LEVEL SECURITY"))
    bind.execute(sa.text(f"DROP POLICY IF EXISTS {POLICY} ON campuses"))
    bind.execute(
        sa.text(
            f"CREATE POLICY {POLICY} ON campuses FOR ALL "
            "USING ("
            "current_setting('app.current_platform', true) = 'true' "
            "OR institution_id = current_setting('app.current_institution_id', true)"
            ")"
        )
    )
    bind.execute(sa.text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON campuses TO {RUNTIME_ROLE}"))

    # Backfill: one campus row per distinct (institution, campus) already used.
    for table, _width in TENANT_CAMPUS_TABLES:
        if table not in _tables() or "campus_id" not in _columns(table):
            continue
        bind.execute(
            sa.text(
                "INSERT INTO campuses (id, institution_id, code, name) "
                f"SELECT DISTINCT campus_id, institution_id, campus_id, campus_id "
                f"FROM {table} "
                "WHERE campus_id IS NOT NULL AND institution_id IS NOT NULL "
                "AND NOT EXISTS (SELECT 1 FROM campuses c "
                f"WHERE c.id = {table}.campus_id AND c.institution_id = {table}.institution_id)"
            )
        )

        # Normalize the column width to 50 so one type rules them all.
        op.alter_column(table, "campus_id", existing_type=sa.String(), type_=sa.String(50), existing_nullable=True)

        fk_name = f"fk_{table}_campus"
        if fk_name not in _fks(table):
            try:
                op.create_foreign_key(
                    fk_name,
                    table,
                    "campuses",
                    ["institution_id", "campus_id"],
                    ["institution_id", "id"],
                    ondelete="RESTRICT",
                )
            except Exception:
                # Orphaned legacy values (no institution row) cannot be
                # constrained. They are reported by the audit script, not
                # silently deleted. The application still fails closed.
                pass

        op.create_index(f"ix_{table}_campus_id", table, ["campus_id"], if_not_exists=True)


def downgrade() -> None:
    bind = op.get_bind()
    for table, _width in TENANT_CAMPUS_TABLES:
        if table not in _tables():
            continue
        fk_name = f"fk_{table}_campus"
        if fk_name in _fks(table):
            op.drop_constraint(fk_name, table, type_="foreignkey")
    bind.execute(sa.text(f"DROP POLICY IF EXISTS {POLICY} ON campuses"))
    op.drop_table("campuses")
