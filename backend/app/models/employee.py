"""Employee master â€” institution-owned employee lifecycle record.

This is the onboarding/HR master record. It is intentionally separate from the
student admission model but mirrors its workflow shape (draft/enrolled -> invited
-> onboarding -> submitted -> approved/active) and reuses the same security
primitives (WhatsApp OTP, signed onboarding link, audit, tenant scoping).

Hard-delete is not supported by design. Deactivation/revocation is modeled via
status + employment events.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.core.time import utc_now
from app.models.base import Base


def _uuid() -> str:
    return uuid.uuid4().hex


class Employee(Base):
    __tablename__ = "employees"
    __table_args__ = (
        UniqueConstraint("institution_id", "employee_code", name="uq_employees_institution_code"),
        UniqueConstraint("institution_id", "official_email", name="uq_employees_institution_email"),
        UniqueConstraint("institution_id", "mobile_number", name="uq_employees_institution_mobile"),
        # Tenant-bound department: prevents cross-institution department refs
        # at the DB level (foundation-correction migration e2b3c4d5e6f7).
        ForeignKeyConstraint(
            ["institution_id", "department_id"],
            ["departments.institution_id", "departments.id"],
            ondelete="SET NULL (department_id)",
            name="fk_employees_department_tenant",
        ),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="SET NULL"), nullable=False, index=True
    )

    employee_code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    official_email: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    user_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # identity
    first_name: Mapped[str] = mapped_column(String(80), nullable=False)
    middle_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    dob: Mapped[date | None] = mapped_column(Date, nullable=True)
    gender: Mapped[str | None] = mapped_column(String(20), nullable=True)
    blood_group: Mapped[str | None] = mapped_column(String(10), nullable=True)
    marital_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    photo_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # contact
    mobile_number: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    personal_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    address_line1: Mapped[str | None] = mapped_column(String(255), nullable=True)
    address_line2: Mapped[str | None] = mapped_column(String(255), nullable=True)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    state_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    postal_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    country: Mapped[str | None] = mapped_column(String(60), nullable=True)

    # employment / org
    date_of_joining: Mapped[date | None] = mapped_column(Date, nullable=True)
    department_id: Mapped[str | None] = mapped_column(
        String(20), nullable=True, index=True
    )
    designation: Mapped[str | None] = mapped_column(String(100), nullable=True)
    hierarchy: Mapped[str | None] = mapped_column(String(100), nullable=True)
    branch: Mapped[str | None] = mapped_column(String(100), nullable=True)
    branch_group: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reporting_manager_user_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    employment_type: Mapped[str | None] = mapped_column(String(50), nullable=True)  # permanent/contract/etc
    employee_category: Mapped[str | None] = mapped_column(String(50), nullable=True)  # faculty/staff/support
    system_role: Mapped[str | None] = mapped_column(String(30), nullable=True)  # maps to User.role on activation

    # sensitive identifiers (never expose full value in APIs/logs)
    aadhaar_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    aadhaar_hash: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    aadhaar_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)

    # onboarding / verification
    mobile_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    mobile_verified_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="draft", index=True)
    onboarding_status: Mapped[str] = mapped_column(String(30), nullable=False, default="not_invited", index=True)
    onboarding_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    onboarding_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    onboarding_approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # lifecycle
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deactivated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    deactivation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    reactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reactivated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # flexible profile sections (MVP; normalized tables can be added later)
    qualifications: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB().with_variant(JSON, "sqlite"), nullable=True)
    experience: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB().with_variant(JSON, "sqlite"), nullable=True)
    emergency_contacts: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB().with_variant(JSON, "sqlite"), nullable=True)
    skills: Mapped[dict[str, Any] | None] = mapped_column(JSONB().with_variant(JSON, "sqlite"), nullable=True)
    documents: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB().with_variant(JSON, "sqlite"), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # soft-delete marker, never hard-delete via API

    __table_args__ = (
        Index("ix_employees_institution_code", "institution_id", "employee_code", unique=True),
        Index("ix_employees_institution_email", "institution_id", "official_email", unique=True),
        Index("ix_employees_institution_status", "institution_id", "status"),
    )


class EmployeeEmploymentEvent(Base):
    __tablename__ = "employee_employment_events"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(String(20), ForeignKey("institutions.id", ondelete="SET NULL"), nullable=True, index=True)
    employee_id: Mapped[str] = mapped_column(String(40), ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)  # ENROLLED/INVITED/SUBMITTED/APPROVED/DEACTIVATED/REACTIVATED/UPDATED
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    before_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB().with_variant(JSON, "sqlite"), nullable=True)
    after_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB().with_variant(JSON, "sqlite"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class EmployeeOnboardingQuestion(Base):
    """Configurable skills/capabilities question for the public onboarding wizard.

    Institutions own their question set (label/category/type/required);
    answers are stored on employees.skills keyed by `key`.
    """

    __tablename__ = "employee_onboarding_questions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key: Mapped[str] = mapped_column(String(80), nullable=False)
    label: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False, default="general")
    response_type: Mapped[str] = mapped_column(String(20), nullable=False, default="bool")  # bool|text|choice
    options: Mapped[list[Any] | None] = mapped_column(JSONB().with_variant(JSON, "sqlite"), nullable=True)
    required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "key", name="uq_employee_onboarding_questions_institution_key"),
    )


class EmployeeOnboardingInvitation(Base):
    __tablename__ = "employee_onboarding_invitations"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(String(20), ForeignKey("institutions.id", ondelete="SET NULL"), nullable=True, index=True)
    employee_id: Mapped[str] = mapped_column(String(40), ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    phone: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class EmployeeMasterOption(Base):
    """Institution-configurable enrollment dropdown value (masters CRUD).

    Kinds: employment_type | category | designation. Values stored exactly as
    entered by the institution; Enroll/Edit fall back to built-in defaults
    only when an institution has configured none for a kind.
    """

    __tablename__ = "employee_master_options"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(30), nullable=False, index=True)  # employment_type|category|designation
    value: Mapped[str] = mapped_column(String(100), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("institution_id", "kind", "value", name="uq_employee_master_options_institution_kind_value"),
    )


class EmployeeSalaryStructure(Base):
    """Effective-dated salary structure version for one employee (Phase 7 foundation).

    `components` is a free-form numeric map (e.g. {"basic": 50000, "hra": 20000});
    gross is computed, never stored stale. No statutory rates live here.
    """

    __tablename__ = "employee_salary_structures"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True)
    employee_id: Mapped[str] = mapped_column(String(40), ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(10), nullable=False, default="INR")
    components: Mapped[dict[str, Any]] = mapped_column(JSONB().with_variant(JSON, "sqlite"), nullable=False, default=dict)
    # Fixed monthly deductions entered by payroll (professional_tax, fixed TDS,
    # other). Statutory PF/ESI are computed from statutory config, never entered here.
    deductions: Mapped[dict[str, Any]] = mapped_column(JSONB().with_variant(JSON, "sqlite"), nullable=False, default=dict)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    __table_args__ = (
        UniqueConstraint("employee_id", "effective_from", name="uq_employee_salary_structures_employee_effective"),
    )


class EmployeeStatutoryConfig(Base):
    """Effective-dated PF/ESI parameters configured by the institution (Phase 7).

    Rates/ceilings are data, never hardcoded in code. Null fields mean "not
    configured" and no estimate is produced for that head.
    """

    __tablename__ = "employee_statutory_configs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    pf_rate_percent: Mapped[float | None] = mapped_column(Numeric(6, 3), nullable=True)
    pf_employer_rate_percent: Mapped[float | None] = mapped_column(Numeric(6, 3), nullable=True)
    pf_wage_ceiling: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    pf_basis: Mapped[str] = mapped_column(String(20), nullable=False, default="basic")  # basic|basic_da|gross
    esi_wage_ceiling: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    esi_employee_rate_percent: Mapped[float | None] = mapped_column(Numeric(6, 3), nullable=True)
    esi_employer_rate_percent: Mapped[float | None] = mapped_column(Numeric(6, 3), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("institution_id", "effective_from", name="uq_employee_statutory_configs_institution_effective"),
    )

