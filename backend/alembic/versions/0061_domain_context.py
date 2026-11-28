"""Domain completeness: admission batches and versioned exam series.

Revision ID: 0061_domain_context
Revises: 0060_calendar_actions

Adds the academic identity matrix needed by the official MRCET notices:
admission cohorts, term scheme (annual/semester), exam series with
regulation/batch eligibility and fee/result windows, and links from exam
sections and sessions to those entities.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0061_domain_context"
down_revision: str | None = "0060_calendar_actions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _insp() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def _columns(table: str) -> set[str]:
    return {column["name"] for column in _insp().get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in _insp().get_indexes(table)}


def _constraints(table: str) -> set[str]:
    insp = _insp()
    names = {c["name"] for c in insp.get_unique_constraints(table)}
    names.update(c["name"] for c in insp.get_check_constraints(table))
    return names


def upgrade() -> None:
    tables = set(_insp().get_table_names())

    if "term_scheme" not in _columns("academic_terms"):
        op.add_column(
            "academic_terms",
            sa.Column(
                "term_scheme", sa.String(20), nullable=False, server_default="semester"
            ),
        )
    if "ck_academic_terms_term_scheme" not in _constraints("academic_terms"):
        op.create_check_constraint(
            "ck_academic_terms_term_scheme",
            "academic_terms",
            "term_scheme IN ('annual', 'semester')",
        )

    if "admission_batches" not in tables:
        op.create_table(
            "admission_batches",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("code", sa.String(30), nullable=False),
            sa.Column("name", sa.String(80), nullable=False),
            sa.Column("admission_year", sa.Integer(), nullable=False),
            sa.Column("program_id", sa.String(20), nullable=True),
            sa.Column("regulation_id", sa.String(20), nullable=True),
            sa.Column("starts_on", sa.Date(), nullable=True),
            sa.Column("ends_on", sa.Date(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("source", sa.String(20), nullable=False, server_default="configured"),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.ForeignKeyConstraint(
                ["institution_id"], ["institutions.id"], ondelete="CASCADE"
            ),
            sa.ForeignKeyConstraint(["program_id"], ["programs.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(
                ["regulation_id"], ["regulations.id"], ondelete="SET NULL"
            ),
            sa.UniqueConstraint(
                "institution_id", "code", "program_id", name="uq_admission_batches_code_program"
            ),
            sa.CheckConstraint("trim(code) <> ''", name="ck_admission_batches_code"),
            sa.CheckConstraint(
                "admission_year BETWEEN 1900 AND 2200", name="ck_admission_batches_year"
            ),
            sa.CheckConstraint(
                "source IN ('configured', 'observed', 'imported')",
                name="ck_admission_batches_source",
            ),
            sa.CheckConstraint(
                "starts_on IS NULL OR ends_on IS NULL OR starts_on < ends_on",
                name="ck_admission_batches_bounds",
            ),
        )
    for name, columns in (
        ("ix_admission_batches_tenant_year", ["institution_id", "admission_year"]),
        ("ix_admission_batches_program", ["institution_id", "program_id"]),
    ):
        if name not in _indexes("admission_batches"):
            op.create_index(name, "admission_batches", columns)

    if "exam_series" not in tables:
        op.create_table(
            "exam_series",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column("term_id", sa.String(64), nullable=False),
            sa.Column("regulation_id", sa.String(20), nullable=True),
            sa.Column("program_id", sa.String(20), nullable=True),
            sa.Column("code", sa.String(50), nullable=False),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column(
                "exam_kind", sa.String(20), nullable=False, server_default="regular"
            ),
            sa.Column(
                "eligible_batches", sa.JSON(), nullable=False, server_default=sa.text("'[]'")
            ),
            sa.Column(
                "session_windows",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'[\"FN\", \"AN\"]'"),
            ),
            sa.Column("starts_on", sa.Date(), nullable=False),
            sa.Column("ends_on", sa.Date(), nullable=False),
            sa.Column("fee_start_on", sa.Date(), nullable=True),
            sa.Column("fee_end_on", sa.Date(), nullable=True),
            sa.Column(
                "fee_late_slabs", sa.JSON(), nullable=False, server_default=sa.text("'[]'")
            ),
            sa.Column(
                "hall_ticket_rule", sa.JSON(), nullable=False, server_default=sa.text("'{}'")
            ),
            sa.Column("result_release_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("result_release_note", sa.String(200), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
            sa.Column("version_no", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("source_notice_ref", sa.String(200), nullable=True),
            sa.Column("effective_from", sa.Date(), nullable=True),
            sa.Column("effective_to", sa.Date(), nullable=True),
            sa.Column("created_by", sa.String(128), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.ForeignKeyConstraint(
                ["institution_id"], ["institutions.id"], ondelete="CASCADE"
            ),
            sa.ForeignKeyConstraint(["term_id"], ["academic_terms.id"], ondelete="RESTRICT"),
            sa.ForeignKeyConstraint(
                ["regulation_id"], ["regulations.id"], ondelete="SET NULL"
            ),
            sa.ForeignKeyConstraint(["program_id"], ["programs.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
            sa.UniqueConstraint(
                "institution_id", "code", "version_no", name="uq_exam_series_code_version"
            ),
            sa.CheckConstraint(
                "exam_kind IN ('mid', 'regular', 'supplementary', 'honors')",
                name="ck_exam_series_kind",
            ),
            sa.CheckConstraint(
                "status IN ('draft', 'published', 'superseded', 'cancelled')",
                name="ck_exam_series_status",
            ),
            sa.CheckConstraint("ends_on >= starts_on", name="ck_exam_series_bounds"),
            sa.CheckConstraint(
                "fee_end_on IS NULL OR fee_start_on IS NULL OR fee_end_on >= fee_start_on",
                name="ck_exam_series_fee_bounds",
            ),
        )
    for name, columns in (
        ("ix_exam_series_tenant_term", ["institution_id", "term_id"]),
        ("ix_exam_series_lookup", ["institution_id", "starts_on", "ends_on"]),
        ("ix_exam_series_status", ["institution_id", "status"]),
    ):
        if name not in _indexes("exam_series"):
            op.create_index(name, "exam_series", columns)

    exam_columns = _columns("exam_sessions")
    if "exam_series_id" not in exam_columns:
        op.add_column("exam_sessions", sa.Column("exam_series_id", sa.Integer(), nullable=True))
    if "session_window" not in exam_columns:
        op.add_column("exam_sessions", sa.Column("session_window", sa.String(10), nullable=True))
    if "ck_exam_sessions_window" not in _constraints("exam_sessions"):
        op.create_check_constraint(
            "ck_exam_sessions_window",
            "exam_sessions",
            "session_window IS NULL OR session_window IN ('FN', 'AN', 'EVENING')",
        )
    if "ix_exam_sessions_series" not in _indexes("exam_sessions"):
        op.create_index(
            "ix_exam_sessions_series", "exam_sessions", ["institution_id", "exam_series_id"]
        )
    fks = {fk["name"] for fk in _insp().get_foreign_keys("exam_sessions")}
    if "fk_exam_sessions_series" not in fks:
        op.create_foreign_key(
            "fk_exam_sessions_series",
            "exam_sessions",
            "exam_series",
            ["exam_series_id"],
            ["id"],
            ondelete="SET NULL",
        )
    if "fk_exam_sessions_section" not in fks:
        op.create_foreign_key(
            "fk_exam_sessions_section",
            "exam_sessions",
            "sections",
            ["section_id"],
            ["id"],
            ondelete="SET NULL",
        )

    section_columns = _columns("sections")
    if "batch_id" not in section_columns:
        op.add_column("sections", sa.Column("batch_id", sa.Integer(), nullable=True))
    section_fks = {fk["name"] for fk in _insp().get_foreign_keys("sections")}
    if "fk_sections_batch" not in section_fks:
        op.create_foreign_key(
            "fk_sections_batch",
            "sections",
            "admission_batches",
            ["batch_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    section_fks = {fk["name"] for fk in _insp().get_foreign_keys("sections")}
    if "fk_sections_batch" in section_fks:
        op.drop_constraint("fk_sections_batch", "sections", type_="foreignkey")
    if "batch_id" in _columns("sections"):
        op.drop_column("sections", "batch_id")

    exam_fks = {fk["name"] for fk in _insp().get_foreign_keys("exam_sessions")}
    for name in ("fk_exam_sessions_section", "fk_exam_sessions_series"):
        if name in exam_fks:
            op.drop_constraint(name, "exam_sessions", type_="foreignkey")
    if "ix_exam_sessions_series" in _indexes("exam_sessions"):
        op.drop_index("ix_exam_sessions_series", "exam_sessions")
    if "ck_exam_sessions_window" in _constraints("exam_sessions"):
        op.drop_constraint("ck_exam_sessions_window", "exam_sessions", type_="check")
    for column in ("session_window", "exam_series_id"):
        if column in _columns("exam_sessions"):
            op.drop_column("exam_sessions", column)

    tables = set(_insp().get_table_names())
    if "exam_series" in tables:
        op.drop_table("exam_series")
    if "admission_batches" in tables:
        op.drop_table("admission_batches")

    if "ck_academic_terms_term_scheme" in _constraints("academic_terms"):
        op.drop_constraint("ck_academic_terms_term_scheme", "academic_terms", type_="check")
    if "term_scheme" in _columns("academic_terms"):
        op.drop_column("academic_terms", "term_scheme")
