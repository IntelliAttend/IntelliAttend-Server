"""DATABASE-012: attendance uniqueness must include the tenant.

Revision ID: u1b2c3d4e5f6
Revises: t0a1b2c3d4e5
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "u1b2c3d4e5f6"
down_revision = "t0a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Backfill tenant from the owning rows before tightening uniqueness.
    op.execute(
        sa.text(
            """
            UPDATE attendance_records ar
            SET institution_id = s.institution_id
            FROM attendance_sessions s
            WHERE ar.session_id = s.id AND ar.institution_id IS NULL
            """
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE attendance_summary asum
            SET institution_id = u.institution_id
            FROM users u
            WHERE asum.student_id = u.id AND asum.institution_id IS NULL
            """
        )
    )

    op.drop_constraint(
        "uq_attendance_records_session_student",
        "attendance_records",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_attendance_records_tenant_session_student",
        "attendance_records",
        ["institution_id", "session_id", "student_id"],
    )
    op.drop_constraint("uq_attendance_summary", "attendance_summary", type_="unique")
    op.create_unique_constraint(
        "uq_attendance_summary_tenant",
        "attendance_summary",
        ["institution_id", "student_id", "course_code", "section_id", "academic_year", "semester"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_attendance_summary_tenant", "attendance_summary", type_="unique"
    )
    op.create_unique_constraint(
        "uq_attendance_summary",
        "attendance_summary",
        ["student_id", "course_code", "section_id", "academic_year", "semester"],
    )
    op.drop_constraint(
        "uq_attendance_records_tenant_session_student",
        "attendance_records",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_attendance_records_session_student",
        "attendance_records",
        ["session_id", "student_id"],
    )
