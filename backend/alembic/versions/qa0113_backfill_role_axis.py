"""Backfill institution_roles.axis for every seeded role.

Institutions own role names and permissions, but the UI axis used to be a
frontend label map. Now that the map is retired, every role row must carry an
explicit axis so its sidebar is resolvable from the database alone.
"""
from sqlalchemy import text

from alembic import op

revision = "qa0113_backfill_role_axis"
down_revision = "qa0112_rls_policies"
branch_labels = None
depends_on = None

AXIS_BY_ROLE_KEY = {
    "super_admin": "infra",
    "principal": "oversight",
    "admin": "academic",
    "hod": "hod",
    "faculty": "faculty",
    "student": "student",
    "board": "board",
    "watchman": "operational",
    "institution_admin": "infra",
}


def upgrade() -> None:
    bind = op.get_bind()
    for role_key, axis in AXIS_BY_ROLE_KEY.items():
        bind.execute(
            text(
                "UPDATE institution_roles SET axis = :axis "
                "WHERE role_key = :role_key AND (axis IS NULL OR axis = '')"
            ),
            {"axis": axis, "role_key": role_key},
        )
    remaining = bind.execute(
        text("SELECT count(*) FROM institution_roles WHERE axis IS NULL OR axis = ''")
    ).scalar()
    if remaining:
        raise RuntimeError(f"{remaining} institution_roles still have no axis")


def downgrade() -> None:
    # Data backfill only: institutions own and may have changed these axes
    # since upgrade. Clearing every axis would destroy that configuration.
    pass

