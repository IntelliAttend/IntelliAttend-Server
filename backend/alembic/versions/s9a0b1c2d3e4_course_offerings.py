"""Subjects are offered to programmes/class levels/terms, not just departments.

Revision ID: s9a0b1c2d3e4
Revises: r8f9g0a1b2c3
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "s9a0b1c2d3e4"
down_revision = "r8f9g0a1b2c3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "course_offerings",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("course_code", sa.String(20), sa.ForeignKey("courses.code", ondelete="CASCADE"), nullable=False),
        sa.Column("program_id", sa.String(20), sa.ForeignKey("programs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("class_level", sa.String(60), nullable=True),
        sa.Column("term_id", sa.String(64), sa.ForeignKey("academic_terms.id", ondelete="SET NULL"), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_course_offerings_institution_id", "course_offerings", ["institution_id"])
    op.create_index("ix_course_offerings_course_code", "course_offerings", ["course_code"])
    op.create_index("ix_course_offerings_program_id", "course_offerings", ["program_id"])
    op.create_index("ix_course_offerings_class_level", "course_offerings", ["class_level"])
    op.create_index("ix_course_offerings_term_id", "course_offerings", ["term_id"])
    op.create_index(
        "uq_course_offerings_scope", "course_offerings",
        ["institution_id", "course_code", "program_id", "class_level", "term_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("course_offerings")
