"""contextual access + scope masters for store and hostel

Revision ID: 0054_access_and_scope_tables
Revises: 0053_institution_clients
Create Date: 2026-11-21

Creates the minimal hostel and stock-location masters, the one-active-role-per-email
assignment table, and activates the two new modules for the local `mrcet` tenant.
"""

import sqlalchemy as sa

from alembic import op

revision = "0054_access_and_scope_tables"
down_revision = "0053_institution_clients"
branch_labels = None
depends_on = None

_NEW_MODULES = ("store_inventory", "hostel_seats")

_RLS_TABLES = ("hostels", "stock_locations", "user_role_assignments")


def _enable_rls(table: str) -> None:
    op.execute(
        f"""
        ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS tenant_isolation ON {table};
        CREATE POLICY tenant_isolation ON {table}
            FOR ALL
            USING (
                current_setting('app.current_user_role', true) = 'super_admin'
                OR institution_id = current_setting('app.current_institution_id', true)
            )
            WITH CHECK (
                current_setting('app.current_user_role', true) = 'super_admin'
                OR institution_id = current_setting('app.current_institution_id', true)
            );
        """
    )


def upgrade() -> None:
    op.create_table(
        "hostels",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("code", sa.String(30), nullable=False),
        sa.Column("hostel_type", sa.String(30), nullable=True),
        sa.Column("campus", sa.String(100), nullable=True),
        sa.Column("address", sa.String(300), nullable=True),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("institution_id", "code", name="uq_hostels_institution_code"),
    )
    op.create_index("ix_hostels_institution", "hostels", ["institution_id"])

    op.create_table(
        "stock_locations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("code", sa.String(30), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("institution_id", "code", name="uq_stock_locations_institution_code"),
    )
    op.create_index("ix_stock_locations_institution", "stock_locations", ["institution_id"])

    op.create_table(
        "user_role_assignments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("persona", sa.String(30), nullable=False),
        sa.Column("hostel_id", sa.String(36), nullable=True),
        sa.Column("stock_location_id", sa.String(36), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("granted_by", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["hostel_id"], ["hostels.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["stock_location_id"], ["stock_locations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["granted_by"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "persona IN ('principal', 'admin', 'hod', 'faculty', 'student', 'registrar', "
            "'accounts', 'exam_cell', 'watchman', 'store_keeper', 'warden')",
            name="ck_user_role_assignments_persona",
        ),
        sa.CheckConstraint(
            "(persona = 'warden' AND hostel_id IS NOT NULL AND stock_location_id IS NULL) OR "
            "(persona = 'store_keeper' AND stock_location_id IS NOT NULL AND hostel_id IS NULL) OR "
            "(persona NOT IN ('warden', 'store_keeper') AND "
            "hostel_id IS NULL AND stock_location_id IS NULL)",
            name="ck_user_role_assignments_scope",
        ),
    )
    op.create_index("ix_user_role_assignments_institution", "user_role_assignments", ["institution_id"])
    op.create_index("ix_user_role_assignments_user", "user_role_assignments", ["user_id"])
    op.create_index(
        "uq_user_role_assignments_active_user",
        "user_role_assignments",
        ["institution_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("is_active = true"),
    )
    op.create_index("ix_user_role_assignments_persona", "user_role_assignments", ["institution_id", "persona"])
    op.create_index("ix_user_role_assignments_hostel", "user_role_assignments", ["hostel_id"])
    op.create_index("ix_user_role_assignments_location", "user_role_assignments", ["stock_location_id"])

    for table in _RLS_TABLES:
        _enable_rls(table)

    bind = op.get_bind()
    for module_code in _NEW_MODULES:
        bind.execute(
            sa.text(
                """
                INSERT INTO institution_modules
                    (institution_id, module_code, enabled, plan_code, config, activated_at)
                SELECT id, :module_code, true, NULL, '{}'::jsonb, now()
                FROM institutions
                WHERE slug = 'mrcet'
                ON CONFLICT (institution_id, module_code) DO NOTHING
                """
            ),
            {"module_code": module_code},
        )


def downgrade() -> None:
    bind = op.get_bind()
    for module_code in _NEW_MODULES:
        bind.execute(
            sa.text(
                "DELETE FROM institution_modules WHERE module_code = :module_code "
                "AND institution_id IN (SELECT id FROM institutions WHERE slug = 'mrcet')"
            ),
            {"module_code": module_code},
        )

    for table in reversed(_RLS_TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")

    for name in (
        "ix_user_role_assignments_location",
        "ix_user_role_assignments_hostel",
        "ix_user_role_assignments_persona",
        "uq_user_role_assignments_active_user",
        "ix_user_role_assignments_user",
        "ix_user_role_assignments_institution",
    ):
        op.drop_index(name, table_name="user_role_assignments")
    op.drop_table("user_role_assignments")

    op.drop_index("ix_stock_locations_institution", table_name="stock_locations")
    op.drop_table("stock_locations")

    op.drop_index("ix_hostels_institution", table_name="hostels")
    op.drop_table("hostels")
