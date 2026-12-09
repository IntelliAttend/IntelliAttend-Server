"""the tenant lifecycle vocabulary

``institutions.status`` used to be ``active | suspended | archived`` — three
states for a school that, in reality, has at least seven. A tenant was
created and called ``active`` in the same breath, before it had a
department, a term, a timetable or a single person, and it was
decommissioned by flipping a column with no export, no retention decision
and no record of what was removed.

The vocabulary is now the lifecycle's:

    provisioning   the tenant exists; nothing has been configured yet
    configuring    structure, time and people are being set up
    validating     the readiness gate is being run
    active         live
    suspended      deliberately off; the data is intact
    exiting        offboarding is in progress
    archived       decommissioned; the data is retained per the policy

``active`` is the only state in which a tenant may be used, and
``resolve_tenant_context`` refuses every other one except the three
pre-live states — where the school is still building itself and so must be
able to sign in.

The constraint is owned by the model (SQLite, the test suite) and by
migration 0043 (PostgreSQL, production). Both must agree, so
``tests/architecture/test_sqlite_postgres_constraints.py`` checks them
value by value. This migration moves PostgreSQL onto the new vocabulary.

Existing rows are safe: ``active``, ``suspended`` and ``archived`` are all
still in the new list, so no row has to be rewritten.

Revision ID: 0069_tenant_lifecycle
Revises: 0068_institution_roles
Create Date: 2026-11-16
"""

from alembic import op

revision = "0069_tenant_lifecycle"
down_revision = "0068_institution_roles"
branch_labels = None
depends_on = None

_TABLE = "institutions"
_CONSTRAINT = "ck_institutions_status"

_NEW = (
    "status IN ('provisioning', 'configuring', 'validating', 'active',"
    " 'suspended', 'exiting', 'archived')"
)
_OLD = "status IN ('active', 'suspended', 'archived')"


def upgrade() -> None:
    # Drop whatever the status check currently is, then install the new
    # one. Guarded on the constraint's existence, because 0043 created it
    # under a different name first (`ck_institution_status`, singular) and
    # renamed it; a database that never ran 0043 has no constraint at all.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = '{_CONSTRAINT}'
                AND conrelid = '{_TABLE}'::regclass
            ) THEN
                ALTER TABLE {_TABLE} DROP CONSTRAINT {_CONSTRAINT};
            END IF;
        END $$;
        """
    )
    op.execute(
        f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_CONSTRAINT} CHECK ({_NEW})"
    )


def downgrade() -> None:
    # Back to the old vocabulary. A tenant sitting in one of the new
    # states cannot be represented by it, so refuse rather than corrupt:
    # park those rows in `suspended`, which the old vocabulary does have,
    # and say so loudly.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = '{_CONSTRAINT}'
                AND conrelid = '{_TABLE}'::regclass
            ) THEN
                ALTER TABLE {_TABLE} DROP CONSTRAINT {_CONSTRAINT};
            END IF;

            IF EXISTS (
                SELECT 1 FROM {_TABLE}
                WHERE status NOT IN ('active', 'suspended', 'archived')
            ) THEN
                RAISE EXCEPTION
                    'cannot downgrade: some tenants are in a lifecycle state '
                    'the old vocabulary cannot represent. Move them to '
                    '''suspended'' first.';
            END IF;
        END $$;
        """
    )
    op.execute(
        f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_CONSTRAINT} CHECK ({_OLD})"
    )
