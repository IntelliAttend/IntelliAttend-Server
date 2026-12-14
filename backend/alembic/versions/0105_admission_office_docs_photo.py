"""Office Use (E8), Documents (E9), Family Photo (D1) tables.

Revision ID: 0105_admission_office_docs_photo
Revises: 0104_admission_sibling_notes
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0105_admission_office_docs_photo"
down_revision: str | None = "0104_admission_sibling_notes"
branch_labels = None
depends_on = None

NEW_POLICY = "tenant_isolation"
POLICY_SQL = """
CREATE POLICY {policy} ON {table} FOR ALL
USING (
    current_setting('app.current_platform', true) = 'true'
    OR institution_id = current_setting('app.current_institution_id', true)
)
"""


def _apply_rls(table: str) -> None:
    bind = op.get_bind()
    bind.execute(sa.text(f"DROP POLICY IF EXISTS {NEW_POLICY} ON {table}"))
    bind.execute(sa.text(POLICY_SQL.format(policy=NEW_POLICY, table=table)))
    bind.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
    bind.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
    bind.execute(sa.text(f"CREATE INDEX IF NOT EXISTS ix_{table}_institution_id ON {table} (institution_id)"))


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if "student_office_use" not in insp.get_table_names():
        op.create_table(
            "student_office_use",
            sa.Column("id", sa.String(40), primary_key=True),
            sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True),
            sa.Column("admission_id", sa.String(40), sa.ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("student_id", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("admission_status", sa.String(40), nullable=True),
            sa.Column("hostel_allotted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("transport_allotted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("bus_route", sa.String(120), nullable=True),
            sa.Column("stage", sa.String(80), nullable=True),
            sa.Column("special_care", sa.Text(), nullable=True),
            sa.Column("declaration", sa.Text(), nullable=True),
            sa.Column("special_observations", sa.Text(), nullable=True),
            sa.Column("special_instructions", sa.Text(), nullable=True),
            sa.Column("fee_adjustments", sa.Text(), nullable=True),
            sa.Column("remarks", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_student_office_use_admission_id", "student_office_use", ["admission_id"], unique=True)
        _apply_rls("student_office_use")

    if "student_office_flags" not in insp.get_table_names():
        op.create_table(
            "student_office_flags",
            sa.Column("id", sa.String(40), primary_key=True),
            sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True),
            sa.Column("admission_id", sa.String(40), sa.ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("student_id", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("particular", sa.String(200), nullable=True),
            sa.Column("kind", sa.String(20), nullable=False, server_default="approval"),
            sa.Column("approved", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("approval_date", sa.Date(), nullable=True),
            sa.Column("issued_date", sa.Date(), nullable=True),
            sa.Column("collected", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("collected_date", sa.Date(), nullable=True),
            sa.Column("remarks", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        )
        _apply_rls("student_office_flags")

    if "student_documents" not in insp.get_table_names():
        op.create_table(
            "student_documents",
            sa.Column("id", sa.String(40), primary_key=True),
            sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True),
            sa.Column("admission_id", sa.String(40), sa.ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("student_id", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("received_on", sa.Date(), nullable=True),
            sa.Column("document_title", sa.String(80), nullable=True),
            sa.Column("doc_type", sa.String(80), nullable=True),
            sa.Column("received_by", sa.String(128), nullable=True),
            sa.Column("doc_location", sa.String(120), nullable=True),
            sa.Column("collected_by", sa.String(128), nullable=True),
            sa.Column("remarks", sa.Text(), nullable=True),
            sa.Column("attachment_key", sa.String(500), nullable=True),
            sa.Column("attachment_name", sa.String(255), nullable=True),
            sa.Column("size_bytes", sa.Integer(), nullable=True),
            sa.Column("returned_on", sa.Date(), nullable=True),
            sa.Column("returned_by", sa.String(128), nullable=True),
            sa.Column("signature_thumb_taken", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        )
        _apply_rls("student_documents")

    if "student_family_photos" not in insp.get_table_names():
        op.create_table(
            "student_family_photos",
            sa.Column("id", sa.String(40), primary_key=True),
            sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True),
            sa.Column("admission_id", sa.String(40), sa.ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("student_id", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("attachment_key", sa.String(500), nullable=True),
            sa.Column("attachment_name", sa.String(255), nullable=True),
            sa.Column("content_type", sa.String(100), nullable=True),
            sa.Column("size_bytes", sa.Integer(), nullable=True),
            sa.Column("sha256", sa.String(64), nullable=True),
            sa.Column("caption", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        )
        _apply_rls("student_family_photos")


def downgrade() -> None:
    for tbl in ("student_family_photos", "student_documents", "student_office_flags", "student_office_use"):
        op.execute(sa.text(f"DROP POLICY IF EXISTS {NEW_POLICY} ON {tbl}"))
        op.drop_table(tbl)
