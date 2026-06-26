from pydantic import BaseModel, Field


class StudentResponse(BaseModel):
    id: str
    student_id: str | None = None
    name: str
    full_name: str | None = None
    email: str
    roll_number: str | None = None
    department_id: str | None = None
    department: str | None = None
    section_id: str | None = None
    section: str | None = None
    year: int | None = None
    status: str | None = None


class ToggleStatusRequest(BaseModel):
    current_status: str = Field(..., pattern="^(ACTIVE|LOCKED|BLOCKED)$")


class ToggleStatusResponse(BaseModel):
    success: bool = True
    user_id: str
    new_status: str


class ResetDeviceResponse(BaseModel):
    success: bool = True
    student_id: str
    message: str = "Device binding cleared"
