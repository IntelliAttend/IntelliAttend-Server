"""Admissions phase 1: resume transition + onboarding attestations.

- ``admission.approval`` gains ``cancelled -> resume -> draft`` so a
  cancelled enquiry can be continued (cancel is no longer terminal).
  Mirrors ``scripts/seed_workflows.py``.
- ``admissions.onboarding_attestations`` JSONB column stamps per-tab
  "none/confirmed" attestations (medical/siblings/notes/family_photos)
  used by onboarding-progress computation.

Revision ID: k5a8d2e7f1b3
Revises: j3d4e5f6a7b8
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "k5a8d2e7f1b3"
down_revision = "j3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE public.admissions "
        "ADD COLUMN IF NOT EXISTS onboarding_attestations jsonb NOT NULL DEFAULT '{}'::jsonb"
    ))
    # Parent definition first: databases that reached j3 via stamp-at-head
    # (fresh bootstrap) may not have run the j3 seed yet.
    op.execute(sa.text(
        """
        INSERT INTO workflow_definitions
            (id, module_code, entity, name, description, initial_state, version, is_active)
        VALUES
            ('admission.approval', 'attendance_core', 'admission', 'Admission approval',
             'Registers a new student: enquiry, fee agreement, then approval.', 'draft', 1, true)
        ON CONFLICT (id) DO NOTHING
        """
    ))
    op.execute(sa.text(
        """
        INSERT INTO workflow_transitions
            (id, workflow_code, from_state, action, to_state, label,
             required_capability, sla_hours, is_terminal, "order", requires_comment)
        VALUES
            (replace(gen_random_uuid()::text, '-', ''), 'admission.approval',
             'cancelled', 'resume', 'draft', 'Resume admission',
             'admission:submit', NULL, false, 8, false)
        ON CONFLICT (workflow_code, from_state, action) DO UPDATE SET
            to_state = EXCLUDED.to_state,
            label = EXCLUDED.label,
            required_capability = EXCLUDED.required_capability,
            sla_hours = EXCLUDED.sla_hours,
            is_terminal = EXCLUDED.is_terminal,
            "order" = EXCLUDED."order",
            requires_comment = EXCLUDED.requires_comment
        """
    ))


def downgrade() -> None:
    op.execute(sa.text(
        "DELETE FROM workflow_transitions "
        "WHERE workflow_code = 'admission.approval' AND from_state = 'cancelled' AND action = 'resume'"
    ))
    op.execute(sa.text(
        "ALTER TABLE public.admissions DROP COLUMN IF EXISTS onboarding_attestations"
    ))
