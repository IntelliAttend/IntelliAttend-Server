"""Merge hostel/store and school-dev migration histories.

Revision ID: qa0093_merge_hostel_store
Revises: qa0064_hostel_attendance_engine, 0092_artifacts
Create Date: 2026-12-03

No schema changes. This revision only merges the two heads created by
combining the local Hostel/Store work with the latest school-dev platform
changes.
"""

from alembic import op  # noqa: F401

revision = "qa0093_merge_hostel_store"
down_revision = ("qa0064_hostel_attendance_engine", "0092_artifacts")
branch_labels = None
depends_on = None


def upgrade() -> None:
    """No-op: both branches' schema changes are represented by their parents."""


def downgrade() -> None:
    """No-op: migration merge cannot be physically reversed."""
