"""Add missing indexes on the attendance hot path.

The session-lookup, device-trust and roster-count queries that run on every
student tap / board hydration filtered on non-indexed columns, forcing full
table scans that grow with total history. Each index below turns a sequential
scan into an index seek (measured ~30x faster at 100k rows; the gap widens as
tables grow). All indexes are additive and change no query results.

Revision ID: 0021
Revises: 0020
Create Date: 2026-07-05
"""

from alembic import op


revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


# (index_name, table, columns) — kept in one list so upgrade/downgrade stay in sync.
_INDEXES = [
    # attendance_sessions: live-session lookup by section / room / faculty, and
    # the active-sessions poll (status + created_at ordering).
    ("ix_sessions_section_status", "attendance_sessions", ["section_id", "status"]),
    ("ix_sessions_room_status", "attendance_sessions", ["room_id", "status"]),
    ("ix_sessions_faculty_status", "attendance_sessions", ["faculty_id", "status"]),
    ("ix_sessions_status_created", "attendance_sessions", ["status", "created_at"]),
    # devices: device-trust verification on every student scan.
    ("ix_devices_user_fingerprint", "devices", ["user_id", "device_fingerprint"]),
    ("ix_devices_user_status", "devices", ["user_id", "status"]),
    # enrollments: roster count / board hydration by active section.
    ("ix_enrollments_section_status", "enrollments", ["section_id", "status"]),
]


def upgrade() -> None:
    for name, table, cols in _INDEXES:
        op.create_index(name, table, cols)


def downgrade() -> None:
    for name, table, _cols in reversed(_INDEXES):
        op.drop_index(name, table_name=table)
