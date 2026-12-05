"""Additional Info tab (E4) — typed 1:1 extension of an admission.

Revision ID: 0102_admission_additional_info
Revises: 0101_admission_info_fields
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "0102_admission_additional_info"
down_revision: str | None = "0101_admission_info_fields"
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
    if "student_additional_info" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "student_additional_info",
            sa.Column("id", sa.String(40), primary_key=True),
            sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True),
            sa.Column("admission_id", sa.String(40), sa.ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False, unique=True),
            sa.Column("student_id", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("nationality", sa.String(60), nullable=True),
            sa.Column("mother_tongue", sa.String(60), nullable=True),
            sa.Column("religion", sa.String(60), nullable=True),
            sa.Column("caste_category", sa.String(60), nullable=True),
            sa.Column("caste", sa.String(60), nullable=True),
            sa.Column("aadhaar_card_no", sa.String(20), nullable=True),
            sa.Column("pan_ration_card_no", sa.String(20), nullable=True),
            sa.Column("father_aadhaar_no", sa.String(20), nullable=True),
            sa.Column("mother_aadhaar_no", sa.String(20), nullable=True),
            sa.Column("mother_bank_acc_no", sa.String(30), nullable=True),
            sa.Column("bank_name", sa.String(120), nullable=True),
            sa.Column("apaar_id", sa.String(30), nullable=True),
            sa.Column("ifsc_code", sa.String(20), nullable=True),
            sa.Column("bank_branch", sa.String(120), nullable=True),
            sa.Column("primary_admn_no", sa.String(40), nullable=True),
            sa.Column("previous_school_class", sa.String(60), nullable=True),
            sa.Column("place_of_birth", sa.String(120), nullable=True),
            sa.Column("district", sa.String(80), nullable=True),
            sa.Column("taluka", sa.String(80), nullable=True),
            sa.Column("country", sa.String(80), nullable=True),
            sa.Column("house", sa.String(80), nullable=True),
            sa.Column("second_language", sa.String(60), nullable=True),
            sa.Column("third_language", sa.String(60), nullable=True),
            sa.Column("identification_mark_1", sa.String(200), nullable=True),
            sa.Column("identification_mark_2", sa.String(200), nullable=True),
            sa.Column("child_id", sa.String(40), nullable=True),
            sa.Column("pen_no", sa.String(40), nullable=True),
            sa.Column("ncc_no", sa.String(40), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_student_additional_info_admission", "student_additional_info", ["admission_id"])
        _apply_rls("student_additional_info")


def downgrade() -> None:
    op.drop_index("ix_student_additional_info_institution_id", table_name="student_additional_info", if_exists=True)
    op.execute(sa.text(f"DROP POLICY IF EXISTS {NEW_POLICY} ON student_additional_info"))
    op.drop_table("student_additional_info")