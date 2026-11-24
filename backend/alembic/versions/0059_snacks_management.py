"""Add configurable meal sessions and snacks management.

Revision ID: 0059_snacks_management
Revises: 0058_kitchen_inventory
Create Date: 2026-11-24

Snacks are additional meal sessions in the existing kitchen domain. This
migration adds the tenant-configurable session catalogue, widens the existing
meal-type checks to the six supported sessions, and extends existing tables
(menus, recipes, hostel_members, kitchen_issues) instead of creating a second
inventory or recipe system. All historical rows keep their original values.
"""

import sqlalchemy as sa

from alembic import op

revision = "0059_snacks_management"
down_revision = "0058_kitchen_inventory"
branch_labels = None
depends_on = None

SESSIONS = (
    ("BREAKFAST", "Breakfast", 1, False, False),
    ("MORNING_SNACK", "Morning Snacks", 2, True, True),
    ("LUNCH", "Lunch", 3, False, False),
    ("EVENING_SNACK", "Evening Snacks", 4, True, True),
    ("DINNER", "Dinner", 5, False, False),
    ("SPECIAL_SNACK", "Special Snacks", 6, True, True),
)
SNACK_CODES = tuple(row[0] for row in SESSIONS if row[3])
MEAL_TABLES = (
    "daily_meal_counts",
    "menus",
    "meal_plans",
    "kitchen_consumption",
    "kitchen_wastage",
)
OLD_MEAL_CHECK = "meal_type IN ('BREAKFAST', 'LUNCH', 'DINNER')"
NEW_MEAL_CHECK = (
    "meal_type IN ('BREAKFAST', 'MORNING_SNACK', 'LUNCH', 'EVENING_SNACK', "
    "'DINNER', 'SPECIAL_SNACK')"
)


def _drop_meal_type_checks(table: str) -> None:
    """Drop whatever constraint name PostgreSQL actually assigned."""
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            f"SELECT conname FROM pg_constraint "
            f"WHERE conrelid = '{table}'::regclass AND contype = 'c' "
            f"AND pg_get_constraintdef(oid) LIKE '%meal_type%'"
        )
    ).fetchall()
    for row in rows:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {row[0]}")


def _restore_meal_check(table: str, expression: str) -> None:
    op.create_check_constraint(
        f"ck_{table}_meal_type",
        table,
        sa.text(expression),
    )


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
        "meal_sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("code", sa.String(20), nullable=False),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("is_snack", sa.Boolean(), nullable=False),
        sa.Column("allow_multiple_items", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("institution_id", "code", name="uq_meal_sessions_scope_code"),
        sa.CheckConstraint(
            "code IN ('BREAKFAST', 'MORNING_SNACK', 'LUNCH', 'EVENING_SNACK', "
            "'DINNER', 'SPECIAL_SNACK')",
            name="ck_meal_sessions_code",
        ),
        sa.CheckConstraint("sort_order >= 0", name="ck_meal_sessions_sort_order"),
    )
    op.create_index("ix_meal_sessions_institution_id", "meal_sessions", ["institution_id"])
    _enable_rls("meal_sessions")

    values = ", ".join(
        "('{}', '{}', {}, {}, {})".format(
            code,
            label.replace("'", "''"),
            order,
            "true" if is_snack else "false",
            "true" if multiple else "false",
        )
        for code, label, order, is_snack, multiple in SESSIONS
    )
    now = "CURRENT_TIMESTAMP"
    op.execute(
        sa.text(
            f"""
            INSERT INTO meal_sessions
                (id, institution_id, code, label, sort_order, is_snack,
                 allow_multiple_items, is_active, created_at, updated_at)
            SELECT md5(i.id || ':' || v.code)::text, i.id, v.code, v.label,
                   v.sort_order, v.is_snack, v.multiple, true, {now}, {now}
            FROM institutions i
            CROSS JOIN (VALUES {values}) AS v(code, label, sort_order, is_snack, multiple)
            ON CONFLICT (institution_id, code) DO NOTHING
            """
        )
    )

    # Per-member eligibility stays local to the existing hostel_members row.
    for column in ("morning_snack_enabled", "evening_snack_enabled", "special_snack_enabled"):
        op.add_column(
            "hostel_members",
            sa.Column(column, sa.Boolean(), nullable=False, server_default=sa.true()),
        )

    # Dated menus complement the existing weekly templates; history is the
    # existing menus table, so no duplicate menu store is introduced.
    op.add_column(
        "menus",
        sa.Column("schedule_type", sa.String(10), nullable=False, server_default="WEEKLY"),
    )
    op.add_column("menus", sa.Column("menu_date", sa.Date(), nullable=True))
    op.create_index("ix_menus_menu_date", "menus", ["menu_date"])
    _drop_meal_type_checks("menus")
    _restore_meal_check("menus", NEW_MEAL_CHECK)
    op.create_check_constraint(
        "ck_menus_schedule_type",
        "menus",
        sa.text("schedule_type IN ('WEEKLY', 'DATED')"),
    )

    op.add_column("recipes", sa.Column("instructions", sa.Text(), nullable=True))

    # Issues can now be tagged with the session they were prepared for.
    op.add_column("kitchen_issues", sa.Column("meal_type", sa.String(20), nullable=True))
    op.create_index("ix_kitchen_issues_meal_type", "kitchen_issues", ["meal_type"])
    op.create_check_constraint(
        "ck_kitchen_issues_meal_type",
        "kitchen_issues",
        sa.text(OLD_MEAL_CHECK.replace("meal_type IN", "meal_type IS NULL OR meal_type IN")),
    )

    for table in MEAL_TABLES:
        if table == "menus":
            continue  # already replaced above
        _drop_meal_type_checks(table)
        _restore_meal_check(table, NEW_MEAL_CHECK)


def downgrade() -> None:
    conn = op.get_bind()
    snack_literals = ", ".join(f"'{code}'" for code in SNACK_CODES)
    for table in MEAL_TABLES:
        count = conn.execute(
            sa.text(
                f"SELECT count(*) FROM {table} WHERE meal_type IN ({snack_literals})"
            )
        ).scalar_one()
        if count:
            raise RuntimeError(
                f"Cannot downgrade: {table} has {count} snack rows. "
                "Archive or delete snack history first."
            )
    issues = conn.execute(
        sa.text(f"SELECT count(*) FROM kitchen_issues WHERE meal_type IN ({snack_literals})")
    ).scalar_one()
    if issues:
        raise RuntimeError("Cannot downgrade: kitchen_issues has snack rows.")

    for table in MEAL_TABLES:
        _drop_meal_type_checks(table)
        _restore_meal_check(table, OLD_MEAL_CHECK)

    op.drop_constraint("ck_menus_schedule_type", "menus", type_="check")
    op.drop_index("ix_menus_menu_date", table_name="menus")
    op.drop_column("menus", "menu_date")
    op.drop_column("menus", "schedule_type")

    op.drop_constraint("ck_kitchen_issues_meal_type", "kitchen_issues", type_="check")
    op.drop_index("ix_kitchen_issues_meal_type", table_name="kitchen_issues")
    op.drop_column("kitchen_issues", "meal_type")
    op.drop_column("recipes", "instructions")
    for column in ("morning_snack_enabled", "evening_snack_enabled", "special_snack_enabled"):
        op.drop_column("hostel_members", column)

    op.execute("DROP POLICY IF EXISTS tenant_isolation ON meal_sessions")
    op.drop_index("ix_meal_sessions_institution_id", table_name="meal_sessions")
    op.drop_table("meal_sessions")
