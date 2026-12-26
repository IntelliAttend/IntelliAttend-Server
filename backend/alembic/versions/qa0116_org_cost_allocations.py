"""Phase 2: org_cost_allocations for wing-wise P&L.

Revision ID: qa0116_org_cost_allocations
Revises: qa0115_org_shell

Defensive/idempotent DDL; no existing RLS policy is modified.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "qa0116_org_cost_allocations"
down_revision = "qa0115_org_shell"
branch_labels = None
depends_on = None

RUNTIME_ROLE = "intelliattend_app"
TABLE = "org_cost_allocations"


def _insp():
    return sa.inspect(op.get_bind())


def upgrade() -> None:
    bind = op.get_bind()
    if TABLE not in set(_insp().get_table_names()):
        op.create_table(
            TABLE,
            sa.Column("id", sa.String(64), nullable=False),
            sa.Column("organization_id", sa.String(64), nullable=False),
            sa.Column("source_institution_id", sa.String(64), nullable=False),
            sa.Column("target_institution_id", sa.String(64), nullable=False),
            sa.Column("cost_category", sa.String(64), server_default="all", nullable=False),
            sa.Column("allocation_method", sa.String(32), nullable=False),
            sa.Column("weight_percent", sa.Numeric(6, 2), nullable=True),
            sa.Column("effective_from", sa.Date(), nullable=False),
            sa.Column("effective_to", sa.Date(), nullable=True),
            sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
            sa.Column("notes", sa.String(500), nullable=True),
            sa.Column("created_by", sa.String(128), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["source_institution_id"], ["institutions.id"], ondelete="RESTRICT"),
            sa.ForeignKeyConstraint(["target_institution_id"], ["institutions.id"], ondelete="RESTRICT"),
        )

    existing_constraints = {
        c["name"]
        for getter in (_insp().get_check_constraints, _insp().get_foreign_keys)
        for c in getter(TABLE)
        if c.get("name")
    }
    for name, expr in (
        ("ck_org_cost_allocation_distinct", "source_institution_id <> target_institution_id"),
        ("ck_org_cost_allocation_method", "allocation_method IN ('fixed_percent', 'headcount_proportional', 'equal_split')"),
        ("ck_org_cost_allocation_weight", "weight_percent IS NULL OR (weight_percent > 0 AND weight_percent <= 100)"),
    ):
        if name not in existing_constraints:
            op.execute(f"ALTER TABLE {TABLE} ADD CONSTRAINT {name} CHECK ({expr})")

    for name, cols in (
        ("ix_org_cost_allocations_organization_id", ["organization_id"]),
        ("ix_org_cost_allocations_source_institution_id", ["source_institution_id"]),
        ("ix_org_cost_allocations_target_institution_id", ["target_institution_id"]),
    ):
        if name not in {i["name"] for i in _insp().get_indexes(TABLE) if i.get("name")}:
            op.create_index(name, TABLE, cols)

    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_org_cost_allocation_active_rule "
        f"ON {TABLE} (organization_id, source_institution_id, target_institution_id, cost_category) "
        "WHERE is_active = true"
    )

    role_exists = bind.execute(
        sa.text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": RUNTIME_ROLE}
    ).scalar()
    if role_exists:
        bind.execute(
            sa.text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {TABLE} TO {RUNTIME_ROLE}")
        )


def downgrade() -> None:
    if TABLE in set(_insp().get_table_names()):
        op.drop_table(TABLE)
