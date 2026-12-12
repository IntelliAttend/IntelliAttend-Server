from pydantic import BaseModel, Field


class TimetableSlotCreate(BaseModel):
    department: str
    year: int | None = None
    section: str
    class_teacher: str | None = Field(None, alias="classTeacher")
    room: str
    subject_name: str = Field(..., alias="subjectName")
    subject_code: str = Field(..., alias="subjectCode")
    start_time: str = Field(..., alias="startTime")
    end_time: str = Field(..., alias="endTime")
    day_of_week: str = Field(..., alias="dayOfWeek")
    slot_definition_id: int | None = Field(None, alias="slotDefinitionId")
    slot_type: str | None = Field(None, alias="slotType")
    section_id: str | None = Field(None, alias="sectionId")
    room_id: str | None = Field(None, alias="roomId")


class TimetableSlotUpdate(BaseModel):
    department: str | None = None
    year: int | None = None
    section: str | None = None
    class_teacher: str | None = Field(None, alias="classTeacher")
    room: str | None = None
    subject_name: str | None = Field(None, alias="subjectName")
    subject_code: str | None = Field(None, alias="subjectCode")
    start_time: str | None = Field(None, alias="startTime")
    end_time: str | None = Field(None, alias="endTime")
    day_of_week: str | None = Field(None, alias="dayOfWeek")
    slot_definition_id: int | None = Field(None, alias="slotDefinitionId")
    slot_type: str | None = Field(None, alias="slotType")
    section_id: str | None = Field(None, alias="sectionId")
    room_id: str | None = Field(None, alias="roomId")


class TimetableSlotResponse(BaseModel):
    id: str
    department: str
    department_code: str | None = None
    program_code: str | None = None
    short_name: str | None = None
    year: int | None = None
    section: str
    class_level: str | None = None
    term_id: str | None = None
    class_teacher: str | None = None
    room: str
    subject_name: str
    subject_code: str
    start_time: str
    end_time: str
    day_of_week: str
    slot_type: str = "regular"
    room_id: str | None = None
    section_id: str | None = None
    slot_definition_id: int | None = None
    period_number: int | None = None
    period_name: str | None = None
    is_break: bool = False
    override_faculty_id: str | None = None
    override_faculty_name: str | None = None
    override_room: str | None = None
    override_room_id: str | None = None


class TimetableOverrideRequest(BaseModel):
    date: str
    faculty_id: str = Field(..., alias="facultyId")
    room_id: str | None = Field(None, alias="roomId")
