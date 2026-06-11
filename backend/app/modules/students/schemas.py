from pydantic import BaseModel, Field


class StudentResponse(BaseModel):
    id: str
    name: str
    email: str
    roll_number: str | None = Field(None, alias="rollNumber")
    department: str | None = None
    section: str | None = None
    year: int | None = None
    attendance: float | None = None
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
