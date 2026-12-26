"""Stage 5 — explicit ID Card Institution Admin access and per-user capabilities.

Revision ID: 0067_idcard_user_access
Revises: 0066_api_client_credentials
Create Date: 2026-11-28

Designation is stored as descriptive metadata only; it never grants access.
HOD/Dean without a department_id is institution-scoped by design.
All rows are tenant-scoped and audited; no existing data is modified.
"""

import sqlalchemy as sa
from alembic import op

revision = "0067_idcard_user_access"
down_revision = "0066_api_client_credentials"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "idcard_institution_admins",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "institution_id", sa.String(20),
            sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True,
        ),
        sa.Column(
            "user_id", sa.String(128),
            sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True,
        ),
        sa.Column("scope", sa.String(20), nullable=False, server_default="INSTITUTION"),
        sa.Column("department_id", sa.String(20), nullable=True),
        sa.Column("designation", sa.String(120), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="ACTIVE"),
        sa.Column("granted_by", sa.String(128), nullable=False),
        sa.Column("reason", sa.String(200), nullable=False),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "uq_idcard_admin_active_user", "idcard_institution_admins",
        ["institution_id", "user_id"], unique=True,
    )

    op.create_table(
        "idcard_user_capabilities",
        sa.Column(
            "institution_id", sa.String(20),
            sa.ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True,
        ),
        sa.Column(
            "user_id", sa.String(128),
            sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True,
        ),
        sa.Column("capability", sa.String(60), primary_key=True),
        sa.Column("effect", sa.String(10), nullable=False),
        sa.Column("granted_by", sa.String(128), nullable=False),
        sa.Column("reason", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("idcard_user_capabilities")
    op.drop_table("idcard_institution_admins")
