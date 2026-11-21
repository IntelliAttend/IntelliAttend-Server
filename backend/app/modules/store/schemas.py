from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class LocationOption(BaseModel):
    id: str
    name: str
    code: str


class MasterWrite(BaseModel):
    """Shared write payload for tenant-level Store masters.

    The entity-specific required fields are validated in the service so one
    generic router surface can cover categories, subcategories, units,
    conversions, suppliers and items without weakening tenant scoping.
    """

    name: str | None = Field(None, min_length=1, max_length=200)
    code: str | None = Field(None, min_length=1, max_length=50)
    description: str | None = Field(None, max_length=500)
    is_active: bool | None = None
    category_id: str | None = None
    subcategory_id: str | None = None
    unit_id: str | None = None
    from_unit_id: str | None = None
    to_unit_id: str | None = None
    factor: Decimal | None = Field(None, gt=0)
    barcode: str | None = Field(None, max_length=100)
    image_url: str | None = Field(None, max_length=500)
    contact_person: str | None = Field(None, max_length=150)
    phone: str | None = Field(None, max_length=30)
    email: str | None = Field(None, max_length=255)
    address: str | None = Field(None, max_length=500)
    purchase_price: Decimal | None = Field(None, ge=0)
    sale_price: Decimal | None = Field(None, ge=0)
    gst_pct: Decimal | None = Field(None, ge=0)
    minimum_qty: Decimal | None = Field(None, ge=0)
    maximum_qty: Decimal | None = Field(None, ge=0)
    reorder_level: Decimal | None = Field(None, ge=0)


class MasterResponse(BaseModel):
    id: str
    name: str | None = None
    code: str | None = None
    description: str | None = None
    is_active: bool = True
    category_id: str | None = None
    subcategory_id: str | None = None
    unit_id: str | None = None
    from_unit_id: str | None = None
    to_unit_id: str | None = None
    factor: float | None = None
    barcode: str | None = None
    image_url: str | None = None
    contact_person: str | None = None
    phone: str | None = None
    email: str | None = None
    address: str | None = None
    purchase_price: float = 0
    sale_price: float = 0
    gst_pct: float = 0
    minimum_qty: float = 0
    maximum_qty: float = 0
    reorder_level: float = 0


class UnitConversionResult(BaseModel):
    from_unit_id: str
    to_unit_id: str
    quantity: float
    factor: float
    converted_quantity: float


class BatchCreate(BaseModel):
    item_id: str
    batch_number: str = Field(min_length=1, max_length=60)
    manufacturing_date: date | None = None
    expiry_date: date | None = None


class BatchResponse(BaseModel):
    id: str
    item_id: str
    batch_number: str
    manufacturing_date: date | None = None
    expiry_date: date | None = None
    is_active: bool


class OpeningStockCreate(BaseModel):
    stock_location_id: str | None = None
    item_id: str
    batch_number: str | None = Field(None, max_length=60)
    quantity: Decimal = Field(gt=0)
    unit_cost: Decimal = Field(Decimal("0"), ge=0)
    opening_date: date
    remarks: str | None = Field(None, max_length=500)


class PurchaseItemIn(BaseModel):
    item_id: str
    batch_number: str | None = Field(None, max_length=60)
    quantity: Decimal = Field(gt=0)
    unit_cost: Decimal = Field(gt=0)
    gst_pct: Decimal = Field(Decimal("0"), ge=0)


class PurchaseCreate(BaseModel):
    stock_location_id: str | None = None
    supplier_id: str
    purchase_number: str | None = Field(None, max_length=40)
    purchase_date: date
    remarks: str | None = Field(None, max_length=500)
    items: list[PurchaseItemIn] = Field(min_length=1)


class PurchaseReturnItemIn(BaseModel):
    purchase_item_id: str
    quantity: Decimal = Field(gt=0)


class PurchaseReturnCreate(BaseModel):
    return_number: str | None = Field(None, max_length=40)
    return_date: date
    remarks: str | None = Field(None, max_length=500)
    items: list[PurchaseReturnItemIn] = Field(min_length=1)


class SaleItemIn(BaseModel):
    item_id: str
    batch_number: str | None = Field(None, max_length=60)
    quantity: Decimal = Field(gt=0)
    unit_price: Decimal = Field(gt=0)
    gst_pct: Decimal = Field(Decimal("0"), ge=0)


class SaleCreate(BaseModel):
    stock_location_id: str | None = None
    sale_number: str | None = Field(None, max_length=40)
    sale_date: date
    department: str | None = Field(None, max_length=150)
    remarks: str | None = Field(None, max_length=500)
    items: list[SaleItemIn] = Field(min_length=1)


class SaleReturnItemIn(BaseModel):
    sale_item_id: str
    quantity: Decimal = Field(gt=0)


class SaleReturnCreate(BaseModel):
    return_number: str | None = Field(None, max_length=40)
    return_date: date
    remarks: str | None = Field(None, max_length=500)
    items: list[SaleReturnItemIn] = Field(min_length=1)


class AdjustmentItemIn(BaseModel):
    item_id: str
    batch_number: str | None = Field(None, max_length=60)
    counted_qty: Decimal = Field(ge=0)
    unit_cost: Decimal = Field(Decimal("0"), ge=0)
    reason: str | None = Field(None, max_length=200)


class AdjustmentCreate(BaseModel):
    stock_location_id: str | None = None
    adjustment_number: str | None = Field(None, max_length=40)
    adjustment_date: date
    adjustment_type: str = Field(
        pattern="^(INCREASE|DECREASE|DAMAGED|EXPIRED|LOST|PHYSICAL_CORRECTION)$"
    )
    reason: str | None = Field(None, max_length=200)
    remarks: str | None = Field(None, max_length=500)
    items: list[AdjustmentItemIn] = Field(min_length=1)


class IndentItemIn(BaseModel):
    item_id: str
    requested_qty: Decimal = Field(gt=0)
    remarks: str | None = Field(None, max_length=300)


class IndentCreate(BaseModel):
    stock_location_id: str | None = None
    indent_number: str | None = Field(None, max_length=40)
    department: str = Field(min_length=1, max_length=150)
    required_date: date | None = None
    remarks: str | None = Field(None, max_length=500)
    items: list[IndentItemIn] = Field(min_length=1)


class IndentApprovalItem(BaseModel):
    indent_item_id: str
    approved_qty: Decimal = Field(gt=0)


class IndentApproveRequest(BaseModel):
    items: list[IndentApprovalItem] | None = None


class IndentRejectRequest(BaseModel):
    remarks: str | None = Field(None, max_length=500)


class CurrentStockItem(BaseModel):
    balance_id: str
    stock_location_id: str
    location_name: str
    item_id: str
    item_name: str
    item_code: str
    category_id: str | None = None
    category_name: str | None = None
    batch_id: str
    batch_number: str
    opening_qty: float
    purchased_qty: float
    sold_qty: float
    indent_issued_qty: float
    adjustment_qty: float
    available_qty: float
    minimum_qty: float
    reorder_level: float
    maximum_qty: float
    average_cost: float
    stock_value: float
    status: str


class StockLedgerItem(BaseModel):
    id: str
    stock_location_id: str
    location_name: str
    item_id: str
    item_name: str
    batch_id: str
    batch_number: str
    transaction_type: str
    reference_type: str
    reference_id: str
    quantity: float
    unit_cost: float
    balance_after: float
    transaction_date: datetime
    actor_id: str | None = None
    remarks: str | None = None


class DashboardResponse(BaseModel):
    total_items: int
    total_locations: int
    stock_value: float
    low_stock_items: int
    out_of_stock_items: int
    today_purchase: float
    today_sale: float
    pending_indents: int


class ReorderPlanItem(BaseModel):
    stock_location_id: str
    location_name: str
    item_id: str
    item_name: str
    item_code: str
    batch_id: str
    current_qty: float
    minimum_qty: float
    reorder_level: float
    maximum_qty: float
    suggested_qty: float
    average_cost: float
    estimated_cost: float
    supplier_id: str | None = None
    supplier_name: str | None = None


class StockSummaryItem(BaseModel):
    category_id: str | None = None
    category_name: str
    items: int
    quantity: float
    value: float


class MovementReportItem(BaseModel):
    date: str
    transaction_type: str
    lines: int
    quantity: float
    value: float
