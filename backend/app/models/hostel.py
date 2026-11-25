"""Hostel seat-inventory domain models.

All tables are tenant-owned and scoped directly to ``hostel_id``. A warden's
role assignment points at that same ``hostel_id``, so service-layer filters use
both the tenant and the warden scope.
"""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return str(uuid.uuid4())


class Hostel(Base):
    __tablename__ = "hostels"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    code: Mapped[str] = mapped_column(String(30), nullable=False)
    hostel_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    campus: Mapped[str | None] = mapped_column(String(100), nullable=True)
    address: Mapped[str | None] = mapped_column(String(300), nullable=True)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "code", name="uq_hostels_institution_code"),
    )


class HostelBlock(Base):
    __tablename__ = "hostel_blocks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    code: Mapped[str] = mapped_column(String(30), nullable=False)
    number_of_floors: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "hostel_id", "code", name="uq_hostel_blocks_scope_code"),
    )


class HostelFloor(Base):
    __tablename__ = "hostel_floors"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    block_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_blocks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    floor_number: Mapped[int] = mapped_column(Integer, nullable=False)
    label: Mapped[str | None] = mapped_column(String(50), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "hostel_id", "block_id", "floor_number",
            name="uq_hostel_floors_scope_number",
        ),
        CheckConstraint("floor_number > 0", name="ck_hostel_floors_floor_number"),
    )


class RoomCategory(Base):
    __tablename__ = "room_categories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    code: Mapped[str] = mapped_column(String(30), nullable=False)
    capacity_per_room: Mapped[int | None] = mapped_column(Integer, nullable=True)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "hostel_id", "code", name="uq_room_categories_scope_code"),
        CheckConstraint("capacity_per_room IS NULL OR capacity_per_room > 0", name="ck_room_categories_capacity"),
    )


class HostelRoom(Base):
    __tablename__ = "hostel_rooms"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    block_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_blocks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    floor_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_floors.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("room_categories.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    room_number: Mapped[str] = mapped_column(String(30), nullable=False)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "hostel_id", "floor_id", "room_number",
            name="uq_hostel_rooms_scope_number",
        ),
        CheckConstraint("capacity > 0", name="ck_hostel_rooms_capacity"),
    )


class HostelSeat(Base):
    __tablename__ = "hostel_seats"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    room_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_rooms.id", ondelete="CASCADE"), nullable=False, index=True
    )
    seat_code: Mapped[str] = mapped_column(String(30), nullable=False)
    seat_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="AVAILABLE")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "room_id", "seat_code", name="uq_hostel_seats_room_code"),
        UniqueConstraint("institution_id", "room_id", "seat_number", name="uq_hostel_seats_room_number"),
        Index("ix_hostel_seats_scope_status", "institution_id", "hostel_id", "status"),
        CheckConstraint(
            "status IN ('AVAILABLE', 'OCCUPIED', 'RESERVED', 'BLOCKED')",
            name="ck_hostel_seats_status",
        ),
        CheckConstraint("seat_number > 0", name="ck_hostel_seats_number"),
    )


class HostelAllocation(Base):
    __tablename__ = "hostel_allocations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    seat_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_seats.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    student_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    allocated_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    allocated_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    allocated_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    released_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        Index(
            "uq_hostel_allocations_active_seat", "seat_id", unique=True,
            postgresql_where=text("status = 'ACTIVE'"), sqlite_where=text("status = 'ACTIVE'"),
        ),
        Index(
            "uq_hostel_allocations_active_student", "institution_id", "student_id", unique=True,
            postgresql_where=text("status = 'ACTIVE'"), sqlite_where=text("status = 'ACTIVE'"),
        ),
        Index("ix_hostel_allocations_scope_status", "institution_id", "hostel_id", "status"),
        CheckConstraint("status IN ('ACTIVE', 'RELEASED', 'TRANSFERRED')", name="ck_hostel_allocations_status"),
    )


class HostelAllocationHistory(Base):
    __tablename__ = "hostel_allocation_history"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    seat_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_seats.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    student_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(30), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    from_seat_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("hostel_seats.id", ondelete="SET NULL"), nullable=True
    )
    to_seat_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("hostel_seats.id", ondelete="SET NULL"), nullable=True
    )
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    actor_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        Index("ix_hostel_allocation_history_scope_action", "institution_id", "hostel_id", "action"),
        CheckConstraint(
            "action IN ('ALLOCATED', 'RELEASED', 'TRANSFERRED_IN', 'TRANSFERRED_OUT', "
            "'RESERVED', 'RESERVATION_EXPIRED', 'BLOCKED', 'UNBLOCKED')",
            name="ck_hostel_allocation_history_action",
        ),
    )


class HostelSeatBlock(Base):
    __tablename__ = "hostel_seat_blocks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    seat_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_seats.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    student_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    hold_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    released_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        Index("ix_hostel_seat_blocks_scope_kind", "institution_id", "hostel_id", "kind"),
        Index("ix_hostel_seat_blocks_hold_until", "hold_until"),
        CheckConstraint("kind IN ('RESERVATION', 'BLOCK')", name="ck_hostel_seat_blocks_kind"),
        CheckConstraint("status IN ('ACTIVE', 'RELEASED', 'EXPIRED')", name="ck_hostel_seat_blocks_status"),
        CheckConstraint("valid_until > valid_from", name="ck_hostel_seat_blocks_valid_range"),
    )


class HostelItem(Base):
    __tablename__ = "hostel_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False, default="OTHER")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    unit: Mapped[str] = mapped_column(String(30), nullable=False, default="PIECE")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "hostel_id", "code", name="uq_hostel_items_scope_code"),
    )


class HostelItemInventory(Base):
    __tablename__ = "hostel_item_inventory"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_items.id", ondelete="CASCADE"), nullable=False, index=True
    )
    quantity_on_hand: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reorder_level: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "hostel_id", "item_id", name="uq_hostel_inventory_scope_item"
        ),
        CheckConstraint("quantity_on_hand >= 0", name="ck_hostel_inventory_non_negative"),
    )


class HostelPlan(Base):
    __tablename__ = "hostel_plans"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    image_data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    image_content_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "hostel_id", "code", name="uq_hostel_plans_scope_code"),
        CheckConstraint("price >= 0", name="ck_hostel_plans_price_non_negative"),
    )


class HostelPlanItem(Base):
    __tablename__ = "hostel_plan_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    plan_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_items.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint("plan_id", "item_id", name="uq_hostel_plan_items_plan_item"),
        CheckConstraint("quantity > 0", name="ck_hostel_plan_items_positive"),
    )


class HostelPlanPurchase(Base):
    __tablename__ = "hostel_plan_purchases"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    plan_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_plans.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    student_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    allocation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_allocations.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    plan_name: Mapped[str] = mapped_column(String(150), nullable=False)
    plan_code: Mapped[str] = mapped_column(String(50), nullable=False)
    plan_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ISSUED")
    purchased_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class HostelPlanPurchaseItem(Base):
    __tablename__ = "hostel_plan_purchase_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=False
    )
    purchase_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_plan_purchases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_items.id", ondelete="RESTRICT"), nullable=False
    )
    item_name: Mapped[str] = mapped_column(String(150), nullable=False)
    item_code: Mapped[str] = mapped_column(String(50), nullable=False)
    unit: Mapped[str] = mapped_column(String(30), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        UniqueConstraint("purchase_id", "item_id", name="uq_hostel_purchase_items_purchase_item"),
        CheckConstraint("quantity > 0", name="ck_hostel_purchase_items_positive"),
    )


class HostelAttendance(Base):
    __tablename__ = "hostel_attendance"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    student_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    seat_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("hostel_seats.id", ondelete="SET NULL"), nullable=True
    )
    room_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("hostel_rooms.id", ondelete="SET NULL"), nullable=True
    )
    room_number: Mapped[str | None] = mapped_column(String(30), nullable=True)
    seat_code: Mapped[str | None] = mapped_column(String(30), nullable=True)
    attendance_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="NOT_MARKED")
    check_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    check_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expected_return_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    marked_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "hostel_id", "student_id", "attendance_date",
            name="uq_hostel_attendance_scope_student_date",
        ),
        CheckConstraint(
            "status IN ('PRESENT','ABSENT','ON_LEAVE','OUTSIDE_HOSTEL','NOT_MARKED')",
            name="ck_hostel_attendance_status",
        ),
    )


class HostelLeaveRecord(Base):
    __tablename__ = "hostel_leave_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    student_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    leave_type: Mapped[str] = mapped_column(String(40), nullable=False, default="OTHER")
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING")
    created_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        CheckConstraint("valid_until > valid_from", name="ck_hostel_leave_range"),
        CheckConstraint(
            "status IN ('PENDING','APPROVED','REJECTED','CANCELLED')", name="ck_hostel_leave_status"
        ),
    )


class HostelGuestRecord(Base):
    __tablename__ = "hostel_guest_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    contact_number: Mapped[str] = mapped_column(String(30), nullable=False)
    id_reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    purpose: Mapped[str] = mapped_column(String(200), nullable=False)
    person_visited: Mapped[str | None] = mapped_column(String(150), nullable=True)
    arrival_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expected_departure_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="REGISTERED")
    created_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        CheckConstraint("expected_departure_at > arrival_at", name="ck_hostel_guest_window"),
    )


class HostelBedTemporaryAvailability(Base):
    __tablename__ = "hostel_bed_temporary_availability"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    seat_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_seats.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    student_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    leave_record_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("hostel_leave_records.id", ondelete="SET NULL"), nullable=True
    )
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING")
    requested_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        CheckConstraint("valid_until > valid_from", name="ck_hostel_temp_bed_window"),
        CheckConstraint(
            "status IN ('PENDING','APPROVED','REJECTED','RELEASED','EXPIRED')",
            name="ck_hostel_temp_bed_status",
        ),
    )


class HostelGuestAllocation(Base):
    __tablename__ = "hostel_guest_allocations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    guest_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_guest_records.id", ondelete="RESTRICT"), nullable=False
    )
    seat_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostel_seats.id", ondelete="RESTRICT"), nullable=False
    )
    availability_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("hostel_bed_temporary_availability.id", ondelete="SET NULL"), nullable=True
    )
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING")
    created_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    checked_in_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    checked_out_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    checked_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checked_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        CheckConstraint("valid_until > valid_from", name="ck_hostel_guest_allocation_window"),
        CheckConstraint(
            "status IN ('PENDING','APPROVED','CHECKED_IN','CHECKED_OUT','EXPIRED','CANCELLED')",
            name="ck_hostel_guest_allocation_status",
        ),
    )


class HostelBedAllocationHistory(Base):
    __tablename__ = "hostel_bed_allocation_history"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    seat_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("hostel_seats.id", ondelete="SET NULL"), nullable=True
    )
    allocation_type: Mapped[str] = mapped_column(String(20), nullable=False)
    reference_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    student_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    guest_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    action: Mapped[str] = mapped_column(String(30), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    actor_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        CheckConstraint(
            "allocation_type IN ('PERMANENT','TEMPORARY_GUEST')", name="ck_hostel_bed_history_type"
        ),
    )
