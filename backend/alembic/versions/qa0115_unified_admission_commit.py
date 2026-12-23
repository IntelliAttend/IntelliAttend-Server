"""Add the atomic admission commit transition (draft -> student).

Unified intake creates the admission and the student in one transaction,
with pending guardian details collected later through the parent link.
"""
import sqlalchemy as sa
from alembic import op

revision = "qa0115_unified_admission_commit"
down_revision = "qa0114_backfill_user_roles"
branch_labels = None
depends_on = None

_UPSERT_DEFINITION = sa.text("""
INSERT INTO workflow_definitions
    (id, module_code, entity, name, description, initial_state, version, is_active)
VALUES
    ('admission.approval', 'attendance_core', 'admission', 'Admission approval',
     'Registers a new student: enquiry, fee agreement, then approval.', 'draft', 1, true)
ON CONFLICT (id) DO NOTHING
""")

_UPSERT = sa.text("""
INSERT INTO workflow_transitions
    (id, workflow_code, from_state, action, to_state, label,
     required_capability, sla_hours, is_terminal, "order", requires_comment)
VALUES
    (:id, 'admission.approval', 'draft', 'commit', 'student',
     'Create admission and student', 'admission:enrol', NULL, true, 8, false)
ON CONFLICT (workflow_code, from_state, action) DO UPDATE SET
    to_state = EXCLUDED.to_state,
    label = EXCLUDED.label,
    required_capability = EXCLUDED.required_capability,
    sla_hours = EXCLUDED.sla_hours,
    is_terminal = EXCLUDED.is_terminal,
    "order" = EXCLUDED."order",
    requires_comment = EXCLUDED.requires_comment
""")


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(_UPSERT_DEFINITION)
    bind.execute(_UPSERT, {"id": "admission.approval:draft:commit:student"})


def downgrade() -> None:
    op.get_bind().execute(sa.text(
        "DELETE FROM workflow_transitions "
        "WHERE workflow_code='admission.approval' AND from_state='draft' AND action='commit'"
    ))
