from datetime import datetime

from pydantic import BaseModel, Field


class FacultyResponse(BaseModel):
    id: str
    name: str
    email: str
    phone: str
    employee_id: str
    designation: str
    department_id: str | None = None
    department: str | None = None
    status: str | None = None


class CreateFacultyRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    email: str = Field(..., pattern=r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")
    phone: str | None = Field(None, max_length=20)
    employee_id: str | None = Field(None, max_length=50)
    department_id: str | None = None
    designation: str | None = Field(None, max_length=100)


class UpdateFacultyRequest(BaseModel):
    # ADMIN-004: concurrency token echoed from the loaded faculty record.
    expected_updated_at: datetime | None = None
    name: str | None = Field(None, min_length=1, max_length=150)
    email: str | None = Field(None, pattern=r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")
    phone: str | None = Field(None, max_length=20)
    employee_id: str | None = Field(None, max_length=50)
    department_id: str | None = None
    designation: str | None = Field(None, max_length=100)
