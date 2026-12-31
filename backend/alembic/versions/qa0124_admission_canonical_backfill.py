"""Backfill legacy admission flat/JSON data into canonical child tables.

Hydrates student_guardians (Father + Mother), student_addresses and
student_additional_info from ``admissions`` flat columns and
``onboarding_attestations.source_record`` where canonical rows do not yet
exist, then recomputes flat mirrors from those canonical rows. Idempotent.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from alembic import op
from app.services.admission_backfill import backfill_legacy_admissions

revision = "qa0124_admission_canonical_backfill"
down_revision = "qa0123_section_color"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Fresh bootstrap snapshots predate the canonical admission columns; the
    # ORM backfill expects them. Skip on schemas without the canonical layout.
    from sqlalchemy import inspect

    cols = {c["name"] for c in inspect(op.get_bind()).get_columns("admissions")}
    if "class_level" not in cols:
        return
    with Session(op.get_bind()) as session:
        backfill_legacy_admissions(session)
        session.commit()


def downgrade() -> None:
    # Data-only backfill: canonical rows are retained on rollback because
    # deleting them would destroy data hydrated from legacy columns.
    pass
