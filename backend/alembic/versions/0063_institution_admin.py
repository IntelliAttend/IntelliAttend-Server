"""Institution-level ID Card settings, workflow and RFID policy control

Revision ID: 0063_institution_admin
Revises: 0062_idcard_feature_qr_governance
Create Date: 2026-11-27

Stage 4. All new tables are tenant-scoped with institution_id and institution
RLS policies. Platform governance tables are untouched. Super Admin routes
never read these tenant records.
"""

import sqlalchemy as sa
from alembic import op

revision = "0063_institution_admin"
down_revision = "0062_idcard_feature_qr"
branch_labels = None
depends_on = None

TABLES = (
    "idcard_institution_settings",
    "idcard_workflow_configs",
    "idcard_rfid_settings",
    "idcard_institution_audit",
)

_POLICY = (
    "current_setting('app.current_user_role', true) = 'super_admin' "
    "OR institution_id = current_setting('app.current_institution_id', true)"
)


def _created() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"))


def _updated() -> sa.Column:
    return sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"))


def _institution_fk() -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE")


def upgrade() -> None:
    op.create_table(
        "idcard_institution_settings",
        sa.Column("institution_id", sa.String(20), primary_key=True),
        sa.Column("id_code_prefix", sa.String(6), nullable=False, server_default="IC"),
        sa.Column("enabled_audiences", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("qr_settings", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        _created(), _updated(), _institution_fk(),
    )
    op.create_table(
        "idcard_workflow_configs",
        sa.Column("institution_id", sa.String(20), primary_key=True),
        sa.Column("workflow", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column(
            "adopted_preset_id", sa.String(40),
            sa.ForeignKey("idcard_workflow_presets.id", ondelete="SET NULL"), nullable=True,
        ),
        _created(), _updated(), _institution_fk(),
    )
    op.create_table(
        "idcard_rfid_settings",
        sa.Column("institution_id", sa.String(20), primary_key=True),
        sa.Column("rfid_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("zone_settings", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        _created(), _updated(), _institution_fk(),
    )
    op.create_table(
        "idcard_institution_audit",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("actor_id", sa.String(128), nullable=False),
        sa.Column("actor_email", sa.String(255), nullable=True),
        sa.Column("action", sa.String(60), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        _created(), _institution_fk(),
    )
    for column in ("institution_id", "action", "created_at"):
        op.create_index(f"ix_idcard_institution_audit_{column}", "idcard_institution_audit", [column])

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table in TABLES:
            op.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
            op.execute(
                sa.text(
                    f"CREATE POLICY tenant_isolation ON {table} FOR ALL "
                    f"USING ({_POLICY}) WITH CHECK ({_POLICY})"
                )
            )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table in TABLES:
            op.execute(sa.text(f"DROP POLICY IF EXISTS tenant_isolation ON {table}"))
    op.drop_table("idcard_institution_audit")
    op.drop_table("idcard_rfid_settings")
    op.drop_table("idcard_workflow_configs")
    op.drop_table("idcard_institution_settings")
