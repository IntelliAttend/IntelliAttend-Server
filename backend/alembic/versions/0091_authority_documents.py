"""Authority documents and clash-ready publication state.

Revision ID: 0091_authority_documents
Revises: 0090_domain_context

Records official notices as versioned source documents and links exam series
to the notice they came from. Publication is gated by validation, so a bad
notice never silently overwrites published timeline truth.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0091_authority_documents"
down_revision: str | None = "0090_domain_context"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _insp() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def _columns(table: str) -> set[str]:
    return {column["name"] for column in _insp().get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {index["name"] for index in _insp().get_indexes(table)}


def upgrade() -> None:
    if "authority_documents" not in set(_insp().get_table_names()):
        op.create_table(
            "authority_documents",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("institution_id", sa.String(20), nullable=False),
            sa.Column(
                "document_type", sa.String(30), nullable=False, server_default="other"
            ),
            sa.Column("title", sa.String(160), nullable=False),
            sa.Column(
                "source_channel", sa.String(20), nullable=False, server_default="manual"
            ),
            sa.Column("source_ref", sa.String(255), nullable=True),
            sa.Column("file_hash", sa.String(64), nullable=True),
            sa.Column("file_path", sa.String(255), nullable=True),
            sa.Column("declared_on", sa.Date(), nullable=False),
            sa.Column("published_on", sa.Date(), nullable=True),
            sa.Column("effective_from", sa.Date(), nullable=True),
            sa.Column("effective_to", sa.Date(), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="received"),
            sa.Column("version_no", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("supersedes_id", sa.Integer(), nullable=True),
            sa.Column(
                "payload", sa.JSON(), nullable=False, server_default=sa.text("'{}'")
            ),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("declared_by", sa.String(128), nullable=True),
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
            sa.ForeignKeyConstraint(
                ["supersedes_id"], ["authority_documents.id"], ondelete="SET NULL"
            ),
            sa.ForeignKeyConstraint(["declared_by"], ["users.id"], ondelete="SET NULL"),
            sa.UniqueConstraint(
                "institution_id", "file_hash", name="uq_authority_documents_source_hash"
            ),
            sa.UniqueConstraint(
                "institution_id", "document_type", "title", "version_no",
                name="uq_authority_documents_title_version",
            ),
            sa.CheckConstraint(
                "document_type IN ('holiday', 'exam_series', 'timetable', 'substitute',"
                " 'event', 'fee_schedule', 'result', 'other')",
                name="ck_authority_documents_type",
            ),
            sa.CheckConstraint(
                "status IN ('received', 'validated', 'published', 'superseded', 'rejected')",
                name="ck_authority_documents_status",
            ),
            sa.CheckConstraint(
                "source_channel IN ('whatsapp', 'email', 'portal', 'manual', 'pdf')",
                name="ck_authority_documents_channel",
            ),
            sa.CheckConstraint(
                "effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from",
                name="ck_authority_documents_bounds",
            ),
        )
    for name, columns in (
        ("ix_authority_documents_tenant_type", ["institution_id", "document_type"]),
        ("ix_authority_documents_status", ["institution_id", "status"]),
        ("ix_authority_documents_supersedes", ["supersedes_id"]),
    ):
        if name not in _indexes("authority_documents"):
            op.create_index(name, "authority_documents", columns)

    if "source_document_id" not in _columns("exam_series"):
        op.add_column(
            "exam_series",
            sa.Column("source_document_id", sa.Integer(), nullable=True),
        )
    fks = {fk["name"] for fk in _insp().get_foreign_keys("exam_series")}
    if "fk_exam_series_source_document" not in fks:
        op.create_foreign_key(
            "fk_exam_series_source_document",
            "exam_series",
            "authority_documents",
            ["source_document_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    fks = {fk["name"] for fk in _insp().get_foreign_keys("exam_series")}
    if "fk_exam_series_source_document" in fks:
        op.drop_constraint("fk_exam_series_source_document", "exam_series", type_="foreignkey")
    if "source_document_id" in _columns("exam_series"):
        op.drop_column("exam_series", "source_document_id")
    if "authority_documents" in set(_insp().get_table_names()):
        op.drop_table("authority_documents")
