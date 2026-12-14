"""the examination-category catalogue

``examinations.category`` used to accept eight values
(``internal_assessment``, ``mid_term``, ``semester_end``, ``supplementary``,
``backlog``, ``model``, ``practical``, ``school``). The Examination Setup
dropdown now offers the categories that fit the institution: schools get
Formative/Summative Assessments, Unit and Periodic Tests, Quarterly,
Half-Yearly, Annual, Pre-Board, Board and Practical examinations; colleges and
universities get Mid-Term, Internal Assessment, Semester, End-Semester,
Supplementary, Backlog, Improvement, Re-Examination, Practical and Viva Voce
examinations.

The vocabulary is owned in code by ``app.core.exam_categories``; the model
builds its CHECK from the same tuple. This migration moves PostgreSQL onto the
wider vocabulary so the new values can be stored.

The change is additive: every old value is still accepted, so no existing
examination row has to be rewritten. The constraint is dropped and recreated
by name (the pattern used by ``0069_tenant_lifecycle``), guarded on its
existence so a partially-migrated database still converges.

Revision ID: 0099_exam_category_catalogue
Revises: 0098_exam_paper_candidates
Create Date: 2026-12-13
"""

from alembic import op

revision = "0099_exam_category_catalogue"
down_revision = "0098_exam_paper_candidates"
branch_labels = None
depends_on = None

_TABLE = "examinations"
_CONSTRAINT = "ck_examinations_category"

#: The eight values that existed before this migration.
_OLD = (
    "category IN ('internal_assessment', 'mid_term', 'semester_end',"
    " 'supplementary', 'backlog', 'model', 'practical', 'school')"
)

#: The full catalogue: the school set, the college set and the legacy values
#: (kept so old rows keep validating). Mirrors
#: ``app.core.exam_categories.EXAM_CATEGORY_VALUES``.
_NEW = (
    "category IN ('formative_assessment', 'summative_assessment', 'unit_test',"
    " 'periodic_test', 'quarterly_examination', 'half_yearly_examination',"
    " 'annual_examination', 'pre_board_examination', 'board_examination',"
    " 'practical_examination', 'mid_term_examination', 'internal_assessment',"
    " 'semester_examination', 'end_semester_examination',"
    " 'supplementary_examination', 'backlog_examination',"
    " 'improvement_examination', 're_examination', 'viva_voce', 'mid_term',"
    " 'semester_end', 'supplementary', 'backlog', 'model', 'practical',"
    " 'school')"
)

#: New values that have no old equivalent, grouped by what they fall back to
#: on downgrade.
_SCHOOL_NEW = (
    "formative_assessment",
    "summative_assessment",
    "unit_test",
    "periodic_test",
    "quarterly_examination",
    "half_yearly_examination",
    "annual_examination",
    "pre_board_examination",
    "board_examination",
)
_COLLEGE_NEW = (
    "mid_term_examination",
    "semester_examination",
    "end_semester_examination",
    "supplementary_examination",
    "backlog_examination",
    "improvement_examination",
    "re_examination",
    "viva_voce",
)

_SCHOOL_NEW_SQL = ", ".join(f"'{value}'" for value in _SCHOOL_NEW)
_COLLEGE_NEW_SQL = ", ".join(f"'{value}'" for value in _COLLEGE_NEW)


def _drop_constraint() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = '{_CONSTRAINT}'
                AND conrelid = '{_TABLE}'::regclass
            ) THEN
                ALTER TABLE {_TABLE} DROP CONSTRAINT {_CONSTRAINT};
            END IF;
        END $$;
        """
    )


def upgrade() -> None:
    _drop_constraint()
    op.execute(f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_CONSTRAINT} CHECK ({_NEW})")


def downgrade() -> None:
    # Fold any row using a new value back onto one the old vocabulary knows,
    # then restore the narrower constraint. Nothing is silently dropped: the
    # school-only values become ``school`` and the college-only values become
    # ``semester_end`` / ``practical``.
    op.execute(
        f"UPDATE {_TABLE} SET category = 'school' WHERE category IN ({_SCHOOL_NEW_SQL})"
    )
    op.execute(
        f"UPDATE {_TABLE} SET category = 'semester_end' WHERE category IN ({_COLLEGE_NEW_SQL})"
    )
    op.execute(
        f"UPDATE {_TABLE} SET category = 'practical' WHERE category = 'practical_examination'"
    )
    _drop_constraint()
    op.execute(f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_CONSTRAINT} CHECK ({_OLD})")
