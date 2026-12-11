"""
WhatsApp API — manage group mappings and send attendance reports.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission
from app.core.config import settings
from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.whatsapp_group_mapping import WhatsAppGroupMapping

logger = logging.getLogger(__name__)
router = APIRouter()


# ── Schemas ──────────────────────────────────────────────────────────


class GroupMappingCreate(BaseModel):
    course_code: str
    section_id: str
    group_jid: str
    group_name: str | None = None
    institution_id: str | None = None


class GroupMappingUpdate(BaseModel):
    group_jid: str | None = None
    group_name: str | None = None
    enabled: bool | None = None


class GroupMappingResponse(BaseModel):
    id: int
    institution_id: str | None
    course_code: str
    section_id: str
    group_jid: str
    group_name: str | None
    enabled: bool

    class Config:
        from_attributes = True


class SendTextRequest(BaseModel):
    phone: str = Field(..., min_length=3, max_length=20)
    body: str = Field(..., min_length=1)


class SendReportRequest(BaseModel):
    course_code: str
    section_id: str
    room_id: str
    total_students: int
    present_count: int
    absent_count: int
    absent_names: list[str] | None = None
    date_str: str | None = None


# ── Endpoints ────────────────────────────────────────────────────────


@router.get("/whatsapp/status")
async def whatsapp_status(
    ctx: AuthContext = Depends(authorize()),
):
    """Check OpenWA connection status and verify the paired company number.

    The gateway session's WhatsApp account is the SENDER of every message.
    WHATSAPP_SENDER_NUMBER (env) declares which company number SHOULD be
    paired; when both are known and differ, the response flags it so the
    office can re-pair the correct SIM before go-live.
    """
    import httpx

    from app.services.whatsapp_service import extract_connected_number, normalize_number

    if not settings.OPENWA_ENABLED:
        return {"enabled": False, "message": "WhatsApp integration is disabled."}

    expected = (
        normalize_number(settings.WHATSAPP_SENDER_NUMBER)
        if settings.WHATSAPP_SENDER_NUMBER
        else None
    )

    try:
        url = f"{settings.OPENWA_API_URL.rstrip('/')}/api/sessions/{settings.OPENWA_SESSION_ID}"
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.get(url, headers={"X-API-Key": settings.OPENWA_API_KEY})
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:
        return {
            "enabled": True,
            "session_status": "error",
            "connected_number": None,
            "expected_sender": expected,
            "sender_number_match": None,
            "message": f"OpenWA unreachable: {exc}",
        }

    connected_raw = extract_connected_number(data)
    connected = normalize_number(connected_raw) if connected_raw else None

    # Match verdict: None when either side is unknown (nothing declared or
    # the gateway didn't expose its number) — only a definite mismatch warns.
    sender_number_match = (connected == expected) if (expected and connected) else None

    message = "OpenWA connected."
    if sender_number_match is False:
        message = (
            f"WARNING: gateway session is paired with {connected_raw}, "
            f"expected company number {settings.WHATSAPP_SENDER_NUMBER}. "
            "Re-pair the correct SIM before sending PINs."
        )
    elif expected and not connected:
        message = "OpenWA connected, but the session did not report its number."

    return {
        "enabled": True,
        "session_status": data.get("status", "unknown"),
        "connected_number": connected,
        "expected_sender": expected,
        "sender_number_match": sender_number_match,
        "message": message,
    }


@router.get("/whatsapp/groups", response_model=list[GroupMappingResponse])
async def list_group_mappings(
    ctx: AuthContext = Depends(authorize()),
):
    """List all WhatsApp group mappings."""
    factory = get_session_factory()
    async with factory() as db:
        result = await db.execute(
            scope_select(select(WhatsAppGroupMapping), WhatsAppGroupMapping).order_by(
                WhatsAppGroupMapping.course_code, WhatsAppGroupMapping.section_id
            )
        )
        return [GroupMappingResponse.model_validate(m) for m in result.scalars().all()]


@router.post("/whatsapp/groups", response_model=GroupMappingResponse, status_code=201)
async def create_group_mapping(
    body: GroupMappingCreate,
    ctx: AuthContext = Depends(authorize()),
):
    """Create a new WhatsApp group mapping (course+section → group JID)."""
    factory = get_session_factory()
    async with factory() as db:
        # Check for duplicate
        existing = await db.execute(
            scope_select(select(WhatsAppGroupMapping), WhatsAppGroupMapping).where(
                WhatsAppGroupMapping.course_code == body.course_code,
                WhatsAppGroupMapping.section_id == body.section_id,
            )
        )
        if existing.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Mapping already exists for this course+section.",
            )

        mapping = WhatsAppGroupMapping(
            course_code=body.course_code,
            section_id=body.section_id,
            group_jid=body.group_jid,
            group_name=body.group_name,
            institution_id=body.institution_id,
        )
        db.add(mapping)
        await db.commit()
        await db.refresh(mapping)
        return GroupMappingResponse.model_validate(mapping)


@router.put("/whatsapp/groups/{mapping_id}", response_model=GroupMappingResponse)
async def update_group_mapping(
    mapping_id: int,
    body: GroupMappingUpdate,
    ctx: AuthContext = Depends(authorize()),
):
    """Update a WhatsApp group mapping."""
    factory = get_session_factory()
    async with factory() as db:
        result = await db.execute(
            scope_select(select(WhatsAppGroupMapping), WhatsAppGroupMapping).where(WhatsAppGroupMapping.id == mapping_id)
        )
        mapping = result.scalar_one_or_none()
        if not mapping:
            raise HTTPException(status_code=404, detail="Mapping not found.")

        if body.group_jid is not None:
            mapping.group_jid = body.group_jid
        if body.group_name is not None:
            mapping.group_name = body.group_name
        if body.enabled is not None:
            mapping.enabled = body.enabled

        from datetime import UTC, datetime

        mapping.updated_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(mapping)
        return GroupMappingResponse.model_validate(mapping)


@router.delete("/whatsapp/groups/{mapping_id}")
async def delete_group_mapping(
    mapping_id: int,
    ctx: AuthContext = Depends(authorize()),
):
    """Delete a WhatsApp group mapping."""
    factory = get_session_factory()
    async with factory() as db:
        result = await db.execute(
            scope_select(select(WhatsAppGroupMapping), WhatsAppGroupMapping).where(WhatsAppGroupMapping.id == mapping_id)
        )
        mapping = result.scalar_one_or_none()
        if not mapping:
            raise HTTPException(status_code=404, detail="Mapping not found.")
        await db.delete(mapping)
        await db.commit()
        return {"message": "Mapping deleted."}


@router.post("/whatsapp/send-report")
async def send_attendance_report(
    body: SendReportRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """Send an attendance report to the WhatsApp group mapped to a course+section."""
    from app.services.whatsapp_service import send_attendance_report

    factory = get_session_factory()
    async with factory() as db:
        result = await db.execute(
            scope_select(select(WhatsAppGroupMapping), WhatsAppGroupMapping).where(
                WhatsAppGroupMapping.course_code == body.course_code,
                WhatsAppGroupMapping.section_id == body.section_id,
                WhatsAppGroupMapping.enabled == True,
            )
        )
        mapping = result.scalar_one_or_none()
        if not mapping:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No WhatsApp group mapped for this course+section.",
            )

    # Fetch course name
    course_name = body.course_code
    try:
        from app.models.department import Course

        async with factory() as db:
            course_result = await db.execute(scope_select(select(Course), Course).where(Course.code == body.course_code))
            course = course_result.scalar_one_or_none()
            if course:
                course_name = course.name
    except Exception:
        pass

    response = await send_attendance_report(
        group_jid=mapping.group_jid,
        course_code=body.course_code,
        course_name=course_name,
        section_id=body.section_id,
        room_id=body.room_id,
        total_students=body.total_students,
        present_count=body.present_count,
        absent_count=body.absent_count,
        absent_names=body.absent_names,
        date_str=body.date_str,
    )

    if response is None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to send WhatsApp message. Check OpenWA status.",
        )

    return {"message": "Attendance report sent.", "wa_response": response}


@router.post("/whatsapp/send-text")
async def send_whatsapp_text_message(
    body: SendTextRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_SEND])),
):
    """Send one WhatsApp message to a phone number (institution admin).

    A number on the DND registry is skipped, matching SMS. Ad-hoc sends are
    not written to a delivery log yet (SMS has one in sms_messages).
    shortcut: add a whatsapp_messages log when bulk WhatsApp campaigns land.
    """
    from app.services.messaging_service import MessagingService
    from app.services.whatsapp_service import normalize_number, send_whatsapp_text

    phone = normalize_number(body.phone) or body.phone.strip()
    factory = get_session_factory()
    async with factory() as db:
        if await MessagingService.is_on_dnd(db, body.phone):
            return {"status": "skipped_dnd", "phone": phone}

    result = await send_whatsapp_text(body.phone, body.body)
    if result["delivered"]:
        return {"status": "sent", "phone": phone}
    if result["reason"] == "invalid_phone":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="That phone number cannot be used for WhatsApp.",
        )
    if result["reason"] == "disabled":
        return {"status": "disabled", "phone": phone}
    return {"status": "failed", "phone": phone}


# ── Faculty PIN delivery (admin/HOD onboarding flow) ─────────────────


class SendFacultyPinResponse(BaseModel):
    faculty_id: str
    expires_at: str
    whatsapp_delivered: bool
    whatsapp_reason: str | None = None
    masked_phone: str | None = None
    pin: str  # shown once for fallback (e.g., office reads it to the teacher)


@router.post(
    "/whatsapp/send-faculty-pin/{faculty_id}",
    response_model=SendFacultyPinResponse,
)
async def send_faculty_pin_whatsapp(
    faculty_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    """Disabled: faculty PINs are faculty-only secrets."""
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "error_code": "FACULTY_PIN_FACULTY_ONLY",
            "message": "Faculty PINs can only be created or changed by the faculty member.",
        },
    )
