from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.tenancy.scoped import request_scope
from app.modules.subjects.service import SubjectService

router = APIRouter(prefix="/v2/admin/subjects", tags=["Admin: Subjects"])


@router.get("")
async def list_subjects(
    request: Request,
    ctx: AuthContext = Depends(authorize()),
):
    factory = get_session_factory()
    async with factory() as session:
        resource_ids = await request_scope(session, request, ctx)
    return await SubjectService.list_subjects(resource_ids=resource_ids)


@router.get("/{code}")
async def get_subject(
    code: str,
    ctx: AuthContext = Depends(authorize()),
):
    result = await SubjectService.get_subject(code)
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subject not found")
    return result


@router.put("/{code}")
async def update_subject(
    code: str,
    body: dict,
    ctx: AuthContext = Depends(authorize()),
):
    try:
        await SubjectService.update_subject(code, body)
        return {"success": True, "message": "Subject updated."}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to update subject.")


@router.delete("/{code}")
async def delete_subject(
    code: str,
    ctx: AuthContext = Depends(authorize()),
):
    try:
        await SubjectService.delete_subject(code)
        return {"success": True, "message": "Subject deleted."}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to delete subject.")
