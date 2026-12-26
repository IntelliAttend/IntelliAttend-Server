"""ID Card platform super-admin foundation

Revision ID: 0060_idcard_platform_foundation
Revises: 0059_rotate_demo_readers
Create Date: 2026-11-27

Stage 1 of the two-tier administration architecture. Adds platform-level
governance tables only. Neither table has institution_id; tenant card/RFID
records are untouched and are never referenced by these tables.
"""

import sqlalchemy as sa
from alembic import op

revision = "0060_idcard_platform_foundation"
down_revision = "0059_rotate_demo_readers"
branch_labels = None
depends_on = None


def _created() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"))


def upgrade() -> None:
    op.create_table(
        "idcard_platform_admin_roles",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "platform_admin_id",
            sa.String(40),
            sa.ForeignKey("platform_admins.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("scope", sa.String(40), nullable=False, server_default="idcard"),
        sa.Column("status", sa.String(20), nullable=False, server_default="ACTIVE"),
        sa.Column("granted_by", sa.String(40), nullable=True),
        _created(),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "platform_admin_id", "scope", name="uq_idcard_platform_admin_role_admin_scope"
        ),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'REVOKED')", name="ck_idcard_platform_admin_role_status"
        ),
    )
    op.create_index("ix_idcard_platform_admin_roles_platform_admin_id", "idcard_platform_admin_roles", ["platform_admin_id"])

    op.create_table(
        "idcard_configuration_audit",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("actor_id", sa.String(128), nullable=False),
        sa.Column("actor_email", sa.String(255), nullable=True),
        sa.Column("action", sa.String(60), nullable=False),
        sa.Column("target_type", sa.String(40), nullable=False),
        sa.Column("target_id", sa.String(60), nullable=True),
        sa.Column("detail", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        _created(),
    )
    for column in ("actor_id", "action", "created_at"):
        op.create_index(f"ix_idcard_configuration_audit_{column}", "idcard_configuration_audit", [column])

    # Decision 2: existing platform Super Admins automatically receive the
    # dedicated ID Card platform authority. Audited, idempotent, no tenant data.
    op.execute(
        sa.text(
            """
            INSERT INTO idcard_platform_admin_roles
                (id, platform_admin_id, scope, status, granted_by, created_at, updated_at)
            SELECT 'ipar_' || md5(id), id, 'idcard', 'ACTIVE', 'migration:0060', now(), now()
            FROM platform_admins
            WHERE status = 'active'
            ON CONFLICT (platform_admin_id, scope) DO NOTHING
            """
        )
    )
    op.execute(
        sa.text(
            """
            INSERT INTO idcard_configuration_audit
                (id, actor_id, actor_email, action, target_type, target_id, detail, created_at)
            SELECT 'ica_' || md5(id), 'migration:0060', email,
                   'ID_CARD_PLATFORM_ADMIN_GRANTED', 'platform_admin', id,
                   '{"scope": "idcard", "bootstrap": true}', now()
            FROM platform_admins
            WHERE status = 'active'
            ON CONFLICT (id) DO NOTHING
            """
        )
    )


def downgrade() -> None:
    op.drop_table("idcard_configuration_audit")
    op.drop_table("idcard_platform_admin_roles")
