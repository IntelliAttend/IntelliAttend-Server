"""report definitions, column definitions, templates and saved views

The store behind "a report is data, not a page".

  report_definitions   what the report is and which entity it reads
  report_column_defs   the columns - a field, or a formula over the row
  report_templates     how it renders
  report_saved_views   one person's column selection for one scope

Revision ID: 0063_reports
Revises: 0062_progression
Create Date: 2026-11-11
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0063_reports"
down_revision = "0062_progression"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "report_definitions",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        # The code is the platform-wide key. It must be unique: three tables
        # carry a foreign key to it, and PostgreSQL will not accept a
        # foreign key that does not point at a unique column.
        sa.Column("code", sa.String(80), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("module_code", sa.String(40), nullable=False, server_default="admin_console"),
        sa.Column("entity", sa.String(60), nullable=False),
        sa.Column("scope_type", sa.String(20), nullable=False, server_default="institution"),
        sa.Column("scope_id", sa.String(40), nullable=True),
        sa.Column(
            "default_columns",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column(
            "default_filters",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        # The code is what the three child tables point at.
        sa.UniqueConstraint("code", name="uq_report_definitions_code"),
    )
    op.create_index(
        "ix_report_definitions_institution_id", "report_definitions", ["institution_id"]
    )
    op.create_index("ix_report_definitions_code", "report_definitions", ["code"])
    op.create_index(
        "ix_report_definitions_module_code", "report_definitions", ["module_code"]
    )
    op.create_index("ix_report_definitions_scope_id", "report_definitions", ["scope_id"])

    op.create_table(
        "report_column_defs",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("report_code", sa.String(80), nullable=False),
        sa.Column("column_key", sa.String(60), nullable=False),
        sa.Column("label", sa.String(150), nullable=False),
        sa.Column("source_field", sa.String(60), nullable=True),
        sa.Column("formula", sa.Text(), nullable=True),
        sa.Column("data_type", sa.String(20), nullable=False, server_default="string"),
        sa.Column("group_name", sa.String(60), nullable=True),
        sa.Column("width", sa.Integer(), nullable=False, server_default="120"),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_total", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_visible", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["report_code"], ["report_definitions.code"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_report_column_defs_institution_id", "report_column_defs", ["institution_id"]
    )
    op.create_index("ix_report_column_defs_report_code", "report_column_defs", ["report_code"])
    op.create_index("ix_report_column_defs_group_name", "report_column_defs", ["group_name"])
    op.create_index(
        "uq_report_column_defs", "report_column_defs", ["report_code", "column_key"], unique=True
    )

    op.create_table(
        "report_templates",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("report_code", sa.String(80), nullable=False),
        sa.Column("renderer", sa.String(30), nullable=False, server_default="json"),
        sa.Column("template_ref", sa.String(255), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["report_code"], ["report_definitions.code"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_report_templates_institution_id", "report_templates", ["institution_id"]
    )
    op.create_index("ix_report_templates_report_code", "report_templates", ["report_code"])

    op.create_table(
        "report_saved_views",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("report_code", sa.String(80), nullable=False),
        sa.Column("user_id", sa.String(128), nullable=True),
        sa.Column("scope_type", sa.String(20), nullable=False, server_default="institution"),
        sa.Column("scope_id", sa.String(40), nullable=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column(
            "visible_columns",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["report_code"], ["report_definitions.code"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_report_saved_views_institution_id", "report_saved_views", ["institution_id"]
    )
    op.create_index("ix_report_saved_views_report_code", "report_saved_views", ["report_code"])
    op.create_index("ix_report_saved_views_user_id", "report_saved_views", ["user_id"])
    op.create_index(
        "uq_report_saved_views",
        "report_saved_views",
        ["report_code", "user_id", "scope_type", "scope_id", "name"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_report_saved_views", table_name="report_saved_views")
    op.drop_index("ix_report_saved_views_user_id", table_name="report_saved_views")
    op.drop_index("ix_report_saved_views_report_code", table_name="report_saved_views")
    op.drop_index(
        "ix_report_saved_views_institution_id", table_name="report_saved_views"
    )
    op.drop_table("report_saved_views")

    op.drop_index("ix_report_templates_report_code", table_name="report_templates")
    op.drop_index("ix_report_templates_institution_id", table_name="report_templates")
    op.drop_table("report_templates")

    op.drop_index("uq_report_column_defs", table_name="report_column_defs")
    op.drop_index("ix_report_column_defs_group_name", table_name="report_column_defs")
    op.drop_index("ix_report_column_defs_report_code", table_name="report_column_defs")
    op.drop_index(
        "ix_report_column_defs_institution_id", table_name="report_column_defs"
    )
    op.drop_table("report_column_defs")

    op.drop_index("ix_report_definitions_scope_id", table_name="report_definitions")
    op.drop_index("ix_report_definitions_module_code", table_name="report_definitions")
    op.drop_index("ix_report_definitions_code", table_name="report_definitions")
    op.drop_index(
        "ix_report_definitions_institution_id", "report_definitions", ["institution_id"]
    )
    op.drop_table("report_definitions")
