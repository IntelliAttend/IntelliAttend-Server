import logging

from fastapi import APIRouter, Depends, HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.rbac.clearance import ClearanceContext, _verify_token
from app.models.user import User
from app.modules.student_resources.schemas import (
    StudentPresignedUrlResponse,
    StudentResourceItem,
)
from app.modules.student_resources.service import StudentResourceService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/student/resources", tags=["Student: Resources"])

_security = HTTPBearer()


async def _resolve_student(
    credentials: HTTPAuthorizationCredentials = Security(_security),
) -> ClearanceContext:
    decoded = await _verify_token(credentials.credentials)
    uid = decoded.get("uid", "")
    if not uid:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    factory = get_session_factory()
    async with factory() as session:
        stmt = select(User).where(
            User.firebase_uid == uid,
            User.is_active.is_(True),
        )
        result = await session.execute(stmt)
        user = result.scalar_one_or_none()
        if not user or user.role != "student":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Student access required"
            )

    return ClearanceContext(
        uid=user.id,
        email=decoded.get("email"),
        clearance_axis="student",
        scopes=["*"],
        clearance=1,
        raw_claims=decoded,
    )


@router.get("", response_model=list[StudentResourceItem])
async def list_student_resources(
    ctx: ClearanceContext = Depends(_resolve_student),
):
    institution_id = await _resolve_institution(ctx.uid)
    resources = await StudentResourceService.list_resources(ctx.uid, institution_id)
    return [
        StudentResourceItem(
            id=r["id"],
            faculty_id=r["faculty_id"],
            file_name=r["file_name"],
            file_size=r["file_size"],
            mime_type=r["mime_type"],
            scope=r["scope"],
            security_status=r["security_status"],
            created_at=r.get("created_at"),
        )
        for r in resources
    ]


@router.get("/{resource_id}/presigned-url", response_model=StudentPresignedUrlResponse)
async def get_student_presigned_url(
    resource_id: str,
    ctx: ClearanceContext = Depends(_resolve_student),
):
    institution_id = await _resolve_institution(ctx.uid)
    result = await StudentResourceService.get_presigned_url(
        resource_id=resource_id,
        student_id=ctx.uid,
        institution_id=institution_id,
    )
    if not result.get("success"):
        code = 403 if result.get("error") == "ACCESS_DENIED" else 404
        raise HTTPException(status_code=code, detail=result.get("error"))
    return StudentPresignedUrlResponse(
        success=True,
        url=result.get("url"),
        resource_id=result.get("resource_id"),
        file_name=result.get("file_name"),
        mime_type=result.get("mime_type"),
        expires_in=result.get("expires_in"),
    )


async def _resolve_institution(student_id: str) -> str:
    factory = get_session_factory()
    async with factory() as session:
        stmt = select(User.institution_id).where(User.id == student_id)
        result = await session.execute(stmt)
        inst = result.scalar_one_or_none()
        return inst or ""
