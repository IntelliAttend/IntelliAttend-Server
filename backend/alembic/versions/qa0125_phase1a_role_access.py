"""Phase 1A: Role & Access Control — schema + data foundation.

Extends ck_users_ck_users_role to allow 'staff', extends user_roles.scope_type
to allow 'hostel' and 'stock_location', creates SECURITY DEFINER function for
cross-tenant firebase_uid counting, and updates existing institution_roles
(admin rank 90, principal rank 80, institution_admin display name).
"""

from __future__ import annotations

from sqlalchemy import text

from alembic import op

revision = "qa0125_phase1a_role_access"
down_revision = "qa0124_admission_canonical_backfill"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1a. Add 'staff' to ck_users_ck_users_role
    op.execute(text("""
        ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_ck_users_role;
        ALTER TABLE users ADD CONSTRAINT ck_users_ck_users_role CHECK (
            role IN ('student','faculty','admin','super_admin','hod','principal','board',
                     'watchman','institution_admin','warden','hostel_admin','kitchen_manager',
                     'store_keeper','accountant','viewer','registrar','accounts','exam_cell',
                     'dean','accounts_admin','accounts_accountant','accounts_manager',
                     'accounts_auditor','accounts_read_only','student_expenses_admin','staff')
        );
    """))

    # 1b. Extend user_roles.scope_type to include 'hostel' and 'stock_location'
    op.execute(text("""
        ALTER TABLE user_roles DROP CONSTRAINT IF EXISTS ck_user_roles_ck_user_roles_scope_type;
        ALTER TABLE user_roles ADD CONSTRAINT ck_user_roles_ck_user_roles_scope_type CHECK (
            scope_type IS NULL OR scope_type IN ('department','section','program','campus','hostel','stock_location')
        );
    """))

    # 1c. SECURITY DEFINER function for cross-tenant firebase_uid count
    op.execute(text("""
        CREATE OR REPLACE FUNCTION count_users_by_firebase_uid(p_uid TEXT)
        RETURNS INTEGER AS $$
            SELECT count(*)::integer FROM users WHERE firebase_uid = p_uid;
        $$ LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp;
        DO $grant$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') THEN
                GRANT EXECUTE ON FUNCTION count_users_by_firebase_uid(TEXT) TO intelliattend_app;
            END IF;
        END
        $grant$;
    """))

    # 1d. Update existing institution_roles: admin rank 90, principal rank 80, institution_admin display name
    op.execute(text("""
        UPDATE institution_roles SET rank = 90 WHERE role_key = 'admin';
        UPDATE institution_roles SET rank = 80 WHERE role_key = 'principal';
        UPDATE institution_roles SET name = 'Board Provisioner' WHERE role_key = 'institution_admin';
    """))

    # 1e. Backfill new permissions for existing admin roles
    op.execute(text("""
        INSERT INTO institution_role_permissions (institution_id, role_key, permission, allowed, updated_by)
        SELECT ir.institution_id, 'admin', p.perm, TRUE, 'migration'
        FROM institution_roles ir
        CROSS JOIN (VALUES ('role:manage'), ('user:manage')) AS p(perm)
        WHERE ir.role_key = 'admin' AND ir.is_active = TRUE
        ON CONFLICT (institution_id, role_key, permission) DO NOTHING;
    """))

    # 1f. Composite indexes for hot-path queries
    op.execute(text("CREATE INDEX IF NOT EXISTS ix_platform_audit_events_institution_created ON platform_audit_events(institution_id, created_at DESC);"))
    op.execute(text("CREATE INDEX IF NOT EXISTS ix_institution_roles_institution_key ON institution_roles(institution_id, role_key);"))
    op.execute(text("CREATE INDEX IF NOT EXISTS ix_user_roles_institution_user ON user_roles(institution_id, user_id);"))


def downgrade() -> None:
    # Reverse 1d
    op.execute(text("""
        UPDATE institution_roles SET rank = 80 WHERE role_key = 'admin';
        UPDATE institution_roles SET rank = 90 WHERE role_key = 'principal';
        UPDATE institution_roles SET name = 'Institution Admin' WHERE role_key = 'institution_admin';
    """))
    # Reverse 1c
    op.execute(text("""
        DROP FUNCTION IF EXISTS count_users_by_firebase_uid(TEXT);
    """))
    # Reverse 1b
    op.execute(text("""
        ALTER TABLE user_roles DROP CONSTRAINT IF EXISTS ck_user_roles_ck_user_roles_scope_type;
        ALTER TABLE user_roles ADD CONSTRAINT ck_user_roles_ck_user_roles_scope_type CHECK (
            scope_type IS NULL OR scope_type IN ('department','section','program','campus')
        );
    """))
    # Reverse 1a
    op.execute(text("""
        ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_ck_users_role;
        ALTER TABLE users ADD CONSTRAINT ck_users_ck_users_role CHECK (
            role IN ('student','faculty','admin','super_admin','hod','principal','board',
                     'watchman','institution_admin','warden','hostel_admin','kitchen_manager',
                     'store_keeper','accountant','viewer','registrar','accounts','exam_cell',
                     'dean','accounts_admin','accounts_accountant','accounts_manager',
                     'accounts_auditor','accounts_read_only','student_expenses_admin')
        );
    """))
