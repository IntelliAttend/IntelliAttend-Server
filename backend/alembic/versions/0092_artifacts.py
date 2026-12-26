"""Artifact ledger, usage counters and tenant RLS.

Revision ID: 0092_artifacts
Revises: 0091_authority_documents

The ledger is the security boundary for stored objects; the R2 key prefix is
only defence in depth. Both tables therefore carry institution_id and the
same tenant_isolation policy as 0066.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0092_artifacts"
down_revision: str | None = "0091_authority_documents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

USING = """
(current_setting('app.current_platform', true) = 'true'
 OR institution_id = current_setting('app.current_institution_id', true))
"""


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in sa.inspect(op.get_bind()).get_indexes(table)}


def _policy(table: str, action: str) -> None:
    op.execute(
        f"""
        DO $$ BEGIN
          IF NOT EXISTS (
            SELECT 1 FROM pg_policy
            WHERE polrelid = 'public.{table}'::regclass AND polname = 'tenant_isolation'
          ) THEN
            CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING ({USING});
          END IF;
        END $$;
        """
        if action == "create"
        else f"DROP POLICY IF EXISTS tenant_isolation ON public.{table}"
    )


def upgrade() -> None:
    tables = _tables()
    if "artifacts" not in tables:
        op.create_table(
            "artifacts",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("owner_id", sa.String(128), nullable=False),
            sa.Column("entity_type", sa.String(48), nullable=False),
            sa.Column("entity_id", sa.String(36), nullable=True),
            sa.Column("kind", sa.String(48), nullable=False),
            sa.Column("storage_path", sa.String(1024), nullable=False, unique=True),
            sa.Column("sha256", sa.String(64), nullable=False),
            sa.Column("mime", sa.String(128), nullable=False),
            sa.Column("size_bytes", sa.BigInteger(), nullable=False, default=0),
            sa.Column("security_status", sa.String(32), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, default=True),
            sa.Column("expires_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"]),
        )
    existing = _indexes("artifacts")
    for name, columns in (
        ("ix_artifacts_entity", ["institution_id", "entity_type", "entity_id"]),
        ("ix_artifacts_kind", ["institution_id", "kind"]),
        ("ix_artifacts_sha256", ["sha256"]),
    ):
        if name not in existing:
            op.create_index(name, "artifacts", columns)

    if "artifact_usage" not in tables:
        op.create_table(
            "artifact_usage",
            sa.Column("institution_id", sa.String(20), primary_key=True),
            sa.Column("user_id", sa.String(128), primary_key=True),
            sa.Column("kind", sa.String(48), primary_key=True),
            sa.Column("bytes", sa.BigInteger(), nullable=False, default=0),
            sa.Column("count", sa.Integer(), nullable=False, default=0),
            sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"]),
        )

    for table in ("artifacts", "artifact_usage"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE ONLY public.{table} FORCE ROW LEVEL SECURITY")
        _policy(table, "create")


def downgrade() -> None:
    for table in ("artifacts", "artifact_usage"):
        _policy(table, "drop")
    op.drop_table("artifact_usage")
    op.drop_table("artifacts")
