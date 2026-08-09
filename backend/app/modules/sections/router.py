from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.sections.schemas import (
    CreateSectionRequest,
    SectionResponse,
    UpdateSectionRequest,
)
from app.modules.sections.service import SectionService

router = APIRouter(prefix="/v2/admin/sections", tags=["Admin: Sections"])


@router.get("", response_model=list[SectionResponse])
async def list_sections(
    academic_year: str | None = Query(None),
    semester: str | None = Query(None),
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra", "faculty", "student"],
            min_clearance=1,
        )
    ),
):
    return await SectionService.list_sections(academic_year=academic_year, semester=semester)


@router.get("/{section_id}")
async def get_section(
    section_id: str,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra", "faculty", "student"],
            min_clearance=1,
        )
    ),
):
    try:
        return await SectionService.get_section_detail(section_id)
    except ValueError as e:
        if str(e) == "SECTION_NOT_FOUND":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Section not found")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_section(
    body: CreateSectionRequest,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:write"],
            min_clearance=2,
        )
    ),
):
    try:
        result = await SectionService.create_section(body.model_dump())
        return {"success": True, "section": result}
    except ValueError as e:
        if str(e) == "SECTION_EXISTS":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A section with this name already exists for this year/semester",
            )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.put("/{section_id}")
async def update_section(
    section_id: str,
    body: UpdateSectionRequest,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:write"],
            min_clearance=2,
        )
    ),
):
    try:
        await SectionService.update_section(section_id, body.model_dump(exclude_none=True))
        return {"success": True, "message": "Section updated"}
    except ValueError as e:
        if str(e) == "SECTION_NOT_FOUND":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Section not found")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.delete("/{section_id}")
async def delete_section(
    section_id: str,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "infra"],
            required_scopes=["timetable:write"],
            min_clearance=2,
        )
    ),
):
    try:
        await SectionService.delete_section(section_id)
        return {"success": True, "message": "Section deleted"}
    except ValueError as e:
        if str(e) == "SECTION_NOT_FOUND":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Section not found")
        if str(e) == "SECTION_HAS_ENROLLMENTS":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot delete section with active enrollments",
            )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
