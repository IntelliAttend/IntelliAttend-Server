"""Fee event subscribers.

``admission.committed`` -> apply the agreed fee structure to the new student.

This is the cascade SKOOL4U does by hand. There, an admission save fires
``Insert_FeeStructure_For_Template_To_Student`` from three separate
completion handlers - one per save button - so a fourth entry point would
silently skip the fee. Here it is one subscriber: any way of admitting a
student produces the same fee agreement, because the enrolment publishes one
event and this is the only thing listening for it.

The subscriber is idempotent. If the fee agreement already exists for the
student, it does nothing - a replayed event must not create a second
agreement.
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.outbox import Outbox
from app.models.domain_event import DomainEventRecord
from app.models.fee import FeeAgreement
from app.services.fee_service import FeeError, FeeService

logger = logging.getLogger(__name__)


async def apply_fee_structure(session: AsyncSession, event: DomainEventRecord) -> None:
    """Apply the agreed fee structure to a freshly enrolled student."""
    payload = event.payload or {}
    student_id = payload.get("student_id")
    structure_code = payload.get("fee_structure_id")
    admission_id = payload.get("admission_id")

    if not student_id or not structure_code:
        logger.debug("admission %s has no fee structure to apply; skipping", admission_id)
        return

    from app.core.tenancy.context import (
        TenantContext,
        clear_tenant_context,
        get_tenant_context,
        set_tenant_context,
    )
    from app.models.admission import Admission

    previous_ctx = get_tenant_context()
    adm = None
    try:
        if admission_id:
            adm = (
                await session.execute(select(Admission).where(Admission.id == admission_id))
            ).scalar_one_or_none()
            if adm is not None and adm.institution_id:
                set_tenant_context(
                    TenantContext(tenant_id=adm.institution_id, user_id="system", role="admin")
                )

        # Idempotent: replayed event must not create a second agreement for the same admission/year.
        existing_stmt = select(FeeAgreement.id).where(
            FeeAgreement.student_id == student_id,
            FeeAgreement.status == "active",
        )
        if admission_id:
            existing_stmt = existing_stmt.where(FeeAgreement.admission_id == admission_id)
        existing = (await session.execute(existing_stmt)).scalars().first()
        if existing is not None:
            logger.info(
                "student %s already has fee agreement %s for admission %s; nothing to do",
                student_id,
                existing,
                admission_id,
            )
            return

        academic_year = getattr(adm, "academic_year", None) if adm is not None else None
        try:
            result = await FeeService.apply_structure(
                student_id=student_id,
                structure_code=structure_code,
                admission_id=admission_id,
                academic_year=academic_year,
                session=session,
            )
        except FeeError as exc:
            # Duplicate/missing structure must not undo the admission.
            logger.warning("fee agreement not created for %s: %s", student_id, exc)
            return

        logger.info(
            "fee structure %s applied to student %s (agreed %s)",
            structure_code,
            student_id,
            result["agreed_total"],
        )
    finally:
        if previous_ctx is None:
            clear_tenant_context()
        else:
            set_tenant_context(previous_ctx)


def register() -> None:
    """Attach this module's handlers to the Outbox.

    Called explicitly by the application at startup and by tests, so the
    wiring is visible rather than a module-import side effect.
    """
    Outbox.register("admission.committed")(apply_fee_structure)
