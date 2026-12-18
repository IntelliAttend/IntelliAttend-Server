"""Admissions - the head of the student spine.

One record carries a student from enquiry to enrolment. SKOOL4U splits this
across three record variants (``Admission_Reg``, ``Admission_Reg_MM``,
``Enrollment_Reg``) with per-programme page families; here there is one
record, and the differences between the office-clerk view and the
counsellor view are field groups on the same row.

Field groups
------------
applicant   name, dob, gender, address
guardian    name, relation, phone, email, occupation
academic    previous school, class sought, previous marks
medical     allergies, chronic conditions, medication
office_use  source, campaign, counsellor, remarks, enquiry fee
placement  programme, campus, section, roll number, batch year

The flow is a WorkflowEngine instance (``admission.approval``). This table
mirrors the workflow state in ``state`` so lists can filter without joining,
but the workflow is the authority - the two are kept in step by the service.

Stage 0 -> 3 of the spine: enquiry, admission, fee agreement, onboarding.
"""

from datetime import UTC, date, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class Admission(Base):
    """A student on their way in."""

    __tablename__ = "admissions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )

    # ── numbers ──────────────────────────────────────────────────────
    application_no: Mapped[str] = mapped_column(
        String(40), nullable=False, index=True, comment="Allocated at enquiry."
    )
    admission_no: Mapped[str | None] = mapped_column(
        String(40), nullable=True, index=True, comment="Allocated at enrolment."
    )

    # ── flow ─────────────────────────────────────────────────────────
    workflow_code: Mapped[str] = mapped_column(
        String(80), nullable=False, default="admission.approval", index=True
    )
    workflow_instance_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("workflow_instances.id", ondelete="SET NULL"), nullable=True, index=True
    )
    state: Mapped[str] = mapped_column(
        String(40), nullable=False, default="draft", index=True, comment="Mirror of the workflow state."
    )

    # ── applicant ────────────────────────────────────────────────────
    student_name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    first_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    middle_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    surname: Mapped[str | None] = mapped_column(String(80), nullable=True)
    full_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    house_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # ── admission identity / placement ───────────────────────────────
    admission_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    branch: Mapped[str | None] = mapped_column(String(80), nullable=True)  # education board, e.g. "CBSE"
    category: Mapped[str | None] = mapped_column(String(20), nullable=True)  # DayScholar/Residential/Transport
    study_session: Mapped[str | None] = mapped_column(String(10), nullable=True)  # e.g. "2026-27"
    date_of_joining: Mapped[date | None] = mapped_column(Date, nullable=True)
    student_mobile: Mapped[str | None] = mapped_column(String(20), nullable=True)
    student_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    dob: Mapped[date | None] = mapped_column(Date, nullable=True)
    gender: Mapped[str | None] = mapped_column(String(10), nullable=True)
    blood_group: Mapped[str | None] = mapped_column(String(10), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    city: Mapped[str | None] = mapped_column(String(80), nullable=True)
    state_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    pincode: Mapped[str | None] = mapped_column(String(12), nullable=True)
    photo_url: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # ── guardian ─────────────────────────────────────────────────────
    guardian_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    guardian_relation: Mapped[str | None] = mapped_column(String(30), nullable=True)
    guardian_phone: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    guardian_phone_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
        comment="Stamped when a verified guardian-phone OTP is consumed by this admission.",
    )
    guardian_phone_verified_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    guardian_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    guardian_occupation: Mapped[str | None] = mapped_column(String(80), nullable=True)

    # ── academic (previous education) ────────────────────────────────
    previous_school: Mapped[str | None] = mapped_column(String(200), nullable=True)
    previous_class: Mapped[str | None] = mapped_column(String(60), nullable=True)
    previous_board: Mapped[str | None] = mapped_column(String(80), nullable=True)
    previous_percentage: Mapped[float | None] = mapped_column(Float, nullable=True)
    previous_year: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # ── medical ──────────────────────────────────────────────────────
    allergies: Mapped[str | None] = mapped_column(Text, nullable=True)
    chronic_conditions: Mapped[str | None] = mapped_column(Text, nullable=True)
    medication: Mapped[str | None] = mapped_column(Text, nullable=True)
    medical_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # ── contacts (performance / emergency) ───────────────────────────
    performance_contact: Mapped[str | None] = mapped_column(String(20), nullable=True)
    emergency_contact: Mapped[str | None] = mapped_column(String(20), nullable=True)
    contact_emails: Mapped[str | None] = mapped_column(Text, nullable=True)

    # ── office use ───────────────────────────────────────────────────
    source: Mapped[str | None] = mapped_column(
        String(60), nullable=True, index=True, comment="How the enquiry arrived."
    )
    campaign: Mapped[str | None] = mapped_column(String(80), nullable=True)
    counsellor: Mapped[str | None] = mapped_column(String(128), nullable=True)
    enquiry_fee: Mapped[float | None] = mapped_column(Float, nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # ── placement ────────────────────────────────────────────────────
    programme_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("programs.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    campus_id: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    section_id: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    # Institution-defined class level (Class 10 / Inter I / 1st Year ...) chosen
    # from the program's class_levels. Distinct from the intake batch.
    class_level: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    roll_number: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    batch_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # B1/B5: an enquiry already knows the academic year it belongs to and
    # the intake cohort it will join. Both are real links, not bare values.
    academic_year: Mapped[str | None] = mapped_column(String(7), nullable=True, index=True)
    batch_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("admission_batches.id", ondelete="SET NULL"), nullable=True, index=True
    )
    admission_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    # Reservation/category basis — distinct from admission type and service.
    quota: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    # The actual academic term this application belongs to.
    term_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)

    # ── fee ──────────────────────────────────────────────────────────
    fee_structure_id: Mapped[str | None] = mapped_column(
        String(40), nullable=True, index=True, comment="Fee structure agreed at Stage 2."
    )
    fee_selected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # ── enrolment ────────────────────────────────────────────────────
    student_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True, comment="The enrolled student, once created."
    )
    enrolled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checklist_instance_ids: Mapped[list[str]] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"),
        nullable=False,
        default=list,
        server_default=text("'[]'"),
        comment="Onboarding checklists opened for this admission.",
    )

    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    onboarding_attestations: Mapped[dict[str, Any]] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
        comment="Per-tab 'none/confirmed' attestations for onboarding progress: {tab: {by, at}}.",
    )

    __table_args__ = (
        Index("uq_admissions_application_no", "institution_id", "application_no", unique=True),
        # A campus belongs to the same tenant as the admission. The pair is
        # the FK target so no row can point at another institution's campus.
        ForeignKeyConstraint(
            ["institution_id", "campus_id"],
            ["campuses.institution_id", "campuses.id"],
            name="fk_admissions_campus",
            ondelete="RESTRICT",
        ),
    )
