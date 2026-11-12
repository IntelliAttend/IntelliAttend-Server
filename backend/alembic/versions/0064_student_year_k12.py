"""widen the student year constraint to cover K-12 grades

The check on student_profiles.year was ``year BETWEEN 1 AND 5`` - a
higher-education shape (B.Tech years 1..5). A K-12 school holds students in
Class 6..12, so the constraint rejected a sixth of the grades a school
actually teaches.

One range now covers both: 1..12 for grades, 1..5 for higher-ed years.

Revision ID: 0064_student_year_k12
Revises: 0063_reports
Create Date: 2026-11-11
"""

import sqlalchemy as sa

from alembic import op

revision = "0064_student_year_k12"
down_revision = "0063_reports"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_student_profiles_year", "student_profiles", type_="check"
    )
    op.create_check_constraint(
        "ck_student_profiles_year", "student_profiles", sa.text("year BETWEEN 1 AND 12")
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_student_profiles_year", "student_profiles", type_="check"
    )
    op.create_check_constraint(
        "ck_student_profiles_year", "student_profiles", sa.text("year BETWEEN 1 AND 5")
    )
