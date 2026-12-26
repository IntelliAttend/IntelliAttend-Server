"""F2 Step 2: give tenant-owned child tables an explicit tenant discriminator.

These tables previously reached a tenant only through a parent FK. A future
query that forgot the join would bypass isolation. Adding institution_id and
applying the same RLS policy makes the boundary structural.

Revision ID: 0113_child_table_tenant_scope
Revises: 0112_financial_immutability
"""

import sqlalchemy as sa

from alembic import op

revision = "0113_child_table_tenant_scope"
down_revision = "0112_financial_immutability"
branch_labels = None
depends_on = None

BACKFILL = {
    "attendance_audit":
        "UPDATE attendance_audit t SET institution_id = p.institution_id "
        "FROM attendance_records p WHERE p.id = t.attendance_record_id",
    "attendance_decisions":
        "UPDATE attendance_decisions t SET institution_id = p.institution_id "
        "FROM attendance_records p WHERE p.id = t.attendance_record_id",
    "enrollment_import_queue":
        "UPDATE enrollment_import_queue t SET institution_id = p.institution_id "
        "FROM users p WHERE p.email = t.student_id; "
        "UPDATE enrollment_import_queue t SET institution_id = d.institution_id "
        "FROM institution_domains d "
        "WHERE t.institution_id IS NULL AND split_part(t.student_id, '@', 2) = d.domain",
    "periods":
        "UPDATE periods t SET institution_id = p.institution_id "
        "FROM period_grids p WHERE p.id = t.grid_id",
    "room_spaces":
        "UPDATE room_spaces t SET institution_id = p.institution_id "
        "FROM rooms p WHERE p.id = t.room_id",
    "session_attendees":
        "UPDATE session_attendees t SET institution_id = p.institution_id "
        "FROM attendance_sessions p WHERE p.id = t.session_id",
    "student_topic_bookmarks":
        "UPDATE student_topic_bookmarks t SET institution_id = u.institution_id "
        "FROM users u WHERE u.id = t.student_id; "
        "UPDATE student_topic_bookmarks t SET institution_id = u.institution_id "
        "FROM users u WHERE t.institution_id IS NULL AND u.email = t.student_id",
    "syllabus_topics":
        "UPDATE syllabus_topics t SET institution_id = p.institution_id "
        "FROM syllabus_units p WHERE p.id = t.syllabus_unit_id",
}


def upgrade() -> None:
    bind = op.get_bind()
    # FORCE RLS on users/institution_domains is already armed by earlier
    # revisions; backfilling child rows needs the full parent set. Scoped to
    # this migration transaction only.
    bind.execute(sa.text("SET LOCAL app.current_platform = 'true'"))
    for table, sql in BACKFILL.items():
        op.add_column(
            table,
            sa.Column("institution_id", sa.String(length=20), nullable=True),
        )
        bind.execute(sa.text(sql))
        nulls = bind.execute(
            sa.text(f"SELECT 1 FROM {table} WHERE institution_id IS NULL LIMIT 1")
        ).first()
        if nulls is not None:
            raise RuntimeError(
                f"{table} has rows with no resolvable institution_id; backfill before retry"
            )
        op.alter_column(
            table, "institution_id",
            existing_type=sa.String(length=20),
            nullable=False,
        )
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table} FOR ALL
            USING (
                current_setting('app.current_platform', true) = 'true'
                OR institution_id = current_setting('app.current_institution_id', true)
            )
            """
        )
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE INDEX IF NOT EXISTS ix_{table}_institution_id ON {table} (institution_id)"
        )


def downgrade() -> None:
    for table in BACKFILL:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
        op.execute(f"DROP INDEX IF EXISTS ix_{table}_institution_id")
        op.drop_column(table, "institution_id")
