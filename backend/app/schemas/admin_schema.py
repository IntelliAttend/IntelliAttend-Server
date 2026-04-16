"""
Admin API Schemas - Onboarding and Management
"""

from pydantic import BaseModel, Field


class DepartmentBase(BaseModel):
    """Base department attributes"""

    name: str = Field(..., min_length=2, max_length=200, description="Full department name")
    code: str = Field(..., min_length=2, max_length=20, description="Short code (e.g., CSE, IT)")
    institution_id: str = Field(..., description="ID of the parent institution/campus")
    campus_id: str | None = Field(None, description="Direct link to campus")


class BlockCreate(BaseModel):
    """Schema for creating a physical block"""

    block_id: str = Field(..., pattern="^[a-z0-9_]+$")
    campus_id: str
    name: str
    description: str | None = None
    total_floors: int = Field(..., ge=0)
    latitude: float | None = None
    longitude: float | None = None


class SectionCreate(BaseModel):
    """Schema for academic sections"""

    section_id: str = Field(..., pattern="^[a-z0-9_]+$")
    department_id: str
    campus_id: str
    section_name: str
    academic_year: str = Field(..., pattern="^20[0-9]{2}-[0-9]{2}$")
    semester: str
    year: int = Field(..., ge=1, le=5)
    default_classroom_id: str | None = None


class SubjectCreate(BaseModel):
    """Schema for academic subjects"""

    subject_id: str = Field(..., description="Unique subject code")
    name: str
    short_name: str | None = None
    department_id: str
    type: str = Field("theory", pattern="^(theory|lab|seminar)$")


class DepartmentCreate(DepartmentBase):
    """Schema for creating a new department"""

    pass


class DepartmentUpdate(BaseModel):
    """Schema for updating a department"""

    name: str | None = None
    code: str | None = None
    status: str | None = Field(None, pattern="^(ACTIVE|INACTIVE)$")


class DepartmentResponse(DepartmentBase):
    """Department with metadata"""

    department_id: str
    status: str = "ACTIVE"


class InstitutionOnboarding(BaseModel):
    """Simplified institution onboarding request"""

    full_name: str = Field(..., min_length=3, max_length=200)
    short_name: str = Field(..., min_length=2, max_length=20)
    address: str = Field(..., min_length=5, max_length=500)

    # Geospatial defaults
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    radius: int = Field(default=500, ge=50, le=5000, description="Initial campus radius")


class StudentOnboarding(BaseModel):
    """Schema for high-quality student onboarding"""

    name: str = Field(..., min_length=3, max_length=200)
    roll_number: str = Field(..., min_length=5, max_length=20, pattern="^[A-Z0-9]+$")
    email: str = Field(..., pattern=r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")
    department_id: str = Field(..., description="ID of the department (e.g., mrcet_cse)")
    section_id: str = Field(..., description="Section code (e.g., CSE-A)")
    year: int = Field(..., ge=1, le=5)
    phone_number: str | None = None


class FacultyOnboarding(BaseModel):
    """Schema for high-quality faculty onboarding"""

    name: str = Field(..., min_length=3, max_length=200)
    email: str = Field(..., pattern=r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")
    department_id: str = Field(..., description="ID of the department")
    designation: str | None = None


class RoomOnboarding(BaseModel):
    """Schema for production-grade room/infrastructure onboarding"""

    room_id: str = Field(..., description="Unique room ID (e.g., CI-301)")
    building: str = Field(..., description="Building name (e.g., CI Block)")
    floor: int = Field(..., ge=0, le=10)
    institution_id: str = Field(..., description="Parent institution ID")

    # Geospatial
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)

    # Infrastructure (Multiple)
    wifi_bssids: list[str] = Field(..., min_length=1, description="List of registered BSSIDs")
    ble_beacons: list[str] = Field(default_factory=list, description="List of BLE beacon IDs/UUIDs")


class DatabaseSnapshot(BaseModel):
    """Full database snapshot for admin overview"""

    campuses: list[dict]
    departments: list[dict]
    blocks: list[dict]
    rooms: list[dict]
    sections: list[dict]
    subjects: list[dict]
    students_count: int
    faculty_count: int
    wifi_count: int


class DeviceSwapRequest(BaseModel):
    """Schema for permitting a device swap"""

    identifier: str = Field(..., description="Roll number or Email ID of the user")


class AcademicAssignmentRequest(BaseModel):
    """Schema for assigning faculty to a section/subject"""

    faculty_id: str
    subject_id: str
    section_id: str
    is_primary: bool = True


class SubstitutionRequest(BaseModel):
    """Schema for a date-specific faculty substitution"""

    slot_id: str
    date: str  # YYYY-MM-DD
    substitute_id: str
    reason: str = "Faculty Absent"


class CancellationRequest(BaseModel):
    """Schema for a date-specific class cancellation"""

    slot_id: str
    date: str  # YYYY-MM-DD
    reason: str = "Class Cancelled"


class SmartBoardStatusUpdate(BaseModel):
    """Schema for updating SmartBoard hardware status (Approve, Flag, etc.)"""

    status: str = Field(..., pattern="^(ACTIVE|FLAGGED|MAINTENANCE|PENDING_REPLACEMENT)$")
    reason: str | None = None
