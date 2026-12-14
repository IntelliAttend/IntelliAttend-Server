"""Examination paper management: templates, papers, versions, assignments.

Revision ID: 0093_examination_management
Revises: 0120_merge_idcard_schooldev

Creates only new tables. The permanent paper identity lives in
``exam_papers`` (UUID + human Paper ID); each revision is a row in
``exam_paper_versions`` so a submitted paper is never rewritten in place.
Assignment tokens are stored only as SHA-256 hashes.

Every table carries ``institution_id`` and the same ``tenant_isolation``
row-level-security policy used by ``0092_artifacts``. No existing table is
altered or dropped.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0093_examination_management"
down_revision: str | None = "0120_merge_idcard_schooldev"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

USING = """
(current_setting('app.current_platform', true) = 'true'
 OR institution_id = current_setting('app.current_institution_id', true))
"""

_JSONB = postgresql.JSONB(astext_type=sa.Text())


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in sa.inspect(op.get_bind()).get_indexes(table)}


def _policy(table: str, action: str) -> None:
    op.execute(
        f"""
        DO $$ BEGIN
          IF NOT EXISTS (
            SELECT 1 FROM pg_policy
            WHERE polrelid = 'public.{table}'::regclass AND polname = 'tenant_isolation'
          ) THEN
            CREATE POLICY tenant_isolation ON public.{table} FOR ALL USING ({USING});
          END IF;
        END $$;
        """
        if action == "create"
        else f"DROP POLICY IF EXISTS tenant_isolation ON public.{table}"
    )


def _enable_rls(table: str) -> None:
    op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE ONLY public.{table} FORCE ROW LEVEL SECURITY")
    _policy(table, "create")


def _create_index(table: str, name: str, columns: list[str], *, unique: bool = False) -> None:
    if name not in _indexes(table):
        op.create_index(name, table, columns, unique=unique)


def upgrade() -> None:
    tables = _tables()

    if "exam_templates" not in tables:
        op.create_table(
            "exam_templates",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("name", sa.String(150), nullable=False),
            sa.Column("code", sa.String(40), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("design_json", _JSONB, nullable=False),
            sa.Column("schema_version", sa.Integer(), nullable=False),
            sa.Column("is_system", sa.Boolean(), nullable=False),
            sa.Column("branding_locked", sa.Boolean(), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("duplicated_from_id", sa.String(36), nullable=True),
            sa.Column("created_by", sa.String(128), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["institution_id"],
                ["institutions.id"],
                name="fk_exam_templates_institution_id_institutions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["duplicated_from_id"],
                ["exam_templates.id"],
                name="fk_exam_templates_duplicated_from_id_exam_templates",
                ondelete="SET NULL",
            ),
            sa.ForeignKeyConstraint(
                ["created_by"],
                ["users.id"],
                name="fk_exam_templates_created_by_users",
                ondelete="SET NULL",
            ),
            sa.UniqueConstraint(
                "institution_id", "code", name="uq_exam_templates_institution_code"
            ),
            sa.CheckConstraint(
                "status IN ('active', 'archived')", name="ck_exam_templates_status"
            ),
            sa.CheckConstraint(
                "schema_version >= 1", name="ck_exam_templates_schema_version"
            ),
        )

    _create_index("exam_templates", "ix_exam_templates_tenant_status", ["institution_id", "status"])
    _create_index("exam_templates", "ix_exam_templates_tenant_system", ["institution_id", "is_system"])

    if "exam_template_assets" not in tables:
        op.create_table(
            "exam_template_assets",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("template_id", sa.String(36), nullable=False),
            sa.Column("artifact_id", sa.String(36), nullable=True),
            sa.Column("asset_kind", sa.String(32), nullable=False),
            sa.Column("label", sa.String(120), nullable=True),
            sa.Column("metadata_json", _JSONB, nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["institution_id"],
                ["institutions.id"],
                name="fk_exam_template_assets_institution_id_institutions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["template_id"],
                ["exam_templates.id"],
                name="fk_exam_template_assets_template_id_exam_templates",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["artifact_id"],
                ["artifacts.id"],
                name="fk_exam_template_assets_artifact_id_artifacts",
                ondelete="SET NULL",
            ),
            sa.CheckConstraint(
                "asset_kind IN ('college_logo', 'intelliattend_logo', 'image', 'other')",
                name="ck_exam_template_assets_kind",
            ),
        )

    _create_index(
        "exam_template_assets",
        "ix_exam_template_assets_template",
        ["institution_id", "template_id"],
    )
    _create_index(
        "exam_template_assets",
        "ix_exam_template_assets_kind",
        ["institution_id", "asset_kind"],
    )

    if "examinations" not in tables:
        op.create_table(
            "examinations",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("name", sa.String(200), nullable=False),
            sa.Column("code", sa.String(40), nullable=True),
            sa.Column("category", sa.String(30), nullable=False),
            sa.Column("academic_year", sa.String(20), nullable=False),
            sa.Column("semester", sa.String(20), nullable=True),
            sa.Column("department_id", sa.String(20), nullable=True),
            sa.Column("program_id", sa.String(20), nullable=True),
            sa.Column("section_id", sa.String(50), nullable=True),
            sa.Column("course_code", sa.String(20), nullable=True),
            sa.Column("exam_series_id", sa.Integer(), nullable=True),
            sa.Column("exam_session_id", sa.Integer(), nullable=True),
            sa.Column("starts_on", sa.Date(), nullable=True),
            sa.Column("ends_on", sa.Date(), nullable=True),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("settings_json", _JSONB, nullable=False),
            sa.Column("created_by", sa.String(128), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["institution_id"],
                ["institutions.id"],
                name="fk_examinations_institution_id_institutions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["department_id"],
                ["departments.id"],
                name="fk_examinations_department_id_departments",
                ondelete="SET NULL",
            ),
            sa.ForeignKeyConstraint(
                ["program_id"],
                ["programs.id"],
                name="fk_examinations_program_id_programs",
                ondelete="SET NULL",
            ),
            sa.ForeignKeyConstraint(
                ["section_id"],
                ["sections.id"],
                name="fk_examinations_section_id_sections",
                ondelete="SET NULL",
            ),
            sa.ForeignKeyConstraint(
                ["course_code"],
                ["courses.code"],
                name="fk_examinations_course_code_courses",
                ondelete="SET NULL",
            ),
            sa.ForeignKeyConstraint(
                ["exam_series_id"],
                ["exam_series.id"],
                name="fk_examinations_exam_series_id_exam_series",
                ondelete="SET NULL",
            ),
            sa.ForeignKeyConstraint(
                ["created_by"],
                ["users.id"],
                name="fk_examinations_created_by_users",
                ondelete="SET NULL",
            ),
            sa.UniqueConstraint("institution_id", "code", name="uq_examinations_institution_code"),
            sa.CheckConstraint(
                "category IN ('internal_assessment', 'mid_term', 'semester_end',"
                " 'supplementary', 'backlog', 'model', 'practical', 'school')",
                name="ck_examinations_category",
            ),
            sa.CheckConstraint(
                "status IN ('draft', 'published', 'archived')",
                name="ck_examinations_status",
            ),
            sa.CheckConstraint(
                "ends_on IS NULL OR starts_on IS NULL OR ends_on >= starts_on",
                name="ck_examinations_date_bounds",
            ),
        )

    _create_index("examinations", "ix_examinations_tenant_status", ["institution_id", "status"])
    _create_index("examinations", "ix_examinations_tenant_year", ["institution_id", "academic_year"])

    if "exam_papers" not in tables:
        op.create_table(
            "exam_papers",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("examination_id", sa.String(36), nullable=False),
            sa.Column("template_id", sa.String(36), nullable=False),
            sa.Column("paper_code", sa.String(32), nullable=False),
            sa.Column("title", sa.String(250), nullable=False),
            sa.Column("subject_name", sa.String(200), nullable=False),
            sa.Column("subject_code", sa.String(40), nullable=True),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("current_version_no", sa.Integer(), nullable=False),
            sa.Column("paper_size", sa.String(10), nullable=False),
            sa.Column("orientation", sa.String(10), nullable=False),
            sa.Column("print_sides", sa.String(10), nullable=False),
            sa.Column("branding_locked", sa.Boolean(), nullable=False),
            sa.Column("created_by", sa.String(128), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["institution_id"],
                ["institutions.id"],
                name="fk_exam_papers_institution_id_institutions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["examination_id"],
                ["examinations.id"],
                name="fk_exam_papers_examination_id_examinations",
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["template_id"],
                ["exam_templates.id"],
                name="fk_exam_papers_template_id_exam_templates",
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["created_by"],
                ["users.id"],
                name="fk_exam_papers_created_by_users",
                ondelete="SET NULL",
            ),
            sa.UniqueConstraint(
                "institution_id", "paper_code", name="uq_exam_papers_institution_code"
            ),
            sa.CheckConstraint(
                "status IN ('draft', 'assigned', 'in_progress', 'submitted', 'locked',"
                " 'archived')",
                name="ck_exam_papers_status",
            ),
            sa.CheckConstraint(
                "paper_size IN ('A4', 'A3', 'LEGAL')", name="ck_exam_papers_size"
            ),
            sa.CheckConstraint(
                "orientation IN ('portrait', 'landscape')",
                name="ck_exam_papers_orientation",
            ),
            sa.CheckConstraint(
                "print_sides IN ('single', 'double')",
                name="ck_exam_papers_print_sides",
            ),
            sa.CheckConstraint(
                "current_version_no >= 0", name="ck_exam_papers_version_no"
            ),
        )

    _create_index("exam_papers", "ix_exam_papers_tenant_status", ["institution_id", "status"])
    _create_index(
        "exam_papers",
        "ix_exam_papers_tenant_examination",
        ["institution_id", "examination_id"],
    )

    if "exam_paper_versions" not in tables:
        op.create_table(
            "exam_paper_versions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("paper_id", sa.String(36), nullable=False),
            sa.Column("previous_version_id", sa.String(36), nullable=True),
            sa.Column("version_no", sa.Integer(), nullable=False),
            sa.Column("version_label", sa.String(64), nullable=True),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("is_current", sa.Boolean(), nullable=False),
            sa.Column("change_summary", sa.Text(), nullable=True),
            sa.Column("content_snapshot", _JSONB, nullable=True),
            sa.Column("content_hash", sa.String(64), nullable=True),
            sa.Column("created_by", sa.String(128), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(
                ["institution_id"],
                ["institutions.id"],
                name="fk_exam_paper_versions_institution_id_institutions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["paper_id"],
                ["exam_papers.id"],
                name="fk_exam_paper_versions_paper_id_exam_papers",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["previous_version_id"],
                ["exam_paper_versions.id"],
                name="fk_exam_paper_versions_previous_version_id_exam_paper_versions",
                ondelete="SET NULL",
            ),
            sa.ForeignKeyConstraint(
                ["created_by"],
                ["users.id"],
                name="fk_exam_paper_versions_created_by_users",
                ondelete="SET NULL",
            ),
            sa.UniqueConstraint(
                "paper_id", "version_no", name="uq_exam_paper_versions_paper_no"
            ),
            sa.CheckConstraint(
                "status IN ('draft', 'submitted', 'locked', 'superseded')",
                name="ck_exam_paper_versions_status",
            ),
            sa.CheckConstraint("version_no >= 1", name="ck_exam_paper_versions_no"),
        )

    _create_index(
        "exam_paper_versions",
        "ix_exam_paper_versions_tenant_paper",
        ["institution_id", "paper_id"],
    )
    _create_index(
        "exam_paper_versions",
        "ix_exam_paper_versions_tenant_status",
        ["institution_id", "status"],
    )
    _create_index(
        "exam_paper_versions",
        "ix_exam_paper_versions_current",
        ["paper_id", "is_current"],
    )

    if "exam_paper_sections" not in tables:
        op.create_table(
            "exam_paper_sections",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("paper_version_id", sa.String(36), nullable=False),
            sa.Column("parent_section_id", sa.String(36), nullable=True),
            sa.Column("section_order", sa.Integer(), nullable=False),
            sa.Column("title", sa.String(200), nullable=False),
            sa.Column("instructions", sa.Text(), nullable=True),
            sa.Column("marks_total", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["institution_id"],
                ["institutions.id"],
                name="fk_exam_paper_sections_institution_id_institutions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["paper_version_id"],
                ["exam_paper_versions.id"],
                name="fk_exam_paper_sections_paper_version_id_exam_paper_versions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["parent_section_id"],
                ["exam_paper_sections.id"],
                name="fk_exam_paper_sections_parent_section_id_exam_paper_sections",
                ondelete="CASCADE",
            ),
            sa.CheckConstraint(
                "section_order >= 0", name="ck_exam_paper_sections_order"
            ),
        )

    _create_index(
        "exam_paper_sections",
        "ix_exam_paper_sections_version_order",
        ["paper_version_id", "section_order"],
    )
    _create_index(
        "exam_paper_sections",
        "ix_exam_paper_sections_tenant",
        ["institution_id", "paper_version_id"],
    )

    if "exam_paper_questions" not in tables:
        op.create_table(
            "exam_paper_questions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("paper_version_id", sa.String(36), nullable=False),
            sa.Column("section_id", sa.String(36), nullable=True),
            sa.Column("question_order", sa.Integer(), nullable=False),
            sa.Column("question_number", sa.String(20), nullable=True),
            sa.Column("question_type", sa.String(20), nullable=False),
            sa.Column("content_json", _JSONB, nullable=False),
            sa.Column("prompt_text", sa.Text(), nullable=True),
            sa.Column("options_json", _JSONB, nullable=True),
            sa.Column("answer_json", _JSONB, nullable=True),
            sa.Column("marks", sa.Integer(), nullable=False),
            sa.Column("difficulty", sa.String(10), nullable=True),
            sa.Column("choice_group", sa.String(36), nullable=True),
            sa.Column("choice_label", sa.String(20), nullable=True),
            sa.Column("syllabus_unit_id", sa.String(36), nullable=True),
            sa.Column("course_outcome_id", sa.String(36), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["institution_id"],
                ["institutions.id"],
                name="fk_exam_paper_questions_institution_id_institutions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["paper_version_id"],
                ["exam_paper_versions.id"],
                name="fk_exam_paper_questions_paper_version_id_exam_paper_versions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["section_id"],
                ["exam_paper_sections.id"],
                name="fk_exam_paper_questions_section_id_exam_paper_sections",
                ondelete="SET NULL",
            ),
            sa.ForeignKeyConstraint(
                ["syllabus_unit_id"],
                ["syllabus_units.id"],
                name="fk_exam_paper_questions_syllabus_unit_id_syllabus_units",
                ondelete="SET NULL",
            ),
            sa.ForeignKeyConstraint(
                ["course_outcome_id"],
                ["course_outcomes.id"],
                name="fk_exam_paper_questions_course_outcome_id_course_outcomes",
                ondelete="SET NULL",
            ),
            sa.CheckConstraint(
                "question_type IN ('descriptive', 'short_answer', 'long_answer', 'mcq',"
                " 'numerical', 'internal_choice')",
                name="ck_exam_paper_questions_type",
            ),
            sa.CheckConstraint(
                "difficulty IS NULL OR difficulty IN ('easy', 'medium', 'hard')",
                name="ck_exam_paper_questions_difficulty",
            ),
            sa.CheckConstraint("marks >= 0", name="ck_exam_paper_questions_marks"),
            sa.CheckConstraint(
                "question_order >= 0", name="ck_exam_paper_questions_order"
            ),
        )

    _create_index(
        "exam_paper_questions",
        "ix_exam_paper_questions_version_order",
        ["paper_version_id", "question_order"],
    )
    _create_index(
        "exam_paper_questions",
        "ix_exam_paper_questions_section_order",
        ["section_id", "question_order"],
    )
    _create_index(
        "exam_paper_questions",
        "ix_exam_paper_questions_tenant",
        ["institution_id", "paper_version_id"],
    )
    _create_index(
        "exam_paper_questions", "ix_exam_paper_questions_choice", ["choice_group"]
    )

    if "exam_paper_assignments" not in tables:
        op.create_table(
            "exam_paper_assignments",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("paper_id", sa.String(36), nullable=False),
            sa.Column("faculty_user_id", sa.String(128), nullable=False),
            sa.Column("assigned_by", sa.String(128), nullable=True),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("assignment_token_hash", sa.String(64), nullable=True),
            sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("instructions", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["institution_id"],
                ["institutions.id"],
                name="fk_exam_paper_assignments_institution_id_institutions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["paper_id"],
                ["exam_papers.id"],
                name="fk_exam_paper_assignments_paper_id_exam_papers",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["faculty_user_id"],
                ["users.id"],
                name="fk_exam_paper_assignments_faculty_user_id_users",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["assigned_by"],
                ["users.id"],
                name="fk_exam_paper_assignments_assigned_by_users",
                ondelete="SET NULL",
            ),
            sa.UniqueConstraint(
                "paper_id",
                "faculty_user_id",
                name="uq_exam_paper_assignments_paper_faculty",
            ),
            sa.CheckConstraint(
                "status IN ('pending', 'accepted', 'revoked', 'completed', 'expired')",
                name="ck_exam_paper_assignments_status",
            ),
        )

    _create_index(
        "exam_paper_assignments",
        "ix_exam_paper_assignments_tenant_faculty",
        ["institution_id", "faculty_user_id", "status"],
    )
    _create_index(
        "exam_paper_assignments",
        "ix_exam_paper_assignments_tenant_paper",
        ["institution_id", "paper_id"],
    )
    _create_index(
        "exam_paper_assignments",
        "uq_exam_paper_assignments_token",
        ["assignment_token_hash"],
        unique=True,
    )

    if "exam_paper_submissions" not in tables:
        op.create_table(
            "exam_paper_submissions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("paper_id", sa.String(36), nullable=False),
            sa.Column("version_id", sa.String(36), nullable=False),
            sa.Column("assignment_id", sa.String(36), nullable=True),
            sa.Column("submitted_by", sa.String(128), nullable=True),
            sa.Column("submission_status", sa.String(20), nullable=False),
            sa.Column("content_hash", sa.String(64), nullable=False),
            sa.Column("content_snapshot", _JSONB, nullable=False),
            sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("ip_address", sa.String(64), nullable=True),
            sa.Column("user_agent", sa.String(255), nullable=True),
            sa.ForeignKeyConstraint(
                ["institution_id"],
                ["institutions.id"],
                name="fk_exam_paper_submissions_institution_id_institutions",
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["paper_id"],
                ["exam_papers.id"],
                name="fk_exam_paper_submissions_paper_id_exam_papers",
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["version_id"],
                ["exam_paper_versions.id"],
                name="fk_exam_paper_submissions_version_id_exam_paper_versions",
                ondelete="RESTRICT",
            ),
            sa.ForeignKeyConstraint(
                ["assignment_id"],
                ["exam_paper_assignments.id"],
                name="fk_exam_paper_submissions_assignment_id_exam_paper_assignments",
                ondelete="SET NULL",
            ),
            sa.ForeignKeyConstraint(
                ["submitted_by"],
                ["users.id"],
                name="fk_exam_paper_submissions_submitted_by_users",
                ondelete="SET NULL",
            ),
            sa.UniqueConstraint(
                "version_id", name="uq_exam_paper_submissions_version"
            ),
            sa.CheckConstraint(
                "submission_status IN ('submitted', 'locked')",
                name="ck_exam_paper_submissions_status",
            ),
        )

    _create_index(
        "exam_paper_submissions",
        "ix_exam_paper_submissions_tenant_paper",
        ["institution_id", "paper_id", "submitted_at"],
    )
    _create_index(
        "exam_paper_submissions",
        "ix_exam_paper_submissions_tenant",
        ["institution_id", "submitted_at"],
    )

    for table in (
        "exam_templates",
        "exam_template_assets",
        "examinations",
        "exam_papers",
        "exam_paper_versions",
        "exam_paper_sections",
        "exam_paper_questions",
        "exam_paper_assignments",
        "exam_paper_submissions",
    ):
        _enable_rls(table)


def downgrade() -> None:
    for table in (
        "exam_paper_submissions",
        "exam_paper_assignments",
        "exam_paper_questions",
        "exam_paper_sections",
        "exam_paper_versions",
        "exam_papers",
        "examinations",
        "exam_template_assets",
        "exam_templates",
    ):
        _policy(table, "drop")
        op.drop_table(table)
