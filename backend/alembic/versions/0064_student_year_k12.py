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

from alembic import op

revision = "0064_student_year_k12"
down_revision = "0063_reports"
branch_labels = None
depends_on = None


def _drop_year_check() -> None:
    """Drop whichever historical name the constraint was created under."""
    op.execute(
        """
        DO $$
        DECLARE name text;
        BEGIN
            SELECT conname INTO name
            FROM pg_constraint
            WHERE conrelid = 'student_profiles'::regclass
              AND contype = 'c'
              AND conname IN (
                  'ck_student_profiles_year',
                  'ck_student_profiles_ck_student_profiles_year'
              )
            LIMIT 1;
            IF name IS NOT NULL THEN
                EXECUTE format('ALTER TABLE student_profiles DROP CONSTRAINT %I', name);
            END IF;
        END $$;
        """
    )


def _create_year_check(limit: int) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_student_profiles_year'
                  AND conrelid = 'student_profiles'::regclass
            ) THEN
                ALTER TABLE student_profiles
                    ADD CONSTRAINT ck_student_profiles_year
                    CHECK (year BETWEEN 1 AND {limit});
            END IF;
        END $$;
        """
    )


def upgrade() -> None:
    _drop_year_check()
    _create_year_check(12)


def downgrade() -> None:
    _drop_year_check()
    _create_year_check(5)
