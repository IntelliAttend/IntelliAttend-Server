"""One-time tenant-scoped capture codes for artifact-to-voucher pairing."""
import sqlalchemy as sa

from alembic import op

revision = "qa0116_voucher_capture_codes"
down_revision = "qa0115_unified_admission_commit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "artifact_capture_codes",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("institution_id", sa.String(64), nullable=False),
        sa.Column("artifact_id", sa.String(64), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=False),
        sa.Column("owner_id", sa.String(128), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("redeemed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("redeemed_by", sa.String(128), nullable=True),
        sa.Column("entity_type", sa.String(40), nullable=True),
        sa.Column("entity_id", sa.String(64), nullable=True),
        sa.ForeignKeyConstraint(["artifact_id"], ["artifacts.id"]),
    )
    op.create_index("uq_artifact_capture_inst_code", "artifact_capture_codes", ["institution_id", "code_hash"], unique=True)
    op.create_index("ix_artifact_capture_inst_expiry", "artifact_capture_codes", ["institution_id", "expires_at"])
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text(
            "CREATE POLICY tenant_isolation ON artifact_capture_codes FOR ALL USING ("
            "current_setting('app.current_platform', true) = 'true' "
            "OR institution_id = current_setting('app.current_institution_id', true))"
        ))
        bind.execute(sa.text("ALTER TABLE artifact_capture_codes ENABLE ROW LEVEL SECURITY"))
        bind.execute(sa.text("ALTER TABLE artifact_capture_codes FORCE ROW LEVEL SECURITY"))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text("ALTER TABLE artifact_capture_codes NO FORCE ROW LEVEL SECURITY"))
        bind.execute(sa.text("ALTER TABLE artifact_capture_codes DISABLE ROW LEVEL SECURITY"))
    op.drop_index("ix_artifact_capture_inst_expiry", table_name="artifact_capture_codes")
    op.drop_index("uq_artifact_capture_inst_code", table_name="artifact_capture_codes")
    op.drop_table("artifact_capture_codes")
