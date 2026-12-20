"""Backfill user_roles for legacy users created before role assignments.

Without an assignment, /me/context cannot find a role definition and therefore
has no role_axis; after retiring the frontend label map those users would land
on the wrong UI axis. Seed one assignment per legacy user, mirroring
system_roles.seed_user_role_assignments().
"""
from sqlalchemy import text

from alembic import op

revision = "qa0114_backfill_user_roles"
down_revision = "qa0113_backfill_role_axis"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(text(
        "SELECT u.id, u.institution_id, u.role, u.department_id "
        "FROM users u WHERE u.role IS NOT NULL AND NOT EXISTS ("
        "SELECT 1 FROM user_roles r WHERE r.user_id=u.id AND r.institution_id=u.institution_id)"
    )).all()
    for uid, institution_id, role, department_id in rows:
        bind.execute(text(
            "INSERT INTO user_roles (id,user_id,institution_id,role_key,scope_type,scope_id,granted_at) "
            "VALUES (:id,:uid,:iid,:role,:stype,:sid,now())"
        ), {
            "id": f"ur_{uid}_{role}"[:40], "uid": uid, "iid": institution_id,
            "role": role, "stype": "department" if department_id else None, "sid": department_id,
        })
    remaining = bind.execute(text(
        "SELECT count(*) FROM users u WHERE u.role IS NOT NULL AND NOT EXISTS ("
        "SELECT 1 FROM user_roles r WHERE r.user_id=u.id AND r.institution_id=u.institution_id)"
    )).scalar()
    if remaining:
        raise RuntimeError(f"{remaining} users still have no role assignment")


def downgrade() -> None:
    # Data backfill only: the rows may have been edited or re-granted since
    # upgrade, and system_roles.seed_user_role_assignments() uses the same
    # `ur_` id prefix. Deleting by prefix would destroy legitimate assignments.
    pass
