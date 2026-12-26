"""Medical Record tab (E6) — typed medical entities.

Revision ID: 0103_admission_medical_record
Revises: 0102_admission_additional_info
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0103_admission_medical_record"
down_revision: str | None = "0102_admission_additional_info"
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

    if "student_medical_notes" not in insp.get_table_names():
        op.create_table(
            "student_medical_notes",
            sa.Column("id", sa.String(40), primary_key=True),
            sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True),
            sa.Column("admission_id", sa.String(40), sa.ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("student_id", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        )
        _apply_rls("student_medical_notes")

    if "student_medical_observations" not in insp.get_table_names():
        op.create_table(
            "student_medical_observations",
            sa.Column("id", sa.String(40), primary_key=True),
            sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True),
            sa.Column("admission_id", sa.String(40), sa.ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("student_id", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("observed_on", sa.Date(), nullable=True),
            sa.Column("obs_type", sa.String(80), nullable=True),
            sa.Column("result", sa.String(200), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_student_medical_observations_admission", "student_medical_observations", ["admission_id"])
        _apply_rls("student_medical_observations")

    if "student_illness_records" not in insp.get_table_names():
        op.create_table(
            "student_illness_records",
            sa.Column("id", sa.String(40), primary_key=True),
            sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True),
            sa.Column("admission_id", sa.String(40), sa.ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("student_id", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("recorded_on", sa.Date(), nullable=True),
            sa.Column("recorded_at", sa.Time(), nullable=True),
            sa.Column("reported_by", sa.String(120), nullable=True),
            sa.Column("illness_details", sa.Text(), nullable=True),
            sa.Column("treatment_details", sa.Text(), nullable=True),
            sa.Column("further_details", sa.Text(), nullable=True),
            sa.Column("attachments", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_student_illness_records_admission", "student_illness_records", ["admission_id"])
        _apply_rls("student_illness_records")


def downgrade() -> None:
    for tbl in ("student_illness_records", "student_medical_observations", "student_medical_notes"):
        op.execute(sa.text(f"DROP POLICY IF EXISTS {NEW_POLICY} ON {tbl}"))
        op.drop_table(tbl)