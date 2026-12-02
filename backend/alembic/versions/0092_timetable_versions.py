"""Timetable versioning: draft/published/retired versions and entries.

Revision ID: 0092_timetable_versions
Revises: 0091_authority_documents
Create Date: 2026-12-02
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0092_timetable_versions"
down_revision: str | None = "0091_authority_documents"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "timetable_versions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("section_id", sa.String(50), sa.ForeignKey("sections.id", ondelete="CASCADE"), nullable=False),
        sa.Column("term_id", sa.String(64), sa.ForeignKey("academic_terms.id", ondelete="SET NULL"), nullable=True),
        sa.Column("grid_id", sa.String(64), sa.ForeignKey("period_grids.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("version_no", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("effective_from", sa.Date(), nullable=True),
        sa.Column("source_version_id", sa.String(64), sa.ForeignKey("timetable_versions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_by", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("published_by", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_unique_constraint(
        "uq_timetable_versions_section_term_version",
        "timetable_versions",
        ["section_id", "term_id", "version_no"],
    )
    op.create_check_constraint(
        "ck_timetable_versions_status",
        "timetable_versions",
        "status IN ('draft', 'published', 'retired')",
    )
    op.create_index("ix_timetable_versions_section", "timetable_versions", ["section_id", "status"])
    op.create_index("ix_timetable_versions_institution", "timetable_versions", ["institution_id"])

    op.create_table(
        "timetable_entries",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("version_id", sa.String(64), sa.ForeignKey("timetable_versions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("day_of_week", sa.Integer(), nullable=False),
        sa.Column("period_id", sa.Integer(), sa.ForeignKey("periods.id", ondelete="SET NULL"), nullable=True),
        sa.Column("period_number", sa.Integer(), nullable=True),
        sa.Column("entry_kind", sa.String(20), nullable=False, server_default="class"),
        sa.Column("course_code", sa.String(20), sa.ForeignKey("courses.code", ondelete="RESTRICT"), nullable=True),
        sa.Column("syllabus_unit_id", sa.Integer(), sa.ForeignKey("syllabus_units.id", ondelete="SET NULL"), nullable=True),
        sa.Column("exam_series_id", sa.Integer(), sa.ForeignKey("exam_series.id", ondelete="SET NULL"), nullable=True),
        sa.Column("faculty_id", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("room_id", sa.String(50), sa.ForeignKey("rooms.id", ondelete="SET NULL"), nullable=True),
        sa.Column("slot_type", sa.String(30), nullable=False, server_default="regular"),
        sa.Column("is_lab", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_check_constraint(
        "ck_timetable_entries_day",
        "timetable_entries",
        "day_of_week >= 1 AND day_of_week <= 7",
    )
    op.create_check_constraint(
        "ck_timetable_entries_slot_type",
        "timetable_entries",
        "slot_type IN ('regular', 'lab', 'break')",
    )
    op.create_check_constraint(
        "ck_timetable_entries_entry_kind",
        "timetable_entries",
        "entry_kind IN ('class', 'exam', 'event', 'duty')",
    )
    op.create_check_constraint(
        "ck_timetable_entries_payload",
        "timetable_entries",
        "course_code IS NOT NULL OR exam_series_id IS NOT NULL",
    )
    op.create_index("ix_timetable_entries_version", "timetable_entries", ["version_id"])
    op.create_index("ix_timetable_entries_version_day", "timetable_entries", ["version_id", "day_of_week"])


def downgrade() -> None:
    op.drop_index("ix_timetable_entries_version_day", table_name="timetable_entries")
    op.drop_index("ix_timetable_entries_version", table_name="timetable_entries")
    op.drop_table("timetable_entries")
    op.drop_index("ix_timetable_versions_institution", table_name="timetable_versions")
    op.drop_index("ix_timetable_versions_section", table_name="timetable_versions")
    op.drop_constraint("ck_timetable_versions_status", "timetable_versions", type_="check")
    op.drop_constraint("uq_timetable_versions_section_term_version", "timetable_versions", type_="unique")
    op.drop_table("timetable_versions")
