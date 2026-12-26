"""Phase 2 organization overview request schemas."""

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field


class CostAllocationCreate(BaseModel):
    source_institution_id: str
    target_institution_id: str
    cost_category: str = "all"
    allocation_method: str
    weight_percent: Decimal | None = None
    effective_from: date
    effective_to: date | None = None
    notes: str | None = None


class CostAllocationUpdate(BaseModel):
    cost_category: str | None = None
    allocation_method: str | None = None
    weight_percent: Decimal | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    is_active: bool | None = None
    notes: str | None = None
