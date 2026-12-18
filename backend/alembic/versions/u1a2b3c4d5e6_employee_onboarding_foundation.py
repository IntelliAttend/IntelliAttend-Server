"""employee onboarding foundation

Revision ID: u1a2b3c4d5e6
Revises: t0a1b2c3d4e5
Create Date: 2026-12-16
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "u1a2b3c4d5e6"
down_revision = "t0a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "employees",
        sa.Column("id", sa.String(length=40), primary_key=True),
        sa.Column("institution_id", sa.String(length=20), sa.ForeignKey("institutions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("employee_code", sa.String(length=40), nullable=False),
        sa.Column("official_email", sa.String(length=255), nullable=True),
        sa.Column("user_id", sa.String(length=128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("first_name", sa.String(length=80), nullable=False),
        sa.Column("middle_name", sa.String(length=80), nullable=True),
        sa.Column("last_name", sa.String(length=80), nullable=True),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("dob", sa.Date(), nullable=True),
        sa.Column("gender", sa.String(length=20), nullable=True),
        sa.Column("blood_group", sa.String(length=10), nullable=True),
        sa.Column("marital_status", sa.String(length=30), nullable=True),
        sa.Column("photo_url", sa.String(length=500), nullable=True),
        sa.Column("mobile_number", sa.String(length=20), nullable=False),
        sa.Column("personal_email", sa.String(length=255), nullable=True),
        sa.Column("address_line1", sa.String(length=255), nullable=True),
        sa.Column("address_line2", sa.String(length=255), nullable=True),
        sa.Column("city", sa.String(length=100), nullable=True),
        sa.Column("state_name", sa.String(length=100), nullable=True),
        sa.Column("postal_code", sa.String(length=20), nullable=True),
        sa.Column("country", sa.String(length=60), nullable=True),
        sa.Column("date_of_joining", sa.Date(), nullable=True),
        sa.Column("department_id", sa.String(length=20), sa.ForeignKey("departments.id", ondelete="SET NULL"), nullable=True),
        sa.Column("designation", sa.String(length=100), nullable=True),
        sa.Column("hierarchy", sa.String(length=100), nullable=True),
        sa.Column("branch", sa.String(length=100), nullable=True),
        sa.Column("branch_group", sa.String(length=100), nullable=True),
        sa.Column("reporting_manager_user_id", sa.String(length=128), nullable=True),
        sa.Column("employment_type", sa.String(length=50), nullable=True),
        sa.Column("employee_category", sa.String(length=50), nullable=True),
        sa.Column("system_role", sa.String(length=30), nullable=True),
        sa.Column("aadhaar_last4", sa.String(length=4), nullable=True),
        sa.Column("aadhaar_hash", sa.String(length=128), nullable=True),
        sa.Column("aadhaar_encrypted", sa.Text(), nullable=True),
        sa.Column("mobile_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("mobile_verified_by", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="draft"),
        sa.Column("onboarding_status", sa.String(length=30), nullable=False, server_default="not_invited"),
        sa.Column("onboarding_submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("onboarding_approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("onboarding_approved_by", sa.String(length=128), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deactivated_by", sa.String(length=128), nullable=True),
        sa.Column("deactivation_reason", sa.Text(), nullable=True),
        sa.Column("reactivated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reactivated_by", sa.String(length=128), nullable=True),
        sa.Column("qualifications", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("experience", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("emergency_contacts", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("skills", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("documents", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        sa.Column("updated_by", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_employees_institution_code", "employees", ["institution_id", "employee_code"], unique=True)
    op.create_index("ix_employees_institution_email", "employees", ["institution_id", "official_email"], unique=True)
    op.create_index("ix_employees_institution_status", "employees", ["institution_id", "status"], unique=False)
    op.create_index(op.f("ix_employees_institution_id"), "employees", ["institution_id"], unique=False)
    op.create_index(op.f("ix_employees_user_id"), "employees", ["user_id"], unique=False)
    op.create_index(op.f("ix_employees_department_id"), "employees", ["department_id"], unique=False)
    op.create_index(op.f("ix_employees_mobile_number"), "employees", ["mobile_number"], unique=False)
    op.create_index(op.f("ix_employees_aadhaar_hash"), "employees", ["aadhaar_hash"], unique=False)

    op.create_table(
        "employee_employment_events",
        sa.Column("id", sa.String(length=40), primary_key=True),
        sa.Column("institution_id", sa.String(length=20), sa.ForeignKey("institutions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("employee_id", sa.String(length=40), sa.ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("event_type", sa.String(length=50), nullable=False),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("actor_id", sa.String(length=128), nullable=True),
        sa.Column("before_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index(op.f("ix_employee_employment_events_institution_id"), "employee_employment_events", ["institution_id"], unique=False)
    op.create_index(op.f("ix_employee_employment_events_employee_id"), "employee_employment_events", ["employee_id"], unique=False)

    op.create_table(
        "employee_onboarding_invitations",
        sa.Column("id", sa.String(length=40), primary_key=True),
        sa.Column("institution_id", sa.String(length=20), sa.ForeignKey("institutions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("employee_id", sa.String(length=40), sa.ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("phone", sa.String(length=20), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("token_hash", name="uq_employee_onboarding_invitations_token_hash"),
    )
    op.create_index(op.f("ix_employee_onboarding_invitations_institution_id"), "employee_onboarding_invitations", ["institution_id"], unique=False)
    op.create_index(op.f("ix_employee_onboarding_invitations_employee_id"), "employee_onboarding_invitations", ["employee_id"], unique=False)
    op.create_index(op.f("ix_employee_onboarding_invitations_phone"), "employee_onboarding_invitations", ["phone"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_employee_onboarding_invitations_phone"), table_name="employee_onboarding_invitations")
    op.drop_index(op.f("ix_employee_onboarding_invitations_employee_id"), table_name="employee_onboarding_invitations")
    op.drop_index(op.f("ix_employee_onboarding_invitations_institution_id"), table_name="employee_onboarding_invitations")
    op.drop_table("employee_onboarding_invitations")
    op.drop_index(op.f("ix_employee_employment_events_employee_id"), table_name="employee_employment_events")
    op.drop_index(op.f("ix_employee_employment_events_institution_id"), table_name="employee_employment_events")
    op.drop_table("employee_employment_events")
    op.drop_index(op.f("ix_employees_aadhaar_hash"), table_name="employees")
    op.drop_index(op.f("ix_employees_mobile_number"), table_name="employees")
    op.drop_index(op.f("ix_employees_department_id"), table_name="employees")
    op.drop_index(op.f("ix_employees_user_id"), table_name="employees")
    op.drop_index(op.f("ix_employees_institution_id"), table_name="employees")
    op.drop_index("ix_employees_institution_status", table_name="employees")
    op.drop_index("ix_employees_institution_email", table_name="employees")
    op.drop_index("ix_employees_institution_code", table_name="employees")
    op.drop_table("employees")

