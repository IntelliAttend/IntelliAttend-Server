"""F2: make tenant scoping structural.

All tenant-owned tables with no NULL institution_id in the pilot become
NOT NULL. Platform-level audit events keep nullable tenant (global events).
Pending pre-created users may have no tenant until registration binds them,
so users get a CHECK instead of NOT NULL. Globally unique natural keys become
tenant-scoped unique indexes so tenant #2 can reuse email/roll number/user id.

Revision ID: 0110_tenant_scope_hardening
Revises: 0106_fee_hardening
"""

import sqlalchemy as sa

from alembic import op

revision = "0110_tenant_scope_hardening"
down_revision = "0106_fee_hardening"
branch_labels = None
depends_on = None

TENANT_TABLES = ['admission_contacts', 'admissions', 'alumni_records', 'api_keys', 'attendance_records', 'attendance_sessions', 'attendance_summary', 'audit_logs', 'board_configs', 'board_drift_logs', 'board_heartbeats', 'board_profiles', 'board_update_logs', 'bus_boardings', 'bus_devices', 'bus_positions', 'bus_tap_events', 'bus_trips', 'checklist_instances', 'checklist_items', 'checklist_templates', 'course_outcomes', 'courses', 'devices', 'discipline_categories', 'discipline_records', 'discipline_types', 'dnd_registry', 'document_series', 'domain_events', 'enrollments', 'exam_cycles', 'exam_marks', 'exam_registrations', 'exam_seating', 'exam_subjects', 'exam_types', 'exit_clearances', 'exit_documents', 'exit_requests', 'faculty_pins', 'faculty_profiles', 'fee_adjustments', 'fee_agreement_lines', 'fee_agreements', 'fee_firms', 'fee_heads', 'fee_receipts', 'fee_refunds', 'fee_structure_lines', 'fee_structures', 'grade_bands', 'grade_scales', 'lab_experiments', 'leave_requests', 'media_push_sessions', 'notification_audience_members', 'notification_channels', 'notification_deliveries', 'notification_metrics', 'programs', 'report_column_defs', 'report_definitions', 'report_saved_views', 'report_templates', 'rooms', 'sections', 'security_events', 'sms_messages', 'stored_notifications', 'student_additional_info', 'student_addresses', 'student_documents', 'student_family_photos', 'student_guardians', 'student_illness_records', 'student_medical_notes', 'student_medical_observations', 'student_notes', 'student_office_flags', 'student_office_use', 'student_profiles', 'student_promotions', 'student_siblings', 'student_transfers', 'student_withdrawals', 'subject_syllabi', 'subject_textbooks', 'syllabus_units', 'tenant_setup_drafts', 'timetable_overrides', 'timetable_slots', 'topic_completions', 'webhook_deliveries', 'webhook_endpoints', 'whatsapp_group_mappings', 'workflow_instances']


def upgrade() -> None:
    # Fail before writing if any of these tables gained NULLs since inventory.
    for table in TENANT_TABLES:
        op.alter_column(
            table, "institution_id",
            existing_type=sa.String(length=40),
            existing_nullable=True,
            nullable=False,
        )

    # Platform users and pending pre-created users may lack a tenant; active
    # tenant users may not. This is an explicit, inspectable rule.
    op.create_check_constraint(
        "ck_users_tenant_or_pending", "users",
        "institution_id IS NOT NULL OR auth_status = 'pending'",
        existing_nullable=True,
    )

    # Tenant-scoped natural keys. Drop global uniques first. The student
    # profile uniques are constraints backed by indexes, so drop the
    # constraint (not just the index).
    op.drop_index("ix_users_email", table_name="users")
    op.create_index(
        "ix_users_tenant_email", "users",
        ["institution_id", "email"], unique=True,
    )
    op.drop_constraint(
        "student_profiles_roll_number_key", "student_profiles", type_="unique"
    )
    op.create_index(
        "ix_student_profiles_tenant_roll", "student_profiles",
        ["institution_id", "roll_number"], unique=True,
    )
    op.drop_constraint(
        "student_profiles_user_id_key", "student_profiles", type_="unique"
    )
    op.create_index(
        "ix_student_profiles_tenant_user", "student_profiles",
        ["institution_id", "user_id"], unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_student_profiles_tenant_user", table_name="student_profiles")
    op.create_unique_constraint(
        "student_profiles_user_id_key", "student_profiles", ["user_id"]
    )
    op.drop_index("ix_student_profiles_tenant_roll", table_name="student_profiles")
    op.create_unique_constraint(
        "student_profiles_roll_number_key", "student_profiles", ["roll_number"]
    )
    op.drop_index("ix_users_tenant_email", table_name="users")
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    op.drop_constraint("ck_users_tenant_or_pending", "users", type_="check")
    for table in reversed(TENANT_TABLES):
        op.alter_column(
            table, "institution_id",
            existing_type=sa.String(length=40),
            existing_nullable=False,
            nullable=True,
        )
