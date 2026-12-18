"""DATABASE-006: scoped uniqueness for fee catalogue tables.

Revision ID: v1b2c3d4e5f6
Revises: u1b2c3d4e5f6
"""

from __future__ import annotations

from alembic import op

revision = "v1b2c3d4e5f6"
down_revision = "u1b2c3d4e5f6"
branch_labels = None
depends_on = None

_CONSTRAINTS = [
    ("uq_fee_firms_tenant_code", "fee_firms", ["institution_id", "code"]),
    ("uq_fee_heads_tenant_code", "fee_heads", ["institution_id", "code"]),
    (
        "uq_fee_structures_tenant_code_version",
        "fee_structures",
        ["institution_id", "code", "version"],
    ),
    (
        "uq_fee_structure_lines_structure_head",
        "fee_structure_lines",
        ["structure_id", "head_id"],
    ),
]


def upgrade() -> None:
    # Name-agnostic: skip if an equivalent unique constraint already exists on
    # the same columns (different deployments use different legacy names).
    for name, table, columns in _CONSTRAINTS:
        cols = ", ".join(f"'{c}'" for c in columns)
        op.execute(
            f"""
            DO $$
            BEGIN
              IF NOT EXISTS (
                SELECT 1 FROM pg_constraint con
                WHERE con.conrelid = '{table}'::regclass
                  AND con.contype = 'u'
                  AND (
                    SELECT array_agg(att.attname ORDER BY x.n)
                    FROM unnest(con.conkey) WITH ORDINALITY AS x(attnum, n)
                    JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = x.attnum
                  ) = ARRAY[{cols}]::name[]
              ) THEN
                ALTER TABLE {table} ADD CONSTRAINT {name}
                  UNIQUE ({', '.join(columns)});
              END IF;
            END $$;
            """
        )


def downgrade() -> None:
    for name, table, _ in reversed(_CONSTRAINTS):
        op.drop_constraint(name, table, type_="unique")
