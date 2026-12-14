"""Seed the student-spine workflows.

A workflow is data. This file seeds the definitions and transitions for the
student lifecycle so the first modules can use them without inventing their
own approval endpoints.

Seeded flows
------------
admission.approval   enquiry -> registered -> fee agreed -> approved
                     -> student
fee.refund           requested -> approved -> paid  (or rejected/cancelled)
student.promotion    proposed -> approved -> promoted (or rejected)
student.withdrawal   requested -> approved -> withdrawn (or rejected)
exit.tc              requested -> cleared -> approved -> issued

Every flow has the same shape on purpose: submit -> approve -> terminal,
plus a cancel and a reject. That uniformity is the point - a client renders
one action bar for every approval in the platform.

Run with:
    python -m scripts.seed_workflows
"""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.context import tenant_scope
from app.models.workflow import WorkflowDefinition, WorkflowTransition

logger = logging.getLogger(__name__)

# workflow code -> (module_code, entity, name, initial_state, description)
DEFINITIONS: dict[str, tuple[str, str, str, str, str]] = {
    "admission.approval": (
        "attendance_core",
        "admission",
        "Admission approval",
        "draft",
        "Registers a new student: enquiry, fee agreement, then approval.",
    ),
    "fee.refund": (
        "fees",
        "fee_refund",
        "Fee refund approval",
        "requested",
        "Refunds a collected fee: requested, approved, then paid out.",
    ),
    "student.promotion": (
        "attendance_core",
        "student_promotion",
        "Student promotion",
        "proposed",
        "Promotes a student to the next class/section/session.",
    ),
    "student.withdrawal": (
        "attendance_core",
        "student_withdrawal",
        "Student withdrawal",
        "requested",
        "Withdraws a student from the institution.",
    ),
    "student.transfer": (
        "attendance_core",
        "student_transfer",
        "Mid-course transfer",
        "requested",
        "Moves a student to another section, campus, programme or session.",
    ),
    "exit.tc": (
        "attendance_core",
        "transfer_certificate",
        "Transfer certificate",
        "requested",
        "Issues a transfer certificate after dues and documents are cleared.",
    ),
    "exam.publication": (
        "examinations",
        "exam_cycle",
        "Examination publication",
        "draft",
        "Schedules an exam, approves it, runs it, grades it, then publishes the results.",
    ),
}

# workflow code -> list of (from_state, action, to_state, label, capability, terminal, sla_hours, requires_comment)
TRANSITIONS: dict[str, list[tuple[str, str, str, str, str | None, bool, int | None, bool]]] = {
    "admission.approval": [
        ("draft", "submit", "registered", "Submit enquiry", "admission:submit", False, None, False),
        ("registered", "agree_fee", "fee_selected", "Agree fee structure", "admission:fee", False, None, False),
        ("fee_selected", "approve", "approved", "Approve admission", "admission:approve", False, 48, False),
        ("fee_selected", "reject", "rejected", "Reject", "admission:approve", True, None, True),
        ("registered", "cancel", "cancelled", "Cancel", "admission:submit", True, None, False),
        ("fee_selected", "cancel", "cancelled", "Cancel", "admission:submit", True, None, False),
        ("draft", "cancel", "cancelled", "Cancel", "admission:submit", True, None, False),
        ("approved", "enrol", "student", "Create student record", "admission:enrol", True, None, False),
        ("cancelled", "resume", "draft", "Resume admission", "admission:submit", False, None, False),
    ],
    "fee.refund": [
        ("requested", "approve", "approved", "Approve refund", "refund:approve", False, 24, False),
        ("requested", "reject", "rejected", "Reject", "refund:approve", True, None, True),
        ("approved", "pay", "paid", "Mark paid", "refund:pay", True, None, False),
        ("requested", "cancel", "cancelled", "Cancel", "refund:submit", True, None, False),
        ("approved", "cancel", "cancelled", "Cancel", "refund:submit", True, None, False),
    ],
    "student.promotion": [
        ("proposed", "approve", "approved", "Approve promotion", "promotion:approve", False, 72, False),
        ("proposed", "reject", "rejected", "Reject", "promotion:approve", True, None, True),
        ("approved", "apply", "promoted", "Apply promotion", "promotion:approve", True, None, False),
        ("proposed", "cancel", "cancelled", "Cancel", "promotion:approve", True, None, False),
    ],
    "student.withdrawal": [
        ("requested", "approve", "approved", "Approve withdrawal", "withdrawal:approve", False, 72, False),
        ("requested", "reject", "rejected", "Reject", "withdrawal:approve", True, None, True),
        ("approved", "apply", "withdrawn", "Complete withdrawal", "withdrawal:approve", True, None, False),
        ("requested", "cancel", "cancelled", "Cancel", "withdrawal:approve", True, None, False),
    ],
    "student.transfer": [
        ("requested", "approve", "approved", "Approve transfer", "promotion:approve", False, 72, False),
        ("requested", "reject", "rejected", "Reject", "promotion:approve", True, None, True),
        ("approved", "apply", "transferred", "Apply transfer", "promotion:approve", True, None, False),
        ("requested", "cancel", "cancelled", "Cancel", "promotion:approve", True, None, False),
    ],
    "exit.tc": [
        ("requested", "clear_dues", "cleared", "Clear dues", "tc:clear", False, 72, False),
        ("cleared", "approve", "approved", "Approve TC", "tc:approve", False, 48, False),
        ("approved", "issue", "issued", "Issue TC", "tc:issue", True, None, False),
        ("requested", "reject", "rejected", "Reject", "tc:approve", True, None, True),
        ("cleared", "reject", "rejected", "Reject", "tc:approve", True, None, True),
        ("requested", "cancel", "cancelled", "Cancel", "tc:submit", True, None, False),
    ],
}


async def seed() -> int:
    """Insert or update the workflow definitions and transitions.

    Idempotent: running it twice changes nothing the second time.
    """
    created = 0
    factory = get_session_factory()
    async with factory() as session:
        for code, (module_code, entity, name, initial_state, description) in DEFINITIONS.items():
            definition = (
                await session.execute(
                    select(WorkflowDefinition).where(WorkflowDefinition.id == code)
                )
            ).scalar_one_or_none()
            if definition is None:
                definition = WorkflowDefinition(
                    id=code,
                    module_code=module_code,
                    entity=entity,
                    name=name,
                    description=description,
                    initial_state=initial_state,
                    version=1,
                    is_active=True,
                )
                session.add(definition)
                created += 1
            else:
                definition.module_code = module_code
                definition.entity = entity
                definition.name = name
                definition.description = description
                definition.initial_state = initial_state
                definition.is_active = True

        await session.flush()

        for code, rows in TRANSITIONS.items():
            for order, (from_state, action, to_state, label, capability, terminal, sla, comment) in enumerate(
                rows
            ):
                existing = (
                    await session.execute(
                        select(WorkflowTransition).where(
                            WorkflowTransition.workflow_code == code,
                            WorkflowTransition.from_state == from_state,
                            WorkflowTransition.action == action,
                        )
                    )
                ).scalar_one_or_none()
                if existing is None:
                    session.add(
                        WorkflowTransition(
                            workflow_code=code,
                            from_state=from_state,
                            action=action,
                            to_state=to_state,
                            label=label,
                            required_capability=capability,
                            is_terminal=terminal,
                            sla_hours=sla,
                            requires_comment=comment,
                            order=order,
                        )
                    )
                    created += 1
                else:
                    existing.to_state = to_state
                    existing.label = label
                    existing.required_capability = capability
                    existing.is_terminal = terminal
                    existing.sla_hours = sla
                    existing.requires_comment = comment
                    existing.order = order

        await session.commit()

    logger.info("workflow seed complete: %s rows created or updated", created)
    return created


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    from scripts._seed_support import run, seed_campus

    with tenant_scope(seed_campus()):
        count = run(seed())
    print(f"workflow seed complete: {count} rows created or updated")


if __name__ == "__main__":
    main()
