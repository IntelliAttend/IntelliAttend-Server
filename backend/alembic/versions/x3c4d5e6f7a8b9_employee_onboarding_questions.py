"""employee onboarding questions (configurable skills questionnaire)

Revision ID: x3c4d5e6f7a8b9
Revises: w2b3c4d5e6f7
Create Date: 2026-12-16

Institutions configure their own onboarding skills questions; answers are
stored on employees.skills keyed by question key. No questions are seeded
by this migration — admins load a starter set explicitly from Employee
Setup when they want one.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "x3c4d5e6f7a8b9"
down_revision = "w2b3c4d5e6f7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "employee_onboarding_questions",
        sa.Column("id", sa.String(length=40), primary_key=True),
        sa.Column("institution_id", sa.String(length=20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key", sa.String(length=80), nullable=False),
        sa.Column("label", sa.String(length=255), nullable=False),
        sa.Column("category", sa.String(length=80), nullable=False, server_default="general"),
        sa.Column("response_type", sa.String(length=20), nullable=False, server_default="bool"),
        sa.Column("options", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("institution_id", "key", name="uq_employee_onboarding_questions_institution_key"),
    )
    op.create_index(
        "ix_employee_onboarding_questions_institution_active",
        "employee_onboarding_questions",
        ["institution_id", "is_active", "sort_order"],
    )


def downgrade() -> None:
    op.drop_index("ix_employee_onboarding_questions_institution_active", table_name="employee_onboarding_questions")
    op.drop_table("employee_onboarding_questions")
