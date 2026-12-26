"""ID Card platform feature catalog, QR standard and workflow presets

Revision ID: 0062_idcard_feature_qr
Revises: 0061_idcard_template_governance
Create Date: 2026-11-27

Stage 3. Platform owns feature availability, QR standards and optional workflow
presets. RFID and QR are independent features. Institution operational tables
are untouched; only institution feature availability is added (tenant-scoped).
Published QR configurations and workflow presets are immutable starting points.
"""

import sqlalchemy as sa
from alembic import op

revision = "0062_idcard_feature_qr"
down_revision = "0061_idcard_template_governance"
branch_labels = None
depends_on = None

FEATURES = (
    ("booking", "Card booking", "Workflow"),
    ("approval", "Approval workflow", "Workflow"),
    ("auto_generation", "Card generation and issue", "Workflow"),
    ("qr", "Signed QR codes", "Security"),
    ("rfid", "RFID credentials", "RFID"),
    ("block_suspend", "Block, suspend and revoke", "Workflow"),
    ("replacement", "Card replacement", "Workflow"),
    ("bulk_issue", "Bulk issuing", "Operations"),
    ("print_download", "Printing and download", "Operations"),
)

_POLICY = (
    "current_setting('app.current_user_role', true) = 'super_admin' "
    "OR institution_id = current_setting('app.current_institution_id', true)"
)


def _created() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"))


def _updated() -> sa.Column:
    return sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"))


def upgrade() -> None:
    op.create_table(
        "idcard_feature_catalog",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("feature_code", sa.String(50), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("category", sa.String(40), nullable=False, server_default="Workflow"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("configurable", sa.Boolean(), nullable=False, server_default=sa.true()),
        _created(),
        _updated(),
        sa.UniqueConstraint("feature_code", name="uq_idcard_feature_catalog_code"),
    )
    for col in ("feature_code", "enabled"):
        op.create_index(f"ix_idcard_feature_catalog_{col}", "idcard_feature_catalog", [col])

    op.create_table(
        "idcard_institution_features",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "institution_id",
            sa.String(20),
            sa.ForeignKey("institutions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("feature_code", sa.String(50), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("configured_by", sa.String(128), nullable=True),
        _created(),
        _updated(),
        sa.UniqueConstraint("institution_id", "feature_code", name="uq_idcard_institution_feature"),
    )
    op.create_index("ix_idcard_institution_features_institution_id", "idcard_institution_features", ["institution_id"])

    op.create_table(
        "idcard_qr_configurations",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("config_key", sa.String(50), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("status", sa.String(20), nullable=False, server_default="DRAFT"),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_by", sa.String(40), nullable=True),
        _created(),
        _updated(),
        sa.UniqueConstraint("config_key", "version", name="uq_idcard_qr_configuration_version"),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'PUBLISHED', 'ARCHIVED')",
            name="ck_idcard_qr_configuration_status",
        ),
    )
    op.create_index("ix_idcard_qr_configurations_status", "idcard_qr_configurations", ["status"])

    op.create_table(
        "idcard_workflow_presets",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("code", sa.String(50), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("status", sa.String(20), nullable=False, server_default="DRAFT"),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_by", sa.String(40), nullable=True),
        _created(),
        _updated(),
        sa.UniqueConstraint("code", "version", name="uq_idcard_workflow_preset_version"),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'PUBLISHED', 'ARCHIVED')",
            name="ck_idcard_workflow_preset_status",
        ),
    )
    op.create_index("ix_idcard_workflow_presets_status", "idcard_workflow_presets", ["status"])

    # All features start available so existing institutions keep working.
    for code, name, category in FEATURES:
        # Literal values keep offline --sql generation correct (no bind params).
        op.execute(
            sa.text(
                "INSERT INTO idcard_feature_catalog "
                "(id, feature_code, name, category, enabled, configurable, created_at, updated_at) "
                f"VALUES ('feat_{code}', '{code}', '{name}', '{category}', true, true, now(), now())"
            )
        )

    # Signed QR standard: 5-minute tokens, institution name + status only.
    op.execute(
        sa.text(
            """
            INSERT INTO idcard_qr_configurations
                (id, config_key, version, config, status, published_at, published_by, created_at, updated_at)
            VALUES ('qr_default_v1', 'DEFAULT', 1,
                '{"expiry_seconds": 300, "payload_type": "SIGNED_TOKEN", "exposed_fields": ["institution_name", "status"], "verification_url": null}',
                'PUBLISHED', now(), 'migration:0062', now(), now())
            """
        )
    )

    # Optional starting preset; no approval actors or local policy are dictated.
    op.execute(
        sa.text(
            """
            INSERT INTO idcard_workflow_presets
                (id, code, name, description, version, config, status, published_at, published_by, created_at, updated_at)
            VALUES ('wf_basic_issue_v1', 'BASIC_ISSUE', 'Basic issue workflow',
                'Optional starting configuration; institutions may adapt it locally.',
                1,
                '{"approval_required": true, "generate_before_issue": true, "allowed_transitions": ["PENDING->APPROVED", "APPROVED->GENERATED", "GENERATED->ISSUED"]}',
                'PUBLISHED', now(), 'migration:0062', now(), now())
            """
        )
    )

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text("ALTER TABLE idcard_institution_features ENABLE ROW LEVEL SECURITY"))
        op.execute(
            sa.text(
                "CREATE POLICY tenant_isolation ON idcard_institution_features FOR ALL "
                f"USING ({_POLICY}) WITH CHECK ({_POLICY})"
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text("DROP POLICY IF EXISTS tenant_isolation ON idcard_institution_features"))
    op.drop_table("idcard_workflow_presets")
    op.drop_table("idcard_qr_configurations")
    op.drop_table("idcard_institution_features")
    op.drop_table("idcard_feature_catalog")
