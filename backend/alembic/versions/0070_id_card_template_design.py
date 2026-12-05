"""Data-driven ID-card design document on tenant templates.

Revision ID: 0070_id_card_template_design
Revises: 0069_flower_one_template_seed
Create Date: 2026-12-04

Published platform versions may carry a ``design`` JSON document (canvas,
backgrounds, positioned elements). Selecting a version copies that document
onto the tenant template so the institution renders the exact published design.
The column is nullable with no backfill: every existing template keeps its
hardcoded renderer and continues to render unchanged.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0070_id_card_template_design"
down_revision = "0069_flower_one_template_seed"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("id_card_templates") as batch:
        batch.add_column(
            sa.Column(
                "design",
                JSONB().with_variant(sa.JSON(), "sqlite"),
                nullable=True,
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("id_card_templates") as batch:
        batch.drop_column("design")
