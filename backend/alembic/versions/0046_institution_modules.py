"""institution module activations

Records which modules a tenant has bought. Definitions stay in
app.core.tenancy.entitlements. This migration does not gate any route.

The mrcet backfill records the surfaces the monolith already exposes to
that one tenant. It is not a commercial contract, and it does not grant
reserved modules (examinations, campus_perimeter) that have no routes.

Revision ID: 0046_institution_modules
Revises: 0045_merge_heads
Create Date: 2026-11-08
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0046_institution_modules"
down_revision = "0045_merge_heads"
branch_labels = None
depends_on = None

TABLE_NAME = "institution_modules"

# Shipping surfaces already reachable by the only consolidated tenant.
# plan_code is the preset that contains the module. NULL means the surface
# is already in the monolith but is sold à la carte, not as part of a plan
# the tenant has been formally assigned.
_MRCET_SURFACES = (
    ("attendance_core", "campus_core"),
    ("admin_console", "campus_core"),
    ("smartboard", "smart_campus"),
    ("media_push", "smart_campus"),
    ("notifications", None),
    ("student_app", None),
    ("transport", None),
    ("syllabus", None),
    ("leaves", None),
    ("resources", None),
)


def upgrade() -> None:
    op.create_table(
        TABLE_NAME,
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("module_code", sa.String(40), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("plan_code", sa.String(40), nullable=True),
        sa.Column(
            "config",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "activated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("institution_id", "module_code"),
        sa.CheckConstraint(
            "plan_code IS NULL OR plan_code IN "
            "('campus_core', 'smart_campus', 'campus_enterprise')",
            name="ck_institution_modules_plan_code",
        ),
    )
    op.create_index(
        "ix_institution_modules_institution",
        TABLE_NAME,
        ["institution_id"],
    )

    bind = op.get_bind()
    for module_code, plan_code in _MRCET_SURFACES:
        bind.execute(
            sa.text(
                """
                INSERT INTO institution_modules
                    (institution_id, module_code, enabled, plan_code, config, activated_at)
                SELECT id, :module_code, true, :plan_code, '{}'::jsonb, now()
                FROM institutions
                WHERE slug = 'mrcet'
                ON CONFLICT (institution_id, module_code) DO NOTHING
                """
            ),
            {"module_code": module_code, "plan_code": plan_code},
        )


def downgrade() -> None:
    op.drop_index("ix_institution_modules_institution", table_name=TABLE_NAME)
    op.drop_table(TABLE_NAME)
