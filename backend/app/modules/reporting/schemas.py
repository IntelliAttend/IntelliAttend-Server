"""Reporting API schemas."""

from typing import Any

from pydantic import BaseModel, Field


class ReportColumnSpec(BaseModel):
    column_key: str = Field(..., min_length=1, max_length=60)
    label: str = Field(..., min_length=1, max_length=150)
    source_field: str | None = Field(None, max_length=60)
    formula: str | None = Field(None, max_length=1000)
    data_type: str = Field("string", description="string | int | float | date | bool")
    group_name: str | None = Field(None, max_length=60)
    width: int = Field(120, ge=20, le=2000)
    order: int = 0
    is_total: bool = False
    is_visible: bool = True


class ReportDefineRequest(BaseModel):
    code: str = Field(..., min_length=2, max_length=80)
    name: str = Field(..., min_length=1, max_length=150)
    entity: str = Field(
        ...,
        min_length=2,
        max_length=60,
        description="Entity code, e.g. student, fee_receipt, admission.",
    )
    columns: list[ReportColumnSpec] = Field(..., min_length=1)
    description: str | None = None
    module_code: str = Field("admin_console", max_length=40)
    default_columns: list[str] | None = None
    default_filters: dict[str, Any] | None = None


class ReportSavedViewRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    visible_columns: list[str] = Field(..., min_length=1)
    scope_type: str = Field("institution", max_length=20)
    scope_id: str | None = Field(None, max_length=40)


class ReportRunRequest(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)
    limit: int = Field(1000, ge=1, le=50000)
    format: str = Field("json", description="json | csv | xlsx | html")
