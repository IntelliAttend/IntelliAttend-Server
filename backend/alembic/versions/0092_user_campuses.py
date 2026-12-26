"""Explicit user-to-campus assignments.

Revision ID: 0092_user_campuses
Revises: 0091_authority_documents

One row per (user, campus). Replaces the legacy `Campuses` CSV plus
`UserCampuses` list anti-pattern with a single typed fact. `is_default`
marks the campus selected on login. The table is tenant-scoped and carries
an RLS policy like every other tenant-owned table.

The table is NOT NULL on institution_id from day one (trust-gate rule).
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0092_user_campuses"
down_revision: str | None = "0091_authority_documents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


TABLE = "user_campuses"
POLICY = "tenant_isolation"
RUNTIME_ROLE = "intelliattend_app"


def _insp() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def _tables() -> set[str]:
    return set(_insp().get_table_names())


def _columns(table: str) -> set[str]:
    return {column["name"] for column in _insp().get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in _insp().get_indexes(table)}


def upgrade() -> None:
    if TABLE not in _tables():
        op.create_table(
            TABLE,
            sa.Column("id", sa.String(32), nullable=False),
            sa.Column("user_id", sa.String(128), nullable=False),
            sa.Column("campus_id", sa.String(50), nullable=False),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("created_by", sa.String(128), nullable=True),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("user_id", "campus_id", name="uq_user_campuses_user_campus"),
        )

    existing = _columns(TABLE)
    indexes = _indexes(TABLE)

    if "ix_user_campuses_user_id" not in indexes:
        op.create_index("ix_user_campuses_user_id", TABLE, ["user_id"])
    if "ix_user_campuses_campus_id" not in indexes:
        op.create_index("ix_user_campuses_campus_id", TABLE, ["campus_id"])
    if "ix_user_campuses_institution_id" not in indexes:
        op.create_index("ix_user_campuses_institution_id", TABLE, ["institution_id"])

    bind = op.get_bind()
    # RLS backstop: the same policy shape as migration 0066. Fail-closed.
    bind.execute(sa.text(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY"))
    bind.execute(sa.text(f"ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY"))
    bind.execute(sa.text(f"DROP POLICY IF EXISTS {POLICY} ON {TABLE}"))
    bind.execute(
        sa.text(
            f"CREATE POLICY {POLICY} ON {TABLE} FOR ALL "
            "USING ("
            "current_setting('app.current_platform', true) = 'true' "
            "OR institution_id = current_setting('app.current_institution_id', true)"
            ")"
        )
    )

    # Grant the same privileges the runtime role has on every other tenant table.
    bind.execute(
        sa.text(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON {TABLE} TO {RUNTIME_ROLE}"
        )
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text(f"DROP POLICY IF EXISTS {POLICY} ON {TABLE}"))
    op.drop_table(TABLE)
