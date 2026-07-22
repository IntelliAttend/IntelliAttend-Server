"""add_syllabus_curriculum_tables

Revision ID: 794449a2399a
Revises: 0022
Create Date: 2026-07-11 20:07:22.174462

Adds the full syllabus/curriculum data model:
  - regulations
  - subject_syllabi
  - syllabus_units
  - lab_experiments
  - subject_textbooks
  - course_outcomes
  - topic_completions
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '794449a2399a'
down_revision: Union[str, Sequence[str], None] = '0022'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── regulations ──────────────────────────────────────────────────────────
    op.create_table(
        'regulations',
        sa.Column('id', sa.String(20), primary_key=True),
        sa.Column('code', sa.String(10), nullable=False, unique=True),
        sa.Column('name', sa.String(100), nullable=False),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('effective_year', sa.Integer(), nullable=False),
        sa.Column('total_credits', sa.Integer(), nullable=False, server_default='160'),
        sa.Column('min_attendance_pct', sa.Integer(), nullable=False, server_default='75'),
        sa.Column('condonation_min_pct', sa.Integer(), nullable=False, server_default='65'),
        sa.Column('duration_years', sa.Integer(), nullable=False, server_default='4'),
        sa.Column('max_years', sa.Integer(), nullable=False, server_default='8'),
        sa.Column('grading_scale', sa.JSON(), nullable=True),
        sa.Column('min_cgpa', sa.Float(), nullable=False, server_default='5.0'),
        sa.Column('program', sa.String(50), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ['institution_id'], ['institutions.id'], ondelete='CASCADE'
        ),
    )
    op.create_index('ix_regulations_institution', 'regulations', ['institution_id'])

    # ── subject_syllabi ───────────────────────────────────────────────────────
    op.create_table(
        'subject_syllabi',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('course_code', sa.String(20), nullable=False),
        sa.Column('regulation_id', sa.String(20), nullable=False),
        sa.Column('subject_type', sa.String(30), nullable=False, server_default='theory'),
        sa.Column('year', sa.Integer(), nullable=False),
        sa.Column('semester', sa.Integer(), nullable=False),
        sa.Column('semester_number', sa.Integer(), nullable=False),
        sa.Column('lectures_per_week', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('tutorials_per_week', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('practicals_per_week', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('credits', sa.Float(), nullable=False, server_default='0'),
        sa.Column('max_marks_internal', sa.Integer(), nullable=False, server_default='40'),
        sa.Column('max_marks_external', sa.Integer(), nullable=False, server_default='60'),
        sa.Column('is_mandatory_noncredit', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('is_elective', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('elective_pool', sa.String(30), nullable=True),
        sa.Column('introduction', sa.Text(), nullable=True),
        sa.Column('prerequisites', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['course_code'], ['courses.code'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['regulation_id'], ['regulations.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('course_code', 'regulation_id', name='uq_subject_syllabus_course_reg'),
    )
    op.create_index('ix_subject_syllabi_course_code', 'subject_syllabi', ['course_code'])
    op.create_index('ix_subject_syllabi_semester', 'subject_syllabi', ['regulation_id', 'semester_number'])

    # ── syllabus_units ────────────────────────────────────────────────────────
    op.create_table(
        'syllabus_units',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('course_code', sa.String(20), nullable=False),
        sa.Column('regulation_id', sa.String(20), nullable=False),
        sa.Column('unit_number', sa.Integer(), nullable=False),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('topics', sa.JSON(), nullable=False),
        sa.Column('hours', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['course_code'], ['courses.code'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['regulation_id'], ['regulations.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('course_code', 'regulation_id', 'unit_number',
                            name='uq_syllabus_unit_course_reg_unit'),
    )
    op.create_index('ix_syllabus_units_course_code', 'syllabus_units', ['course_code'])
    op.create_index('ix_syllabus_units_course_reg', 'syllabus_units', ['course_code', 'regulation_id'])

    # ── lab_experiments ───────────────────────────────────────────────────────
    op.create_table(
        'lab_experiments',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('course_code', sa.String(20), nullable=False),
        sa.Column('regulation_id', sa.String(20), nullable=False),
        sa.Column('week_number', sa.Integer(), nullable=False),
        sa.Column('title', sa.String(300), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['course_code'], ['courses.code'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['regulation_id'], ['regulations.id'], ondelete='CASCADE'),
    )
    op.create_index('ix_lab_experiments_course_code', 'lab_experiments', ['course_code'])
    op.create_index('ix_lab_experiments_course_reg', 'lab_experiments', ['course_code', 'regulation_id'])

    # ── subject_textbooks ─────────────────────────────────────────────────────
    op.create_table(
        'subject_textbooks',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('course_code', sa.String(20), nullable=False),
        sa.Column('regulation_id', sa.String(20), nullable=False),
        sa.Column('book_type', sa.String(20), nullable=False, server_default='textbook'),
        sa.Column('serial_number', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('title', sa.String(500), nullable=False),
        sa.Column('authors', sa.String(500), nullable=True),
        sa.Column('publisher', sa.String(200), nullable=True),
        sa.Column('edition', sa.String(50), nullable=True),
        sa.Column('url', sa.String(1000), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['course_code'], ['courses.code'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['regulation_id'], ['regulations.id'], ondelete='CASCADE'),
    )
    op.create_index('ix_subject_textbooks_course_code', 'subject_textbooks', ['course_code'])
    op.create_index('ix_subject_textbooks_course_reg', 'subject_textbooks', ['course_code', 'regulation_id'])

    # ── course_outcomes ───────────────────────────────────────────────────────
    op.create_table(
        'course_outcomes',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('course_code', sa.String(20), nullable=False),
        sa.Column('regulation_id', sa.String(20), nullable=False),
        sa.Column('co_number', sa.Integer(), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('bloom_level', sa.String(20), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['course_code'], ['courses.code'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['regulation_id'], ['regulations.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('course_code', 'regulation_id', 'co_number',
                            name='uq_course_outcome_course_reg_co'),
    )
    op.create_index('ix_course_outcomes_course_code', 'course_outcomes', ['course_code'])
    op.create_index('ix_course_outcomes_course_reg', 'course_outcomes', ['course_code', 'regulation_id'])

    # ── topic_completions ─────────────────────────────────────────────────────
    op.create_table(
        'topic_completions',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('syllabus_unit_id', sa.String(36), nullable=False),
        sa.Column('topic_index', sa.Integer(), nullable=False),
        sa.Column('faculty_id', sa.String(128), nullable=False),
        sa.Column('section_id', sa.String(50), nullable=False),
        sa.Column('course_code', sa.String(20), nullable=False),
        sa.Column('is_completed', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column('completed_at', sa.DateTime(), nullable=True),
        sa.Column('session_id', sa.String(36), nullable=True),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['syllabus_unit_id'], ['syllabus_units.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['faculty_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['section_id'], ['sections.id'], ondelete='CASCADE'),
        sa.UniqueConstraint(
            'syllabus_unit_id', 'topic_index', 'faculty_id', 'section_id',
            name='uq_topic_completion_unit_topic_faculty_section'
        ),
    )
    op.create_index('ix_topic_completions_syllabus_unit_id', 'topic_completions', ['syllabus_unit_id'])
    op.create_index('ix_topic_completions_faculty_id', 'topic_completions', ['faculty_id'])
    op.create_index('ix_topic_completions_section_id', 'topic_completions', ['section_id'])
    op.create_index('ix_topic_completions_section_course', 'topic_completions', ['section_id', 'course_code'])
    op.create_index('ix_topic_completions_faculty_course', 'topic_completions', ['faculty_id', 'course_code'])


def downgrade() -> None:
    op.drop_table('topic_completions')
    op.drop_table('course_outcomes')
    op.drop_table('subject_textbooks')
    op.drop_table('lab_experiments')
    op.drop_table('syllabus_units')
    op.drop_table('subject_syllabi')
    op.drop_table('regulations')
