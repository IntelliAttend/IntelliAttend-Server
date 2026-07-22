"""Add faculty_allocations table for explicit faculty-subject-section mapping.

Creates the faculty_allocations table that serves as the source of truth for
'Who teaches what to whom'. Each row maps a faculty member to a specific
course/section/semester combination within a regulation.

Revision ID: 0023
Revises: 0022
Create Date: 2026-07-11
"""

from alembic import op
import sqlalchemy as sa

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "faculty_allocations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "institution_id",
            sa.String(20),
            sa.ForeignKey("institutions.id"),
            nullable=False,
        ),
        sa.Column(
            "faculty_id",
            sa.String(128),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "course_code",
            sa.String(20),
            sa.ForeignKey("courses.code", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "section_id",
            sa.String(50),
            sa.ForeignKey("sections.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("academic_year", sa.String(9), nullable=False),
        sa.Column("semester", sa.Integer(), nullable=False),
        sa.Column(
            "regulation_id",
            sa.String(36),
            sa.ForeignKey("regulations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "faculty_id",
            "course_code",
            "section_id",
            "academic_year",
            "semester",
            name="uq_faculty_allocations",
        ),
    )

    op.create_index(
        "ix_faculty_allocations_faculty",
        "faculty_allocations",
        ["faculty_id"],
    )
    op.create_index(
        "ix_faculty_allocations_section",
        "faculty_allocations",
        ["section_id"],
    )
    op.create_index(
        "ix_faculty_allocations_course",
        "faculty_allocations",
        ["course_code"],
    )
    op.create_index(
        "ix_faculty_allocations_active",
        "faculty_allocations",
        ["is_active", "institution_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_faculty_allocations_active", table_name="faculty_allocations")
    op.drop_index("ix_faculty_allocations_course", table_name="faculty_allocations")
    op.drop_index("ix_faculty_allocations_section", table_name="faculty_allocations")
    op.drop_index("ix_faculty_allocations_faculty", table_name="faculty_allocations")
    op.drop_table("faculty_allocations")
