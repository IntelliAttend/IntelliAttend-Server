"""hostel seat inventory schema

Revision ID: qa0055_hostel_seat_inventory
Revises: qa0054_access_and_scope_tables
Create Date: 2026-11-21

Creates blocks, floors, room categories, rooms, seats, allocations, allocation
history and dated seat reservations/blocks. Every table is tenant-owned and
RLS-protected. Active allocations are unique per seat and per student.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0055_hostel_seat_inventory"
down_revision = "qa0054_access_and_scope_tables"
branch_labels = None
depends_on = None

_NEW_TABLES = (
    "hostel_blocks",
    "hostel_floors",
    "room_categories",
    "hostel_rooms",
    "hostel_seats",
    "hostel_allocations",
    "hostel_allocation_history",
    "hostel_seat_blocks",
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


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    ]


def upgrade() -> None:
    op.create_table(
        "hostel_blocks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("hostel_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("code", sa.String(30), nullable=False),
        sa.Column("number_of_floors", sa.Integer(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        *_timestamps(),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["hostel_id"], ["hostels.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("institution_id", "hostel_id", "code", name="uq_hostel_blocks_scope_code"),
    )
    op.create_index("ix_hostel_blocks_institution", "hostel_blocks", ["institution_id"])
    op.create_index("ix_hostel_blocks_hostel", "hostel_blocks", ["hostel_id"])

    op.create_table(
        "hostel_floors",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("hostel_id", sa.String(36), nullable=False),
        sa.Column("block_id", sa.String(36), nullable=False),
        sa.Column("floor_number", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(50), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        *_timestamps(),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["hostel_id"], ["hostels.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["block_id"], ["hostel_blocks.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "institution_id", "hostel_id", "block_id", "floor_number",
            name="uq_hostel_floors_scope_number",
        ),
        sa.CheckConstraint("floor_number > 0", name="ck_hostel_floors_floor_number"),
    )
    op.create_index("ix_hostel_floors_institution", "hostel_floors", ["institution_id"])
    op.create_index("ix_hostel_floors_hostel", "hostel_floors", ["hostel_id"])
    op.create_index("ix_hostel_floors_block", "hostel_floors", ["block_id"])

    op.create_table(
        "room_categories",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("hostel_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("code", sa.String(30), nullable=False),
        sa.Column("capacity_per_room", sa.Integer(), nullable=True),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        *_timestamps(),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["hostel_id"], ["hostels.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("institution_id", "hostel_id", "code", name="uq_room_categories_scope_code"),
        sa.CheckConstraint(
            "capacity_per_room IS NULL OR capacity_per_room > 0",
            name="ck_room_categories_capacity",
        ),
    )
    op.create_index("ix_room_categories_institution", "room_categories", ["institution_id"])
    op.create_index("ix_room_categories_hostel", "room_categories", ["hostel_id"])

    op.create_table(
        "hostel_rooms",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("hostel_id", sa.String(36), nullable=False),
        sa.Column("block_id", sa.String(36), nullable=False),
        sa.Column("floor_id", sa.String(36), nullable=False),
        sa.Column("category_id", sa.String(36), nullable=False),
        sa.Column("room_number", sa.String(30), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        *_timestamps(),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["hostel_id"], ["hostels.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["block_id"], ["hostel_blocks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["floor_id"], ["hostel_floors.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["category_id"], ["room_categories.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint(
            "institution_id", "hostel_id", "floor_id", "room_number",
            name="uq_hostel_rooms_scope_number",
        ),
        sa.CheckConstraint("capacity > 0", name="ck_hostel_rooms_capacity"),
    )
    op.create_index("ix_hostel_rooms_institution", "hostel_rooms", ["institution_id"])
    op.create_index("ix_hostel_rooms_hostel", "hostel_rooms", ["hostel_id"])
    op.create_index("ix_hostel_rooms_block", "hostel_rooms", ["block_id"])
    op.create_index("ix_hostel_rooms_floor", "hostel_rooms", ["floor_id"])
    op.create_index("ix_hostel_rooms_category", "hostel_rooms", ["category_id"])

    op.create_table(
        "hostel_seats",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("hostel_id", sa.String(36), nullable=False),
        sa.Column("room_id", sa.String(36), nullable=False),
        sa.Column("seat_code", sa.String(30), nullable=False),
        sa.Column("seat_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'AVAILABLE'")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        *_timestamps(),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["hostel_id"], ["hostels.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["room_id"], ["hostel_rooms.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("institution_id", "room_id", "seat_code", name="uq_hostel_seats_room_code"),
        sa.UniqueConstraint("institution_id", "room_id", "seat_number", name="uq_hostel_seats_room_number"),
        sa.CheckConstraint(
            "status IN ('AVAILABLE', 'OCCUPIED', 'RESERVED', 'BLOCKED')",
            name="ck_hostel_seats_status",
        ),
        sa.CheckConstraint("seat_number > 0", name="ck_hostel_seats_number"),
    )
    op.create_index("ix_hostel_seats_institution", "hostel_seats", ["institution_id"])
    op.create_index("ix_hostel_seats_hostel", "hostel_seats", ["hostel_id"])
    op.create_index("ix_hostel_seats_room", "hostel_seats", ["room_id"])
    op.create_index(
        "ix_hostel_seats_scope_status", "hostel_seats", ["institution_id", "hostel_id", "status"]
    )

    op.create_table(
        "hostel_allocations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("hostel_id", sa.String(36), nullable=False),
        sa.Column("seat_id", sa.String(36), nullable=False),
        sa.Column("student_id", sa.String(128), nullable=False),
        sa.Column("allocated_from", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("allocated_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'ACTIVE'")),
        sa.Column("allocated_by", sa.String(128), nullable=True),
        sa.Column("released_by", sa.String(128), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["hostel_id"], ["hostels.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["seat_id"], ["hostel_seats.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["student_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["allocated_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["released_by"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'RELEASED', 'TRANSFERRED')",
            name="ck_hostel_allocations_status",
        ),
    )
    op.create_index("ix_hostel_allocations_institution", "hostel_allocations", ["institution_id"])
    op.create_index("ix_hostel_allocations_hostel", "hostel_allocations", ["hostel_id"])
    op.create_index("ix_hostel_allocations_seat", "hostel_allocations", ["seat_id"])
    op.create_index("ix_hostel_allocations_student", "hostel_allocations", ["student_id"])
    op.create_index(
        "ix_hostel_allocations_scope_status", "hostel_allocations", ["institution_id", "hostel_id", "status"]
    )
    op.create_index(
        "uq_hostel_allocations_active_seat", "hostel_allocations", ["seat_id"], unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_index(
        "uq_hostel_allocations_active_student", "hostel_allocations", ["institution_id", "student_id"],
        unique=True, postgresql_where=sa.text("status = 'ACTIVE'"),
    )

    op.create_table(
        "hostel_allocation_history",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("hostel_id", sa.String(36), nullable=False),
        sa.Column("seat_id", sa.String(36), nullable=False),
        sa.Column("student_id", sa.String(128), nullable=False),
        sa.Column("action", sa.String(30), nullable=False),
        sa.Column("from_status", sa.String(20), nullable=True),
        sa.Column("to_status", sa.String(20), nullable=True),
        sa.Column("from_seat_id", sa.String(36), nullable=True),
        sa.Column("to_seat_id", sa.String(36), nullable=True),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("actor_id", sa.String(128), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["hostel_id"], ["hostels.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["seat_id"], ["hostel_seats.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["student_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["from_seat_id"], ["hostel_seats.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["to_seat_id"], ["hostel_seats.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "action IN ('ALLOCATED', 'RELEASED', 'TRANSFERRED_IN', 'TRANSFERRED_OUT', "
            "'RESERVED', 'RESERVATION_EXPIRED', 'BLOCKED', 'UNBLOCKED')",
            name="ck_hostel_allocation_history_action",
        ),
    )
    op.create_index("ix_hostel_allocation_history_institution", "hostel_allocation_history", ["institution_id"])
    op.create_index("ix_hostel_allocation_history_hostel", "hostel_allocation_history", ["hostel_id"])
    op.create_index("ix_hostel_allocation_history_seat", "hostel_allocation_history", ["seat_id"])
    op.create_index("ix_hostel_allocation_history_student", "hostel_allocation_history", ["student_id"])
    op.create_index(
        "ix_hostel_allocation_history_scope_action",
        "hostel_allocation_history",
        ["institution_id", "hostel_id", "action"],
    )

    op.create_table(
        "hostel_seat_blocks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("hostel_id", sa.String(36), nullable=False),
        sa.Column("seat_id", sa.String(36), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("student_id", sa.String(128), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("hold_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'ACTIVE'")),
        sa.Column("released_by", sa.String(128), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["hostel_id"], ["hostels.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["seat_id"], ["hostel_seats.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["student_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["released_by"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint("kind IN ('RESERVATION', 'BLOCK')", name="ck_hostel_seat_blocks_kind"),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'RELEASED', 'EXPIRED')",
            name="ck_hostel_seat_blocks_status",
        ),
        sa.CheckConstraint("valid_until > valid_from", name="ck_hostel_seat_blocks_valid_range"),
    )
    op.create_index("ix_hostel_seat_blocks_institution", "hostel_seat_blocks", ["institution_id"])
    op.create_index("ix_hostel_seat_blocks_hostel", "hostel_seat_blocks", ["hostel_id"])
    op.create_index("ix_hostel_seat_blocks_seat", "hostel_seat_blocks", ["seat_id"])
    op.create_index(
        "ix_hostel_seat_blocks_scope_kind", "hostel_seat_blocks", ["institution_id", "hostel_id", "kind"]
    )
    op.create_index("ix_hostel_seat_blocks_hold_until", "hostel_seat_blocks", ["hold_until"])

    for table in _NEW_TABLES:
        _enable_rls(table)


def downgrade() -> None:
    for table in reversed(_NEW_TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")

    for name in (
        "ix_hostel_seat_blocks_hold_until",
        "ix_hostel_seat_blocks_scope_kind",
        "ix_hostel_seat_blocks_seat",
        "ix_hostel_seat_blocks_hostel",
        "ix_hostel_seat_blocks_institution",
    ):
        op.drop_index(name, table_name="hostel_seat_blocks")
    op.drop_table("hostel_seat_blocks")

    for name in (
        "ix_hostel_allocation_history_scope_action",
        "ix_hostel_allocation_history_student",
        "ix_hostel_allocation_history_seat",
        "ix_hostel_allocation_history_hostel",
        "ix_hostel_allocation_history_institution",
    ):
        op.drop_index(name, table_name="hostel_allocation_history")
    op.drop_table("hostel_allocation_history")

    for name in (
        "uq_hostel_allocations_active_student",
        "uq_hostel_allocations_active_seat",
        "ix_hostel_allocations_scope_status",
        "ix_hostel_allocations_student",
        "ix_hostel_allocations_seat",
        "ix_hostel_allocations_hostel",
        "ix_hostel_allocations_institution",
    ):
        op.drop_index(name, table_name="hostel_allocations")
    op.drop_table("hostel_allocations")

    for name in (
        "ix_hostel_seats_scope_status",
        "ix_hostel_seats_room",
        "ix_hostel_seats_hostel",
        "ix_hostel_seats_institution",
    ):
        op.drop_index(name, table_name="hostel_seats")
    op.drop_table("hostel_seats")

    for name in (
        "ix_hostel_rooms_category",
        "ix_hostel_rooms_floor",
        "ix_hostel_rooms_block",
        "ix_hostel_rooms_hostel",
        "ix_hostel_rooms_institution",
    ):
        op.drop_index(name, table_name="hostel_rooms")
    op.drop_table("hostel_rooms")

    for name in ("ix_room_categories_hostel", "ix_room_categories_institution"):
        op.drop_index(name, table_name="room_categories")
    op.drop_table("room_categories")

    for name in ("ix_hostel_floors_block", "ix_hostel_floors_hostel", "ix_hostel_floors_institution"):
        op.drop_index(name, table_name="hostel_floors")
    op.drop_table("hostel_floors")

    for name in ("ix_hostel_blocks_hostel", "ix_hostel_blocks_institution"):
        op.drop_index(name, table_name="hostel_blocks")
    op.drop_table("hostel_blocks")
