"""Admission Info screen — typed guardians, addresses, contacts (E1–E3).

Revision ID: 0101_admission_info_fields
Revises: 7cae4d0fe920

Adds identity/placement columns to admissions and three typed child tables
(student_guardians, student_addresses, admission_contacts). RLS policy is
applied to the new tables in the same migration.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy import inspect

from alembic import op

revision: str = "0101_admission_info_fields"
down_revision: str | None = "7cae4d0fe920"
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


def _insp() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def _cols(table: str) -> set[str]:
    return {c["name"] for c in _insp().get_columns(table)}


def _table_exists(table: str) -> bool:
    return table in _insp().get_table_names()


def _apply_rls(table: str) -> None:
    bind = op.get_bind()
    bind.execute(sa.text(f"DROP POLICY IF EXISTS {NEW_POLICY} ON {table}"))
    bind.execute(sa.text(POLICY_SQL.format(policy=NEW_POLICY, table=table)))
    bind.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
    bind.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
    bind.execute(sa.text(f"CREATE INDEX IF NOT EXISTS ix_{table}_institution_id ON {table} (institution_id)"))


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    cols = _cols("admissions")

    def add(col: str, column: sa.Column) -> None:
        if col not in cols:
            op.add_column("admissions", column)
            cols.add(col)

    add("admission_date", sa.Column("admission_date", sa.Date(), nullable=True))
    add("branch", sa.Column("branch", sa.String(80), nullable=True))
    add("first_name", sa.Column("first_name", sa.String(80), nullable=True))
    add("middle_name", sa.Column("middle_name", sa.String(80), nullable=True))
    add("last_name", sa.Column("last_name", sa.String(80), nullable=True))
    add("student_mobile", sa.Column("student_mobile", sa.String(20), nullable=True))
    add("student_email", sa.Column("student_email", sa.String(255), nullable=True))
    add("category", sa.Column("category", sa.String(20), nullable=True))
    add("study_session", sa.Column("study_session", sa.String(10), nullable=True))
    add("date_of_joining", sa.Column("date_of_joining", sa.Date(), nullable=True))
    add("performance_contact", sa.Column("performance_contact", sa.String(20), nullable=True))
    add("emergency_contact", sa.Column("emergency_contact", sa.String(20), nullable=True))
    add("contact_emails", sa.Column("contact_emails", sa.Text(), nullable=True))

    op.create_index("ix_admissions_admission_date", "admissions", ["admission_date"], if_not_exists=True)
    op.create_index("ix_admissions_category", "admissions", ["category"], if_not_exists=True)

    # student_guardians
    if not _table_exists("student_guardians"):
        op.create_table(
            "student_guardians",
            sa.Column("id", sa.String(40), primary_key=True),
            sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True),
            sa.Column("admission_id", sa.String(40), sa.ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("student_id", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("relation", sa.String(30), nullable=True),
            sa.Column("name", sa.String(150), nullable=False),
            sa.Column("occupation", sa.String(80), nullable=True),
            sa.Column("qualification", sa.String(120), nullable=True),
            sa.Column("annual_income", sa.Numeric(14, 2), nullable=True),
            sa.Column("mobile_phone", sa.String(20), nullable=True),
            sa.Column("land_phone", sa.String(20), nullable=True),
            sa.Column("email", sa.String(255), nullable=True),
            sa.Column("pancard_no", sa.String(20), nullable=True),
            sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_student_guardians_admission", "student_guardians", ["admission_id"])
        op.create_index("ix_student_guardians_admission_active", "student_guardians", ["admission_id", "deleted_at"])
        _apply_rls("student_guardians")

    # student_addresses
    if not _table_exists("student_addresses"):
        op.create_table(
            "student_addresses",
            sa.Column("id", sa.String(40), primary_key=True),
            sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True),
            sa.Column("admission_id", sa.String(40), sa.ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("student_id", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("kind", sa.String(20), nullable=False),
            sa.Column("house_no", sa.String(50), nullable=True),
            sa.Column("street", sa.String(200), nullable=True),
            sa.Column("city", sa.String(80), nullable=True),
            sa.Column("state_name", sa.String(80), nullable=True),
            sa.Column("country", sa.String(80), nullable=True),
            sa.Column("pincode", sa.String(12), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_student_addresses_admission", "student_addresses", ["admission_id"])
        op.create_index("ix_student_addresses_admission_kind", "student_addresses", ["admission_id", "kind"])
        _apply_rls("student_addresses")

    # admission_contacts
    if not _table_exists("admission_contacts"):
        op.create_table(
            "admission_contacts",
            sa.Column("id", sa.String(40), primary_key=True),
            sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True),
            sa.Column("admission_id", sa.String(40), sa.ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("kind", sa.String(20), nullable=False),
            sa.Column("name", sa.String(150), nullable=True),
            sa.Column("phone", sa.String(20), nullable=True),
            sa.Column("email", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_admission_contacts_admission", "admission_contacts", ["admission_id"])
        _apply_rls("admission_contacts")


def downgrade() -> None:
    for tbl in ("admission_contacts", "student_addresses", "student_guardians"):
        op.drop_index(f"ix_{tbl}_institution_id", table_name=tbl, if_exists=True)
        op.execute(sa.text(f"DROP POLICY IF EXISTS {NEW_POLICY} ON {tbl}"))
        op.drop_table(tbl)

    op.drop_index("ix_admissions_category", table_name="admissions", if_exists=True)
    op.drop_index("ix_admissions_admission_date", table_name="admissions", if_exists=True)
    for col in (
        "contact_emails", "emergency_contact", "performance_contact",
        "date_of_joining", "study_session", "category", "student_email",
        "student_mobile", "last_name", "middle_name", "first_name", "branch",
        "admission_date",
    ):
        op.drop_column("admissions", col)
