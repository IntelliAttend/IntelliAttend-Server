from datetime import datetime

from pydantic import BaseModel, Field


class HostelOption(BaseModel):
    id: str
    name: str
    code: str


class StudentOption(BaseModel):
    id: str
    name: str
    email: str


class BlockResponse(BaseModel):
    id: str
    hostel_id: str
    name: str
    code: str
    number_of_floors: int | None = None
    is_active: bool


class BlockCreate(BaseModel):
    hostel_id: str
    name: str = Field(min_length=2, max_length=150)
    code: str = Field(min_length=1, max_length=30)
    number_of_floors: int | None = Field(None, ge=1)


class BlockUpdate(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=150)
    code: str | None = Field(None, min_length=1, max_length=30)
    number_of_floors: int | None = Field(None, ge=1)
    is_active: bool | None = None


class FloorResponse(BaseModel):
    id: str
    hostel_id: str
    block_id: str
    floor_number: int
    label: str | None = None
    is_active: bool


class FloorCreate(BaseModel):
    hostel_id: str
    block_id: str
    floor_number: int = Field(ge=1)
    label: str | None = Field(None, max_length=50)


class FloorUpdate(BaseModel):
    floor_number: int | None = Field(None, ge=1)
    label: str | None = Field(None, max_length=50)
    is_active: bool | None = None


class CategoryResponse(BaseModel):
    id: str
    hostel_id: str
    name: str
    code: str
    capacity_per_room: int | None = None
    description: str | None = None
    is_active: bool


class CategoryCreate(BaseModel):
    hostel_id: str
    name: str = Field(min_length=2, max_length=150)
    code: str = Field(min_length=1, max_length=30)
    capacity_per_room: int | None = Field(None, ge=1)
    description: str | None = Field(None, max_length=500)


class CategoryUpdate(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=150)
    code: str | None = Field(None, min_length=1, max_length=30)
    capacity_per_room: int | None = Field(None, ge=1)
    description: str | None = Field(None, max_length=500)
    is_active: bool | None = None


class RoomResponse(BaseModel):
    id: str
    hostel_id: str
    block_id: str
    floor_id: str
    category_id: str
    room_number: str
    capacity: int
    is_active: bool


class RoomCreate(BaseModel):
    hostel_id: str
    block_id: str
    floor_id: str
    category_id: str
    room_number: str = Field(min_length=1, max_length=30)
    capacity: int = Field(ge=1)


class RoomUpdate(BaseModel):
    room_number: str | None = Field(None, min_length=1, max_length=30)
    capacity: int | None = Field(None, ge=1)
    is_active: bool | None = None


class SeatResponse(BaseModel):
    id: str
    hostel_id: str
    room_id: str
    seat_code: str
    seat_number: int
    status: str
    is_active: bool


class SeatCreate(BaseModel):
    hostel_id: str
    room_id: str
    seat_code: str = Field(min_length=1, max_length=30)
    seat_number: int = Field(ge=1)


class SeatUpdate(BaseModel):
    seat_code: str | None = Field(None, min_length=1, max_length=30)
    seat_number: int | None = Field(None, ge=1)
    status: str | None = Field(None, pattern="^(AVAILABLE|OCCUPIED|RESERVED|BLOCKED)$")
    is_active: bool | None = None


class AvailabilityItem(BaseModel):
    seat_id: str
    seat_code: str
    seat_number: int
    status: str
    hostel_id: str
    hostel_name: str
    room_id: str
    room_number: str
    category_id: str
    category_name: str
    floor_id: str
    floor_number: int


class DashboardResponse(BaseModel):
    blocks: int = 0
    rooms: int = 0
    total: int = 0
    available: int = 0
    occupied: int = 0
    reserved: int = 0
    blocked: int = 0
    occupancy_pct: float = 0.0


class AllocationResponse(BaseModel):
    id: str
    hostel_id: str
    seat_id: str
    student_id: str
    allocated_from: datetime
    allocated_to: datetime | None = None
    status: str
    remarks: str | None = None


class AllocateRequest(BaseModel):
    seat_id: str
    student_id: str
    remarks: str | None = Field(None, max_length=500)


class ReleaseRequest(BaseModel):
    remarks: str | None = Field(None, max_length=500)


class AllocationHistoryResponse(BaseModel):
    id: str
    hostel_id: str
    seat_id: str
    student_id: str
    action: str
    from_status: str | None = None
    to_status: str | None = None
    from_seat_id: str | None = None
    to_seat_id: str | None = None
    effective_at: datetime
    actor_id: str | None = None
    remarks: str | None = None


# ── Hostel joining plans ───────────────────────────────────────────────────


class HostelItemResponse(BaseModel):
    id: str
    hostel_id: str
    name: str
    code: str
    category: str
    description: str | None = None
    unit: str
    is_active: bool


class HostelItemCreate(BaseModel):
    hostel_id: str
    name: str = Field(min_length=1, max_length=150)
    code: str = Field(min_length=1, max_length=50)
    category: str = Field(default="OTHER", max_length=40)
    description: str | None = Field(None, max_length=500)
    unit: str = Field(default="PIECE", max_length=30)


class HostelItemUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=150)
    category: str | None = Field(None, max_length=40)
    description: str | None = Field(None, max_length=500)
    unit: str | None = Field(None, max_length=30)
    is_active: bool | None = None


class HostelInventoryResponse(BaseModel):
    item_id: str
    item_name: str
    item_code: str
    category: str
    unit: str
    quantity_on_hand: int
    reorder_level: int


class HostelInventoryUpsert(BaseModel):
    hostel_id: str
    item_id: str
    quantity_on_hand: int = Field(ge=0)
    reorder_level: int = Field(default=0, ge=0)


class HostelPlanItemResponse(BaseModel):
    id: str
    item_id: str
    item_name: str
    item_code: str
    unit: str
    quantity: int


class HostelPlanItemCreate(BaseModel):
    item_id: str
    quantity: int = Field(ge=1)


class HostelPlanItemUpdate(BaseModel):
    quantity: int = Field(ge=1)


class HostelPlanResponse(BaseModel):
    id: str
    hostel_id: str
    name: str
    code: str
    description: str | None = None
    image_url: str | None = None
    price: float
    sort_order: int
    is_active: bool
    items: list[HostelPlanItemResponse] = []
    purchase_count: int = 0


class HostelPlanCreate(BaseModel):
    hostel_id: str
    name: str = Field(min_length=1, max_length=150)
    code: str = Field(min_length=1, max_length=50)
    description: str | None = Field(None, max_length=1000)
    image_url: str | None = Field(None, max_length=500)
    price: float = Field(ge=0)
    sort_order: int = Field(default=0, ge=0)


class HostelPlanUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=150)
    description: str | None = Field(None, max_length=1000)
    image_url: str | None = Field(None, max_length=500)
    price: float | None = Field(None, ge=0)
    sort_order: int | None = Field(None, ge=0)
    is_active: bool | None = None


class HostelPlanPurchaseRequest(BaseModel):
    allocation_id: str
    plan_id: str


class HostelPlanPurchaseItemResponse(BaseModel):
    item_name: str
    item_code: str
    unit: str
    quantity: int


class HostelPlanPurchaseResponse(BaseModel):
    id: str
    hostel_id: str
    plan_id: str
    plan_name: str
    plan_code: str
    plan_price: float
    student_id: str
    student_name: str | None = None
    allocation_id: str
    status: str
    purchased_at: datetime
    items: list[HostelPlanPurchaseItemResponse] = []


class HostelPlanReportResponse(BaseModel):
    plans: list[dict] = []
    total_students: int = 0
    total_sales: int = 0
    total_revenue: float = 0.0


class HostelPlanInventoryReportResponse(BaseModel):
    items: list[dict] = []


class HostelPlanPurchaseReportResponse(BaseModel):
    purchases: list[HostelPlanPurchaseResponse] = []
