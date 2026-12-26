"""ID Card platform template blueprints, versions and institution assignments

Revision ID: 0061_idcard_template_governance
Revises: 0060_idcard_platform_foundation
Create Date: 2026-11-27

Stage 2. Platform-owned blueprints and immutable published versions are kept
separate from tenant operational templates. Institutions explicitly select a
published version; the pinned version is not changed by later publications.
"""

import sqlalchemy as sa
from alembic import op

revision = "0061_idcard_template_governance"
down_revision = "0060_idcard_platform_foundation"
branch_labels = None
depends_on = None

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
        "idcard_template_blueprints",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("template_code", sa.String(50), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("audience", sa.String(30), nullable=False),
        sa.Column("orientation", sa.String(10), nullable=False, server_default="PORTRAIT"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="DRAFT"),
        sa.Column("created_by", sa.String(128), nullable=False),
        _created(),
        _updated(),
        sa.UniqueConstraint("template_code", name="uq_idcard_template_blueprint_code"),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'PUBLISHED', 'ARCHIVED')",
            name="ck_idcard_template_blueprint_status",
        ),
    )
    op.create_index("ix_idcard_template_blueprints_status", "idcard_template_blueprints", ["status"])

    op.create_table(
        "idcard_template_versions",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column(
            "blueprint_id",
            sa.String(40),
            sa.ForeignKey("idcard_template_blueprints.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("status", sa.String(20), nullable=False, server_default="DRAFT"),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_by", sa.String(40), nullable=True),
        _created(),
        _updated(),
        sa.UniqueConstraint("blueprint_id", "version", name="uq_idcard_template_version"),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'PUBLISHED', 'ARCHIVED')",
            name="ck_idcard_template_version_status",
        ),
    )
    op.create_index("ix_idcard_template_versions_blueprint_id", "idcard_template_versions", ["blueprint_id"])
    op.create_index("ix_idcard_template_versions_status", "idcard_template_versions", ["status"])

    op.create_table(
        "idcard_institution_templates",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "institution_id",
            sa.String(20),
            sa.ForeignKey("institutions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "blueprint_version_id",
            sa.String(40),
            sa.ForeignKey("idcard_template_versions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "tenant_template_id",
            sa.BigInteger(),
            sa.ForeignKey("id_card_templates.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("status", sa.String(20), nullable=False, server_default="ACTIVE"),
        sa.Column("selected_by", sa.String(128), nullable=True),
        sa.Column("selected_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        _created(),
        _updated(),
        sa.UniqueConstraint(
            "institution_id", "blueprint_version_id", name="uq_idcard_institution_template_version"
        ),
    )
    op.create_index("ix_idcard_institution_templates_institution_id", "idcard_institution_templates", ["institution_id"])

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text("ALTER TABLE idcard_institution_templates ENABLE ROW LEVEL SECURITY"))
        op.execute(
            sa.text(
                "CREATE POLICY tenant_isolation ON idcard_institution_templates FOR ALL "
                f"USING ({_POLICY}) WITH CHECK ({_POLICY})"
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text("DROP POLICY IF EXISTS tenant_isolation ON idcard_institution_templates"))
    op.drop_table("idcard_institution_templates")
    op.drop_table("idcard_template_versions")
    op.drop_table("idcard_template_blueprints")
