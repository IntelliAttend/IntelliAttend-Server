"""Sibling tab (E7) + Notes tab (E10a) — typed child tables.

Revision ID: 0104_admission_sibling_notes
Revises: 0103_admission_medical_record
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0104_admission_sibling_notes"
down_revision: str | None = "0103_admission_medical_record"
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

    if "student_siblings" not in insp.get_table_names():
        op.create_table(
            "student_siblings",
            sa.Column("id", sa.String(40), primary_key=True),
            sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True),
            sa.Column("admission_id", sa.String(40), sa.ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("student_id", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("name", sa.String(150), nullable=False),
            sa.Column("relation", sa.String(60), nullable=True),
            sa.Column("course_studying", sa.String(120), nullable=True),
            sa.Column("institution", sa.String(200), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        )
        _apply_rls("student_siblings")

    if "student_notes" not in insp.get_table_names():
        op.create_table(
            "student_notes",
            sa.Column("id", sa.String(40), primary_key=True),
            sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True),
            sa.Column("admission_id", sa.String(40), sa.ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("student_id", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("note_text", sa.Text(), nullable=False),
            sa.Column("recorded_by", sa.String(128), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        )
        _apply_rls("student_notes")


def downgrade() -> None:
    for tbl in ("student_notes", "student_siblings"):
        op.execute(sa.text(f"DROP POLICY IF EXISTS {NEW_POLICY} ON {tbl}"))
        op.drop_table(tbl)