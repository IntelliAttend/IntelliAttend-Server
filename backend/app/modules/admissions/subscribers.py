"""Admission event subscribers.

These run when ``admission.committed`` is delivered. Each one is
idempotent, because delivery is at-least-once.

  on_admission_committed  opens the onboarding checklists

Adding a subscriber is one function and one registration. Nobody has to
remember to call it from the enrolment path again.
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.outbox import Outbox
from app.models.domain_event import DomainEventRecord
from app.services.checklist_service import ChecklistService

logger = logging.getLogger(__name__)

# The two onboarding checklists. Item lists are configuration; a school may
# override them by editing the template.
ISSUE_TEMPLATE_CODE = "admission.issue"
COLLECT_TEMPLATE_CODE = "admission.collect"

DEFAULT_ISSUE_ITEMS = [
    {"key": "books", "label": "Books issued", "required": True},
    {"key": "uniform", "label": "Uniform issued", "required": True},
    {"key": "id_card", "label": "ID card issued", "required": True},
    {"key": "bus_pass", "label": "Bus pass", "required": False},
    {"key": "hostel", "label": "Hostel allotment", "required": False},
]

DEFAULT_COLLECT_ITEMS = [
    {"key": "fees", "label": "Fees received", "required": True},
    {"key": "tc", "label": "Transfer certificate", "required": False},
    {"key": "previous_records", "label": "Previous school records", "required": False},
    {"key": "photo", "label": "Photograph", "required": True},
]


async def on_admission_committed(session: AsyncSession, event: DomainEventRecord) -> None:
    """Open the issue and collect checklists for a freshly enrolled student."""
    admission_id = event.aggregate_id
    payload = event.payload or {}

    for code, name, family, items in (
        (ISSUE_TEMPLATE_CODE, "Admission issue checklist", "issue", DEFAULT_ISSUE_ITEMS),
        (COLLECT_TEMPLATE_CODE, "Admission collect checklist", "collect", DEFAULT_COLLECT_ITEMS),
    ):
        # Make sure the template exists before instantiating it.
        await ChecklistService.upsert_template(
            code=code,
            name=name,
            family=family,
            module_code="attendance_core",
            items=items,
            session=session,
        )
        await ChecklistService.open(
            template_code=code,
            subject_type="admission",
            subject_id=admission_id,
            created_by=payload.get("student_id"),
            session=session,
        )

    logger.info(
        "admission %s: onboarding checklists opened (student=%s)",
        admission_id,
        payload.get("student_name"),
    )


def register() -> None:
    """Attach this module's handlers to the EventBus.

    Called explicitly by the application at startup and by tests, so the
    wiring is visible rather than a module-import side effect.
    """
    Outbox.register("admission.committed")(on_admission_committed)
