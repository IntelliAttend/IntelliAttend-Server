"""OrgUnit -> ScopeNode: remove the duplicate untyped hierarchy.

Revision ID: 0094_scope_nodes
Revises: 0093_campuses

Renames org_units -> scope_nodes and org_assignments -> scope_assignments,
renames org_unit_id -> scope_node_id, and replaces the untyped
resource_type/resource_id pair with typed FK columns (campus, department,
program, section). The authority engine now binds to real entities instead
of a shadow copy of the hierarchy.

"Organization" is SKOOL4U's word for tenant; our tenant remains Institution.
"Org" no longer appears in our identifiers.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0094_scope_nodes"
down_revision: str | None = "0093_campuses"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _insp() -> sa.Inspector:
    return sa.inspect(op.get_bind())


def _tables() -> set[str]:
    return set(_insp().get_table_names())


def _columns(table: str) -> set[str]:
    return {c["name"] for c in _insp().get_columns(table)}


def upgrade() -> None:
    tables = _tables()

    if "org_units" in tables and "scope_nodes" not in tables:
        op.rename_table("org_units", "scope_nodes")
    if "org_assignments" in tables and "scope_assignments" not in tables:
        op.rename_table("org_assignments", "scope_assignments")

    node_cols = _columns("scope_nodes")
    assign_cols = _columns("scope_assignments")
    if "org_unit_id" in assign_cols and "scope_node_id" not in assign_cols:
        op.alter_column("scope_assignments", "org_unit_id", new_column_name="scope_node_id")
    for column, target in (
        ("campus_id", "campuses.id"),
        ("department_id", "departments.id"),
        ("program_id", "programs.id"),
        ("section_id", "sections.id"),
    ):
        if column not in node_cols:
            op.add_column("scope_nodes", sa.Column(column, sa.String(50), nullable=True))
            op.create_index(f"ix_scope_nodes_{column}", "scope_nodes", [column])

    # Data migration: turn each old (resource_type, resource_id) into the
    # matching typed column. Rows with an unknown type are left unlinked and
    # visible in the audit - never silently guessed.
    if "resource_type" in node_cols:
        bind = op.get_bind()
        for resource_type, column in (
            ("campus", "campus_id"),
            ("department", "department_id"),
            ("program", "program_id"),
            ("section", "section_id"),
        ):
            bind.execute(
                sa.text(
                    f"UPDATE scope_nodes SET {column} = resource_id "
                    "WHERE lower(resource_type) = :rt AND resource_id IS NOT NULL"
                ),
                {"rt": resource_type},
            )
        # The legacy pair is removed after the values are carried over.
        op.drop_column("scope_nodes", "resource_type")
        op.drop_column("scope_nodes", "resource_id")

    # RLS policies on the customized tables must follow the renamed tables.
    bind = op.get_bind()
    for table in ("scope_nodes", "scope_assignments"):
        bind.execute(sa.text(f"DROP POLICY IF EXISTS tenant_isolation ON {table}"))
        bind.execute(
            sa.text(
                f"CREATE POLICY tenant_isolation ON {table} FOR ALL "
                "USING ("
                "current_setting('app.current_platform', true) = 'true' "
                "OR institution_id = current_setting('app.current_institution_id', true)"
                ")"
            )
        )
        bind.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))


def downgrade() -> None:
    # Renames are intentionally irreversible without the old resource_type
    # semantics. The forward migration is the only supported direction.
    raise RuntimeError("0094_scope_nodes downgrade is not supported; restore from backup")