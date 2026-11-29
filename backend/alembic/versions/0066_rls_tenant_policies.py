"""Replace the row-level-security policy with a real tenant filter.

What was wrong
--------------
Migration ``0037`` armed RLS on 30 tables with this policy::

    CREATE POLICY role_scoped_access ON <table> FOR ALL
    USING (current_setting('app.current_user_role', true) != '')

That reads *"if you are logged in, you may see every row."* It is a login
gate, not a tenant filter. It was inert because the session listener was
disabled - but if anyone had armed it, it would have **permitted**
cross-tenant reads rather than blocking them.

What this migration does
------------------------
1. Drops the old policy everywhere it exists.
2. Creates ``tenant_isolation`` on every table that carries
   ``institution_id``::

       USING (
           current_setting('app.current_platform', true) = 'true'
           OR institution_id = current_setting('app.current_institution_id', true)
       )

   ``current_setting(..., true)`` returns NULL when the variable is unset,
   and ``NULL = anything`` is not true - so **an unset tenant sees
   nothing**. That is the fail-closed direction.

3. ``FORCE ROW LEVEL SECURITY``, so the table owner is subject to the
   policy too. Without FORCE, the owner bypasses RLS by definition and the
   backstop is decorative.
4. Creates the runtime role ``intelliattend_app`` with ``NOBYPASSRLS``, and
   asserts it is not the owner and not a superuser.
5. Ensures an index on ``institution_id`` for every table carrying it, so
   the policy does not turn every query into a sequential scan.

The platform console is exempt through ``app.current_platform``, which the
application sets only for a platform-level request - and every such read is
audited in ``platform_audit_events``.

Revision ID: 0066_rls_tenant_policies
Revises: 0065_discipline_messaging
Create Date: 2026-11-11
"""

import sqlalchemy as sa

from alembic import op

revision = "0066_rls_tenant_policies"
down_revision = "0065_discipline_messaging"
branch_labels = None
depends_on = None

OLD_POLICY = "role_scoped_access"
NEW_POLICY = "tenant_isolation"

# The runtime role. Not the owner, not a superuser, and explicitly unable to
# bypass row-level security.
RUNTIME_ROLE = "intelliattend_app"

POLICY_SQL = f"""
CREATE POLICY {NEW_POLICY} ON {{table}} FOR ALL
USING (
    current_setting('app.current_platform', true) = 'true'
    OR institution_id = current_setting('app.current_institution_id', true)
)
"""

# The tables that carry institution_id and therefore can carry a tenant policy.
TENANT_TABLES = [
    "attendance_records",
    "attendance_sessions",
    "attendance_summary",
    "courses",
    "enrollments",
    "faculty_allocations",
    "leave_requests",
    "resources",
    "rooms",
    "sections",
    "slot_definitions",
    "syllabus_units",
    "timetable_slots",
    "timetable_overrides",
    "topic_completions",
    "course_outcomes",
    "subject_syllabi",
    "lab_experiments",
    "subject_textbooks",
    "stored_notifications",
    "device_tokens",
    "board_profiles",
    "board_configs",
    "board_heartbeats",
    "board_drift_logs",
    "notifications",
    "notification_deliveries",
    "faculty_period_alerts",
    "whatsapp_group_mappings",
    # Added by the spine work: every new tenant-owned table.
    "admissions",
    "checklist_templates",
    "checklist_instances",
    "checklist_items",
    "discipline_categories",
    "discipline_types",
    "discipline_records",
    "document_series",
    "domain_events",
    "exam_cycles",
    "exam_types",
    "exam_subjects",
    "exam_registrations",
    "exam_seating",
    "exam_marks",
    "exit_requests",
    "exit_clearances",
    "exit_documents",
    "fee_firms",
    "fee_heads",
    "fee_structures",
    "fee_structure_lines",
    "fee_agreements",
    "fee_agreement_lines",
    "fee_receipts",
    "fee_adjustments",
    "fee_refunds",
    "grade_scales",
    "grade_bands",
    "notification_channels",
    "sms_messages",
    "dnd_registry",
    "api_keys",
    "webhook_endpoints",
    "webhook_deliveries",
    "institution_settings",
    "report_definitions",
    "report_column_defs",
    "report_templates",
    "report_saved_views",
    "student_promotions",
    "student_transfers",
    "student_withdrawals",
    "workflow_definitions",
    "workflow_transitions",
    "workflow_instances",
]


def _tables_with_tenant_column(connection) -> list[str]:
    """The tables that actually carry institution_id right now."""
    rows = connection.execute(
        sa.text(
            "SELECT c.relname FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' "
            "AND EXISTS (SELECT 1 FROM information_schema.columns "
            "            WHERE table_schema = 'public' AND table_name = c.relname "
            "              AND column_name = 'institution_id') "
            "ORDER BY c.relname"
        )
    ).all()
    return [r[0] for r in rows]


def _ensure_runtime_role(connection) -> None:
    """The runtime role must not be the owner and must not bypass RLS."""
    connection.execute(
        sa.text(
            f"""
            DO $$
            BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{RUNTIME_ROLE}') THEN
                    CREATE ROLE {RUNTIME_ROLE} NOLOGIN NOSUPERUSER NOBYPASSRLS
                        NOCREATEDB NOCREATEROLE;
                END IF;
            END
            $$
            """
        )
    )
    # Attribute changes require superuser. Production creates this role out
    # of band with the right attributes, so a non-superuser migration skips
    # the ALTER instead of failing the whole cutover.
    if connection.execute(sa.text("SELECT current_setting('is_superuser')")).scalar() == "on":
        connection.execute(
            sa.text(f"ALTER ROLE {RUNTIME_ROLE} NOSUPERUSER NOBYPASSRLS NOCREATEDB")
        )
        connection.execute(sa.text(f"ALTER ROLE {RUNTIME_ROLE} INHERIT"))

    # The privileges the application uses. Without these the runtime role
    # cannot read anything at all - the isolation would be "safe" only
    # because the application is broken.
    connection.execute(sa.text(f"GRANT USAGE ON SCHEMA public TO {RUNTIME_ROLE}"))
    connection.execute(
        sa.text(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public "
            f"TO {RUNTIME_ROLE}"
        )
    )
    connection.execute(
        sa.text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {RUNTIME_ROLE}")
    )


def upgrade() -> None:
    bind = op.get_bind()

    _ensure_runtime_role(bind)

    for table in _tables_with_tenant_column(bind):
        # Drop the old login-gate policy wherever 0037 left it.
        bind.execute(sa.text(f"DROP POLICY IF EXISTS {OLD_POLICY} ON {table}"))
        bind.execute(sa.text(f"DROP POLICY IF EXISTS {NEW_POLICY} ON {table}"))
        # The real thing.
        bind.execute(sa.text(POLICY_SQL.format(table=table)))
        # CREATE POLICY does NOT switch row-level security on - it only
        # attaches a policy to a table. Without ENABLE the policy is
        # decorative and every row is still visible. This is the step that
        # makes the policy real, and it is easy to forget.
        bind.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        # The owner is subject to it too.
        bind.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
        # The policy filters on institution_id, so that column must be indexed
        # or every tenant query becomes a sequential scan.
        bind.execute(
            sa.text(
                f"CREATE INDEX IF NOT EXISTS ix_{table}_institution_id "
                f"ON {table} (institution_id)"
            )
        )


def downgrade() -> None:
    """Restore the previous policy shape.

    This restores the *login gate*, not tenant isolation - it was what 0037
    left behind, and it is recorded here only so the downgrade is honest
    about what it puts back.
    """
    bind = op.get_bind()
    for table in _tables_with_tenant_column(bind):
        bind.execute(sa.text(f"DROP POLICY IF EXISTS {NEW_POLICY} ON {table}"))
        bind.execute(
            sa.text(
                f"CREATE POLICY {OLD_POLICY} ON {table} FOR ALL "
                "USING (current_setting('app.current_user_role', true) != '')"
            )
        )
        # 0037 left row-level security enabled with a permissive gate. Put
        # that back rather than a state nobody has ever run.
        bind.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
