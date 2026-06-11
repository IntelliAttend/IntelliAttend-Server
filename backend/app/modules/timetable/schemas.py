from pydantic import BaseModel, Field


class TimetableSlotCreate(BaseModel):
    department: str
    year: int
    section: str
    class_teacher: str | None = Field(None, alias="classTeacher")
    room: str
    subject_name: str = Field(..., alias="subjectName")
    subject_code: str = Field(..., alias="subjectCode")
    start_time: str = Field(..., alias="startTime")
    end_time: str = Field(..., alias="endTime")
    day_of_week: str = Field(..., alias="dayOfWeek")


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


class TimetableSlotResponse(BaseModel):
    id: str
    department: str
    year: int
    section: str
    class_teacher: str | None = None
    room: str
    subject_name: str
    subject_code: str
    start_time: str
    end_time: str
    day_of_week: str
