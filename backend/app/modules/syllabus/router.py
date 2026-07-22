from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from typing import Optional, List

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.syllabus.service import SyllabusService

router = APIRouter(prefix="/v2/syllabus", tags=["Syllabus & Curriculum"])


class TopicCompletionRequest(BaseModel):
    syllabus_unit_id: str
    topic_index: int
    faculty_id: str
    section_id: str
    is_completed: bool = True
    session_id: Optional[str] = None
    notes: Optional[str] = None


@router.get("/regulations")
async def list_regulations(
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "faculty", "student"],
            min_clearance=1,
        )
    ),
):
    return await SyllabusService.list_regulations()


@router.get("/subjects/{code}")
async def get_subject_syllabus(
    code: str,
    regulation: str = "R22",
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "faculty", "student"],
            min_clearance=1,
        )
    ),
):
    result = await SyllabusService.get_subject_syllabus(code, regulation)
    if not result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Syllabus not found for course {code} under regulation {regulation}",
        )
    return result


@router.get("/semester/{num}")
async def get_semester_syllabus(
    num: int,
    regulation: str = "R22",
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "faculty", "student"],
            min_clearance=1,
        )
    ),
):
    return await SyllabusService.get_semester_syllabus(num, regulation)


@router.get("/subjects/{code}/completion")
async def get_topic_completions(
    code: str,
    section_id: str,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "faculty", "student"],
            min_clearance=1,
        )
    ),
):
    return await SyllabusService.get_topic_completions(section_id, code)


@router.post("/subjects/{code}/completion")
async def mark_topic_completion(
    code: str,
    payload: TopicCompletionRequest,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "faculty"],
            min_clearance=1,
        )
    ),
):
    return await SyllabusService.mark_topic_completion(
        syllabus_unit_id=payload.syllabus_unit_id,
        topic_index=payload.topic_index,
        faculty_id=payload.faculty_id,
        section_id=payload.section_id,
        course_code=code,
        is_completed=payload.is_completed,
        session_id=payload.session_id,
        notes=payload.notes,
    )


@router.get("/subjects/{code}/progress")
async def get_syllabus_progress(
    code: str,
    section_id: str,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "faculty", "student"],
            min_clearance=1,
        )
    ),
):
    return await SyllabusService.get_syllabus_progress(section_id, code)


@router.get("/student-semester-subjects")
async def get_student_semester_subjects(
    semester: int,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["student"],
            min_clearance=1,
        )
    ),
):
    """
    Composite endpoint for students: returns all subjects for their semester
    with faculty names and topic progress in a single call.
    """
    return await SyllabusService.get_student_semester_subjects(
        student_id=ctx.uid,
        semester=semester,
    )
