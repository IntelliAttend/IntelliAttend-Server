"""Seed canonical workflow definitions and transitions (reference data).

Workflow definitions are required reference data, not demo seed: every
admission enquiry (including the public online-application portal) starts
an ``admission.approval`` instance, and the fee-refund, promotion,
withdrawal, transfer and exit-TC flows likewise. They were only ever
inserted by ``scripts/seed_workflows.py``, which no deploy path ran —
staging was bootstrapped from the structure-only snapshot and migrated,
so the tables stayed empty and admission creation failed with
``Unknown workflow 'admission.approval'`` (HTTP 500).

This migration upserts the canonical rows (identical to
``scripts/seed_workflows.py`` at this revision) so every upgraded
database is provisioned. Fresh databases stamped at head by
``scripts/bootstrap_empty_db.py`` never replay migrations, so that
script now runs the seed explicitly.

Revision ID: j3d4e5f6a7b8
Revises: i2c3d4e5f6a7
"""

from __future__ import annotations

from uuid import uuid4

import sqlalchemy as sa

from alembic import op

revision = "j3d4e5f6a7b8"
down_revision = "i2c3d4e5f6a7"
branch_labels = None
depends_on = None

# (id, module_code, entity, name, description, initial_state)
DEFINITIONS = [
    ('admission.approval', 'attendance_core', 'admission', 'Admission approval', 'Registers a new student: enquiry, fee agreement, then approval.', 'draft'),
    ('fee.refund', 'fees', 'fee_refund', 'Fee refund approval', 'Refunds a collected fee: requested, approved, then paid out.', 'requested'),
    ('student.promotion', 'attendance_core', 'student_promotion', 'Student promotion', 'Promotes a student to the next class/section/session.', 'proposed'),
    ('student.withdrawal', 'attendance_core', 'student_withdrawal', 'Student withdrawal', 'Withdraws a student from the institution.', 'requested'),
    ('student.transfer', 'attendance_core', 'student_transfer', 'Mid-course transfer', 'Moves a student to another section, campus, programme or session.', 'requested'),
    ('exit.tc', 'attendance_core', 'transfer_certificate', 'Transfer certificate', 'Issues a transfer certificate after dues and documents are cleared.', 'requested'),
    ('exam.publication', 'examinations', 'exam_cycle', 'Examination publication', 'Schedules an exam, approves it, runs it, grades it, then publishes the results.', 'draft'),
]

# (workflow_code, from_state, action, to_state, label, required_capability,
#  is_terminal, sla_hours, order, requires_comment)
TRANSITIONS = [
    ('admission.approval', 'draft', 'submit', 'registered', 'Submit enquiry', 'admission:submit', False, None, 0, False),
    ('admission.approval', 'registered', 'agree_fee', 'fee_selected', 'Agree fee structure', 'admission:fee', False, None, 1, False),
    ('admission.approval', 'fee_selected', 'approve', 'approved', 'Approve admission', 'admission:approve', False, 48, 2, False),
    ('admission.approval', 'fee_selected', 'reject', 'rejected', 'Reject', 'admission:approve', True, None, 3, True),
    ('admission.approval', 'registered', 'cancel', 'cancelled', 'Cancel', 'admission:submit', True, None, 4, False),
    ('admission.approval', 'fee_selected', 'cancel', 'cancelled', 'Cancel', 'admission:submit', True, None, 5, False),
    ('admission.approval', 'draft', 'cancel', 'cancelled', 'Cancel', 'admission:submit', True, None, 6, False),
    ('admission.approval', 'approved', 'enrol', 'student', 'Create student record', 'admission:enrol', True, None, 7, False),
    ('fee.refund', 'requested', 'approve', 'approved', 'Approve refund', 'refund:approve', False, 24, 0, False),
    ('fee.refund', 'requested', 'reject', 'rejected', 'Reject', 'refund:approve', True, None, 1, True),
    ('fee.refund', 'approved', 'pay', 'paid', 'Mark paid', 'refund:pay', True, None, 2, False),
    ('fee.refund', 'requested', 'cancel', 'cancelled', 'Cancel', 'refund:submit', True, None, 3, False),
    ('fee.refund', 'approved', 'cancel', 'cancelled', 'Cancel', 'refund:submit', True, None, 4, False),
    ('student.promotion', 'proposed', 'approve', 'approved', 'Approve promotion', 'promotion:approve', False, 72, 0, False),
    ('student.promotion', 'proposed', 'reject', 'rejected', 'Reject', 'promotion:approve', True, None, 1, True),
    ('student.promotion', 'approved', 'apply', 'promoted', 'Apply promotion', 'promotion:approve', True, None, 2, False),
    ('student.promotion', 'proposed', 'cancel', 'cancelled', 'Cancel', 'promotion:approve', True, None, 3, False),
    ('student.withdrawal', 'requested', 'approve', 'approved', 'Approve withdrawal', 'withdrawal:approve', False, 72, 0, False),
    ('student.withdrawal', 'requested', 'reject', 'rejected', 'Reject', 'withdrawal:approve', True, None, 1, True),
    ('student.withdrawal', 'approved', 'apply', 'withdrawn', 'Complete withdrawal', 'withdrawal:approve', True, None, 2, False),
    ('student.withdrawal', 'requested', 'cancel', 'cancelled', 'Cancel', 'withdrawal:approve', True, None, 3, False),
    ('student.transfer', 'requested', 'approve', 'approved', 'Approve transfer', 'promotion:approve', False, 72, 0, False),
    ('student.transfer', 'requested', 'reject', 'rejected', 'Reject', 'promotion:approve', True, None, 1, True),
    ('student.transfer', 'approved', 'apply', 'transferred', 'Apply transfer', 'promotion:approve', True, None, 2, False),
    ('student.transfer', 'requested', 'cancel', 'cancelled', 'Cancel', 'promotion:approve', True, None, 3, False),
    ('exit.tc', 'requested', 'clear_dues', 'cleared', 'Clear dues', 'tc:clear', False, 72, 0, False),
    ('exit.tc', 'cleared', 'approve', 'approved', 'Approve TC', 'tc:approve', False, 48, 1, False),
    ('exit.tc', 'approved', 'issue', 'issued', 'Issue TC', 'tc:issue', True, None, 2, False),
    ('exit.tc', 'requested', 'reject', 'rejected', 'Reject', 'tc:approve', True, None, 3, True),
    ('exit.tc', 'cleared', 'reject', 'rejected', 'Reject', 'tc:approve', True, None, 4, True),
    ('exit.tc', 'requested', 'cancel', 'cancelled', 'Cancel', 'tc:submit', True, None, 5, False),
]


_DEFINITION_SQL = """
INSERT INTO workflow_definitions
    (id, module_code, entity, name, description, initial_state, version, is_active)
VALUES
    (:id, :module_code, :entity, :name, :description, :initial_state, 1, true)
ON CONFLICT (id) DO UPDATE SET
    module_code = EXCLUDED.module_code,
    entity = EXCLUDED.entity,
    name = EXCLUDED.name,
    description = EXCLUDED.description,
    initial_state = EXCLUDED.initial_state,
    version = 1,
    is_active = true,
    updated_at = now()
"""

_TRANSITION_SQL = """
INSERT INTO workflow_transitions
    (id, workflow_code, from_state, action, to_state, label,
     required_capability, sla_hours, is_terminal, "order", requires_comment)
VALUES
    (:id, :workflow_code, :from_state, :action, :to_state, :label,
     :required_capability, :sla_hours, :is_terminal, :ord, :requires_comment)
ON CONFLICT (workflow_code, from_state, action) DO UPDATE SET
    to_state = EXCLUDED.to_state,
    label = EXCLUDED.label,
    required_capability = EXCLUDED.required_capability,
    sla_hours = EXCLUDED.sla_hours,
    is_terminal = EXCLUDED.is_terminal,
    "order" = EXCLUDED."order",
    requires_comment = EXCLUDED.requires_comment
"""


def upgrade() -> None:
    bind = op.get_bind()
    for code, module_code, entity, name, description, initial_state in DEFINITIONS:
        bind.execute(
            sa.text(_DEFINITION_SQL),
            {
                "id": code,
                "module_code": module_code,
                "entity": entity,
                "name": name,
                "description": description,
                "initial_state": initial_state,
            },
        )
    for (
        workflow_code,
        from_state,
        action,
        to_state,
        label,
        required_capability,
        is_terminal,
        sla_hours,
        order,
        requires_comment,
    ) in TRANSITIONS:
        bind.execute(
            sa.text(_TRANSITION_SQL),
            {
                "id": uuid4().hex,
                "workflow_code": workflow_code,
                "from_state": from_state,
                "action": action,
                "to_state": to_state,
                "label": label,
                "required_capability": required_capability,
                "sla_hours": sla_hours,
                "is_terminal": is_terminal,
                "ord": order,
                "requires_comment": requires_comment,
            },
        )


def downgrade() -> None:
    # Reference data the running code depends on; deleting it would orphan
    # workflow_instances (FK RESTRICT) and re-break admission creation.
    # Intentionally a no-op.
    pass
