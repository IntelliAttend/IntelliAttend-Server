"""tenant-scope the core academic chain + transport + media tables

Adds `institution_id` to 28 tables that previously reached a tenant only
through a parent FK (or had no tenant path at all), backfills each row
from its parent, and adds the FK to `institutions` plus an index.

Expand-contract: columns are nullable in this revision. Backfill is
provably total on the consolidated single-tenant database (verified
2026-11-08: zero orphan FKs). The follow-up revision sets NOT NULL after
the creation-site audit (bus auto-provision, board heartbeats and other
device-context writers must stamp first — a NOT NULL today would 500
them). Scoped reads work immediately; NULLs are invisible to a tenant
query, never attributed to another tenant.

Revision ID: 0047_tenant_scope_core
Revises: 0046_institution_modules
"""

import sqlalchemy as sa
from alembic import op

revision = "0047_tenant_scope_core"
down_revision = "0046_institution_modules"
branch_labels = None
depends_on = None

# (table, backfill SQL or None). Order matters: parents before children.
BACKFILL: list[tuple[str, str | None]] = [
    (
        "programs",
        "UPDATE programs SET institution_id = d.institution_id "
        "FROM departments d WHERE programs.department_id = d.id "
        "AND programs.institution_id IS NULL",
    ),
    (
        "sections",
        "UPDATE sections SET institution_id = d.institution_id "
        "FROM programs p JOIN departments d ON p.department_id = d.id "
        "WHERE sections.program_id = p.id AND sections.institution_id IS NULL",
    ),
    ("enrollments", "UPDATE enrollments SET institution_id = u.institution_id FROM users u WHERE enrollments.student_id = u.id AND enrollments.institution_id IS NULL"),
    ("student_profiles", "UPDATE student_profiles SET institution_id = u.institution_id FROM users u WHERE student_profiles.user_id = u.id AND student_profiles.institution_id IS NULL"),
    ("faculty_profiles", "UPDATE faculty_profiles SET institution_id = u.institution_id FROM users u WHERE faculty_profiles.user_id = u.id AND faculty_profiles.institution_id IS NULL"),
    ("faculty_pins", "UPDATE faculty_pins SET institution_id = u.institution_id FROM users u WHERE faculty_pins.faculty_id = u.id AND faculty_pins.institution_id IS NULL"),
    ("attendance_records", "UPDATE attendance_records SET institution_id = s.institution_id FROM attendance_sessions s WHERE attendance_records.session_id = s.id AND attendance_records.institution_id IS NULL"),
    ("attendance_summary", "UPDATE attendance_summary SET institution_id = u.institution_id FROM users u WHERE attendance_summary.student_id = u.id AND attendance_summary.institution_id IS NULL"),
    ("timetable_slots", "UPDATE timetable_slots SET institution_id = u.institution_id FROM users u WHERE timetable_slots.faculty_id = u.id AND timetable_slots.institution_id IS NULL"),
    ("timetable_overrides", "UPDATE timetable_overrides SET institution_id = u.institution_id FROM users u WHERE timetable_overrides.faculty_id = u.id AND timetable_overrides.institution_id IS NULL"),
    ("board_profiles", "UPDATE board_profiles SET institution_id = u.institution_id FROM users u WHERE board_profiles.user_id = u.id AND board_profiles.institution_id IS NULL"),
    ("board_heartbeats", "UPDATE board_heartbeats SET institution_id = u.institution_id FROM users u WHERE board_heartbeats.board_id = u.id AND board_heartbeats.institution_id IS NULL"),
    ("board_drift_logs", "UPDATE board_drift_logs SET institution_id = u.institution_id FROM users u WHERE board_drift_logs.board_id = u.id AND board_drift_logs.institution_id IS NULL"),
    ("board_update_logs", "UPDATE board_update_logs SET institution_id = u.institution_id FROM users u WHERE board_update_logs.board_id = u.id AND board_update_logs.institution_id IS NULL"),
    ("devices", "UPDATE devices SET institution_id = u.institution_id FROM users u WHERE devices.user_id = u.id AND devices.institution_id IS NULL"),
    ("stored_notifications", "UPDATE stored_notifications SET institution_id = u.institution_id FROM users u WHERE stored_notifications.user_id = u.id AND stored_notifications.institution_id IS NULL"),
    ("subject_syllabi", "UPDATE subject_syllabi SET institution_id = r.institution_id FROM regulations r WHERE subject_syllabi.regulation_id = r.id AND subject_syllabi.institution_id IS NULL"),
    ("syllabus_units", "UPDATE syllabus_units SET institution_id = r.institution_id FROM regulations r WHERE syllabus_units.regulation_id = r.id AND syllabus_units.institution_id IS NULL"),
    ("lab_experiments", "UPDATE lab_experiments SET institution_id = r.institution_id FROM regulations r WHERE lab_experiments.regulation_id = r.id AND lab_experiments.institution_id IS NULL"),
    ("subject_textbooks", "UPDATE subject_textbooks SET institution_id = r.institution_id FROM regulations r WHERE subject_textbooks.regulation_id = r.id AND subject_textbooks.institution_id IS NULL"),
    ("course_outcomes", "UPDATE course_outcomes SET institution_id = r.institution_id FROM regulations r WHERE course_outcomes.regulation_id = r.id AND course_outcomes.institution_id IS NULL"),
    ("topic_completions", "UPDATE topic_completions SET institution_id = u.institution_id FROM users u WHERE topic_completions.faculty_id = u.id AND topic_completions.institution_id IS NULL"),
    # Transport: devices have no parent FK. Single-tenant era fallback;
    # multi-tenant pairing must supply institution explicitly (Phase 7).
    (
        "bus_devices",
        "UPDATE bus_devices SET institution_id = (SELECT id FROM institutions ORDER BY id LIMIT 1) "
        "WHERE institution_id IS NULL",
    ),
    ("bus_trips", "UPDATE bus_trips SET institution_id = d.institution_id FROM bus_devices d WHERE bus_trips.device_id = d.id AND bus_trips.institution_id IS NULL"),
    ("bus_boardings", "UPDATE bus_boardings SET institution_id = t.institution_id FROM bus_trips t WHERE bus_boardings.trip_id = t.id AND bus_boardings.institution_id IS NULL"),
    ("bus_tap_events", "UPDATE bus_tap_events SET institution_id = t.institution_id FROM bus_trips t WHERE bus_tap_events.trip_id = t.id AND bus_tap_events.institution_id IS NULL"),
    ("bus_positions", "UPDATE bus_positions SET institution_id = d.institution_id FROM bus_devices d WHERE bus_positions.device_id = d.id AND bus_positions.institution_id IS NULL"),
    # Media sessions: created_by is a bare user id, not an FK.
    ("media_push_sessions", "UPDATE media_push_sessions SET institution_id = u.institution_id FROM users u WHERE media_push_sessions.created_by = u.id AND media_push_sessions.institution_id IS NULL"),
]

# Leftover rows with no derivable tenant fall back to the only institution.
# Runs after the chain; a no-op in the consolidated single-tenant database.
SINGLE_TENANT_TABLES = ["bus_devices", "bus_trips", "bus_boardings", "bus_tap_events", "bus_positions", "media_push_sessions"]


def upgrade() -> None:
    for table, _ in BACKFILL:
        op.add_column(table, sa.Column("institution_id", sa.String(20), nullable=True))
    for table, sql in BACKFILL:
        if sql:
            op.execute(sql)
    # Fallback for rows whose parent could not be resolved (should be none).
    for table in SINGLE_TENANT_TABLES:
        op.execute(
            f"UPDATE {table} SET institution_id = (SELECT id FROM institutions ORDER BY id LIMIT 1) "
            "WHERE institution_id IS NULL"
        )
    for table, _ in BACKFILL:
        op.create_foreign_key(
            f"fk_{table}_institution",
            table,
            "institutions",
            ["institution_id"],
            ["id"],
            ondelete="CASCADE",
        )
        op.create_index(f"ix_{table}_institution", table, ["institution_id"])


def downgrade() -> None:
    for table, _ in BACKFILL:
        op.drop_index(f"ix_{table}_institution", table_name=table)
        op.drop_constraint(f"fk_{table}_institution", table, type_="foreignkey")
        op.drop_column(table, "institution_id")
