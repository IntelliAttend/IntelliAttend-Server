"""grant the student-lifecycle modules to the tenants that have the academic graph

The admissions, fees and examinations routers used to be gated by
``attendance_core``, which meant a tenant's own module rows for those three
codes changed nothing at all - the codes were inert. They are now gated by
their own module, which is what a module row is supposed to mean.

That change needs the existing tenants brought forward: the backfill in
``0046`` gave ``mrcet`` the ten surfaces the monolith already exposed, and
the three lifecycle modules were not among them because they had no routes
then. They have routes now.

Every tenant with ``attendance_core`` enabled gets all three, because all
three declare ``requires = {attendance_core}`` in the catalogue. A tenant
without the academic graph - a fleet-only customer, say - gets none of
them, and none of the three are reachable for it.

Revision ID: 0067_grant_lifecycle_modules
Revises: 0066_rls_tenant_policies
Create Date: 2026-11-15
"""

import sqlalchemy as sa

from alembic import op

revision = "0067_grant_lifecycle_modules"
down_revision = "0066_rls_tenant_policies"
branch_labels = None
depends_on = None

# The modules the lifecycle routers are now gated by, and the module they
# depend on.
_LIFECYCLE_MODULES = ("admissions", "fees", "examinations")
_REQUIRES_ACADEMIC_GRAPH = "attendance_core"


def upgrade() -> None:
    bind = op.get_bind()
    for module_code in _LIFECYCLE_MODULES:
        bind.execute(
            sa.text(
                """
                INSERT INTO institution_modules
                    (institution_id, module_code, enabled, plan_code, config, activated_at)
                SELECT i.id, :module_code, true, NULL, '{}'::jsonb, now()
                FROM institutions i
                WHERE EXISTS (
                    SELECT 1 FROM institution_modules m
                    WHERE m.institution_id = i.id
                      AND m.module_code = :requires
                      AND m.enabled
                )
                ON CONFLICT (institution_id, module_code) DO NOTHING
                """
            ),
            {"module_code": module_code, "requires": _REQUIRES_ACADEMIC_GRAPH},
        )


def downgrade() -> None:
    """Disable the rows this migration added.

    The rows are disabled rather than deleted, so an institution that had
    bought the module keeps the fact that it did.
    """
    bind = op.get_bind()
    for module_code in _LIFECYCLE_MODULES:
        bind.execute(
            sa.text(
                """
                UPDATE institution_modules m
                SET enabled = false, disabled_at = now()
                WHERE m.module_code = :module_code
                  AND m.plan_code IS NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM institution_modules p
                      WHERE p.institution_id = m.institution_id
                        AND p.module_code = :module_code
                        AND p.plan_code IS NOT NULL
                  )
                """
            ),
            {"module_code": module_code},
        )
