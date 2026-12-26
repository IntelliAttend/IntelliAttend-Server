from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
from datetime import date, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.pii import mask_last4
from app.core.tenancy.context import TenantContext, get_tenant_context
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.core.time import utc_now
from app.models.department import Department
from app.models.employee import (
    Employee,
    EmployeeEmploymentEvent,
    EmployeeMasterOption,
    EmployeeOnboardingInvitation,
    EmployeeOnboardingQuestion,
    EmployeeSalaryStructure,
    EmployeeStatutoryConfig,
)
from app.models.institution import Institution
from app.models.user import User
from app.services.audit_service import AuditService
from app.services.guardian_otp import GuardianOtpService
from app.services.whatsapp_service import (
    get_session_status,
    normalize_number,
    phone_to_jid,
    send_text,
)

logger = logging.getLogger(__name__)


def _log_phone(value: str | None) -> str:
    """Non-reversible log reference for a phone number."""
    if not value:
        return "-"
    return "phone#" + __import__("hashlib").sha256(str(value).encode("utf-8")).hexdigest()[:10]

_ONBOARDING_PURPOSE = "employee_onboarding"
_ONBOARDING_TTL = timedelta(days=7)
# Short public link code: prefix of the invitation's sha256 token hash
# (24 hex chars = 96 bits). WhatsApp renders this short URL as a clean
# tappable link on the employee's phone, unlike the full signed token.
_SHORT_CODE_LEN = 24

# Required supporting documents per employee role/category — mirrored in the
# public wizard (constants.ts) so the checklist the employee sees is exactly
# what submit enforces. Entries match by explicit doc_type, or by filename
# keyword for legacy uploads.
_REQUIRED_DOCUMENTS_BASE: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("id_proof", "Government ID proof (Aadhaar / PAN / Voter ID)", ("aadhaar", "pan card", "pan", "voter", "passport", "id proof", "id_proof", "identity")),
    ("address_proof", "Address proof", ("address", "utility", "electricity", "rental", "agreement", "passport")),
)
_REQUIRED_DOCUMENTS_BY_ROLE: dict[str, tuple[tuple[str, str, tuple[str, ...]], ...]] = {
    "faculty": _REQUIRED_DOCUMENTS_BASE + (("qualification_certificate", "Qualification certificate", ("qualification", "degree", "certificate", "marksheet", "transcript", "diploma", "education")),),
    "admin_staff": _REQUIRED_DOCUMENTS_BASE + (("qualification_certificate", "Qualification certificate", ("qualification", "degree", "certificate", "marksheet", "transcript", "diploma", "education")),),
    "driver": _REQUIRED_DOCUMENTS_BASE + (("driving_licence", "Driving licence", ("driving", "licence", "license")),),
    "security": _REQUIRED_DOCUMENTS_BASE + (("police_verification", "Police verification", ("police", "verification", "pcc", "character")),),
}


def _required_document_types(row: Employee) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    raw = (row.employee_category or row.system_role or "").lower().replace(" ", "_").replace("-", "_")
    if "driver" in raw:
        return _REQUIRED_DOCUMENTS_BY_ROLE["driver"]
    if "security" in raw or "guard" in raw:
        return _REQUIRED_DOCUMENTS_BY_ROLE["security"]
    if "admin" in raw:
        return _REQUIRED_DOCUMENTS_BY_ROLE["admin_staff"]
    if "faculty" in raw or "teacher" in raw or "professor" in raw or "academic" in raw:
        return _REQUIRED_DOCUMENTS_BY_ROLE["faculty"]
    return _REQUIRED_DOCUMENTS_BASE


def _require_tenant_id() -> str:
    ctx = get_tenant_context()
    tenant_id = ctx.tenant_id if ctx else None
    if not tenant_id:
        raise HTTPException(status_code=403, detail="Tenant context required")
    return str(tenant_id)


def _mask_mobile(value: str | None) -> str | None:
    if not value:
        return None
    digits = "".join(ch for ch in value if ch.isdigit())
    return ("***" + digits[-4:]) if len(digits) >= 4 else "****"


def _normalize_mobile(value: str) -> str:
    digits = "".join(ch for ch in (value or "") if ch.isdigit())
    if len(digits) == 10:
        return digits
    if len(digits) == 12 and digits.startswith("91"):
        return digits[2:]
    return digits


def _email_local(name: str) -> str:
    local = "".join(ch.lower() if ch.isalnum() else "." for ch in name).strip(".")
    while ".." in local:
        local = local.replace("..", ".")
    return local[:40] or "employee"


def _sign(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig = hmac.new(settings.JWT_SECRET.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    import base64
    token = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{token}.{sig}"


def _unsign(token: str) -> dict[str, Any]:
    import base64

    try:
        body, sig = token.rsplit(".", 1)
        pad = "=" * (-len(body) % 4)
        raw = base64.urlsafe_b64decode(body + pad)
    except Exception as e:  # malformed shape/encoding — never leak a 500 (D9)
        raise HTTPException(status_code=403, detail="Invalid onboarding link") from e
    expected = hmac.new(settings.JWT_SECRET.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        raise HTTPException(status_code=403, detail="Invalid onboarding link")
    try:
        payload = json.loads(raw.decode("utf-8"))
        exp_raw = payload["exp"]
    except Exception as e:
        raise HTTPException(status_code=403, detail="Invalid onboarding link") from e
    if payload.get("purpose") != _ONBOARDING_PURPOSE:
        raise HTTPException(status_code=403, detail="Invalid onboarding link")
    try:
        exp = datetime.fromisoformat(exp_raw)
    except Exception as e:
        raise HTTPException(status_code=403, detail="Invalid onboarding link") from e
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=utc_now().tzinfo)
    if utc_now() > exp:
        raise HTTPException(status_code=403, detail="Onboarding link has expired")
    return payload


class EmployeeService:
    def __init__(self) -> None:
        self.audit = AuditService()

    async def _next_employee_code(self, session: AsyncSession, institution_id: str) -> str:
        stmt = scope_select(select(func.count()).select_from(Employee), Employee).where(
            Employee.institution_id == institution_id
        )
        n = int((await session.execute(stmt)).scalar_one() or 0) + 1
        # ensure uniqueness
        for _ in range(20):
            code = f"EMP{n:05d}"
            exists = (await session.execute(
                scope_select(select(Employee.id).where(Employee.institution_id == institution_id, Employee.employee_code == code), Employee)
            )).scalar_one_or_none()
            if not exists:
                return code
            n += 1
        return f"EMP{secrets.token_hex(3).upper()}"

    async def _ensure_unique_official_email(self, session: AsyncSession, institution_id: str, display_name: str) -> str:
        domain = (getattr(settings, "EMPLOYEE_EMAIL_DOMAIN", None) or "intelliattend.local").strip().lower()
        base = _email_local(display_name)
        candidate = f"{base}@{domain}"
        n = 1
        while True:
            exists = (await session.execute(
                scope_select(select(Employee.id).where(Employee.institution_id == institution_id, Employee.official_email == candidate), Employee)
            )).scalar_one_or_none()
            if not exists:
                return candidate
            n += 1
            candidate = f"{base}.{n}@{domain}"

    def _hash_aadhaar(self, aadhaar: str | None) -> str | None:
        if not aadhaar:
            return None
        digits = "".join(ch for ch in aadhaar if ch.isdigit())
        if len(digits) != 12:
            raise HTTPException(status_code=422, detail="Aadhaar must be 12 digits")
        return hashlib.sha256(f"aadhaar:{settings.JWT_SECRET}:{digits}".encode()).hexdigest()

    def _encrypt_aadhaar(self, aadhaar: str | None) -> tuple[str | None, str | None]:
        if not aadhaar:
            return None, None
        digits = "".join(ch for ch in aadhaar if ch.isdigit())
        if len(digits) != 12:
            raise HTTPException(status_code=422, detail="Aadhaar must be 12 digits")
        # Minimal encryption at rest using HMAC-derived XOR is NOT acceptable; use Fernet.
        import base64

        from cryptography.fernet import Fernet
        key = base64.urlsafe_b64encode(hashlib.sha256(f"fernet:{settings.JWT_SECRET}".encode()).digest())
        token = Fernet(key).encrypt(digits.encode("utf-8")).decode("utf-8")
        return token, digits[-4:]

    def _empty_to_none(self, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    def _parse_dob(self, value: Any) -> date | None:
        value = self._empty_to_none(value)
        if value is None:
            return None
        if isinstance(value, date) and not isinstance(value, datetime):
            dob = value
        elif isinstance(value, str):
            try:
                dob = date.fromisoformat(value.strip())
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="Invalid date of birth") from exc
        else:
            raise HTTPException(status_code=422, detail="Invalid date of birth")
        today = utc_now().date()
        if dob > today:
            raise HTTPException(status_code=422, detail="Date of birth cannot be in the future")
        age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
        if age < 18:
            raise HTTPException(status_code=422, detail="Employee must be at least 18 years old")
        if age > 100:
            raise HTTPException(status_code=422, detail="Date of birth is not valid")
        return dob

    async def _validate_org_refs(self, session: AsyncSession, institution_id: str, *, department_id: Any = None, reporting_manager_user_id: Any = None) -> None:
        """Cross-tenant FK guard: department/manager must belong to this institution.

        Plain FKs only prove the row exists somewhere; without this check an
        employee of institution A could reference B's department/manager.
        (DB-level composite FKs land in the foundation-correction migration;
        this service check is the enforcement for all API writes meanwhile.)
        """
        dept_id = self._empty_to_none(department_id)
        if dept_id:
            exists = (await session.execute(
                scope_select(select(Department.id).where(Department.id == dept_id, Department.institution_id == institution_id), Department)
            )).scalar_one_or_none()
            if not exists:
                raise HTTPException(status_code=422, detail="Department not found in this institution")
        mgr_id = self._empty_to_none(reporting_manager_user_id)
        if mgr_id:
            mgr_institution = (await session.execute(
                scope_select(select(User.institution_id).where(User.id == mgr_id), User)
            )).scalar_one_or_none()
            if mgr_institution != institution_id:
                raise HTTPException(status_code=422, detail="Reporting manager not found in this institution")

    async def create(self, session: AsyncSession, data: dict[str, Any], *, actor_id: str | None) -> Employee:
        institution_id = _require_tenant_id()
        first = (data.get("first_name") or "").strip()
        last = (data.get("last_name") or "").strip()
        middle = (data.get("middle_name") or "").strip() or None
        display = (data.get("display_name") or " ".join(x for x in [first, middle, last] if x)).strip()
        if not display:
            raise HTTPException(status_code=422, detail="Employee name is required")
        mobile = _normalize_mobile(str(data.get("mobile_number") or ""))
        if len(mobile) < 10:
            raise HTTPException(status_code=422, detail="Valid mobile number is required")
        mobile_taken = (await session.execute(
            scope_select(select(Employee.id).where(Employee.institution_id == institution_id, Employee.mobile_number == mobile), Employee)
        )).scalar_one_or_none()
        if mobile_taken:
            raise HTTPException(status_code=409, detail="An employee with this mobile number already exists in this institution")

        aadhaar = data.get("aadhaar_number")
        aadhaar_hash = self._hash_aadhaar(aadhaar)
        aadhaar_encrypted, aadhaar_last4 = self._encrypt_aadhaar(aadhaar)
        if aadhaar_hash:
            exists = (await session.execute(
                scope_select(select(Employee.id).where(Employee.institution_id == institution_id, Employee.aadhaar_hash == aadhaar_hash), Employee)
            )).scalar_one_or_none()
            if exists:
                raise HTTPException(status_code=409, detail="An employee with this Aadhaar already exists")

        await self._validate_org_refs(
            session, institution_id,
            department_id=data.get("department_id"),
            reporting_manager_user_id=data.get("reporting_manager_user_id"),
        )
        code = await self._next_employee_code(session, institution_id)
        official_email = await self._ensure_unique_official_email(session, institution_id, display)

        row = Employee(
            institution_id=institution_id,
            employee_code=code,
            official_email=official_email,
            first_name=first,
            middle_name=middle,
            last_name=last or None,
            display_name=display,
            dob=self._parse_dob(data.get("dob")),
            gender=self._empty_to_none(data.get("gender")),
            mobile_number=mobile,
            personal_email=str(data.get("personal_email")).lower().strip() if data.get("personal_email") else None,
            # DOJ is system-generated at enrollment — client-supplied value
            # is ignored (no admin data entry for joining date).
            date_of_joining=utc_now().date(),
            department_id=self._empty_to_none(data.get("department_id")),
            designation=self._empty_to_none(data.get("designation")),
            hierarchy=self._empty_to_none(data.get("hierarchy")),
            branch=self._empty_to_none(data.get("branch")),
            branch_group=self._empty_to_none(data.get("branch_group")),
            reporting_manager_user_id=self._empty_to_none(data.get("reporting_manager_user_id")),
            employment_type=self._empty_to_none(data.get("employment_type")),
            employee_category=self._empty_to_none(data.get("employee_category")),
            system_role=self._empty_to_none(data.get("system_role")) or "faculty",
            aadhaar_hash=aadhaar_hash,
            aadhaar_encrypted=aadhaar_encrypted,
            aadhaar_last4=aadhaar_last4,
            status="draft",
            onboarding_status="not_invited",
            is_active=True,
            created_by=actor_id,
            updated_by=actor_id,
        )
        # Claim a verified employee-phone OTP (single-use), mirroring the
        # admission wizard's guardian-phone consume-on-create stamp.
        if mobile and await GuardianOtpService.consume_employee_verified_phone(session, phone=mobile):
            row.mobile_verified_at = utc_now()
            row.mobile_verified_by = actor_id
            logger.info("employee phone verified stamp consumed for employee %s", row.id)
        session.add(row)
        await session.flush()
        session.add(EmployeeEmploymentEvent(
            institution_id=institution_id,
            employee_id=row.id,
            event_type="ENROLLED",
            actor_id=actor_id,
            after_state={"status": row.status, "employee_code": row.employee_code},
        ))
        await session.flush()
        await AuditService.log_action(
            actor_id=actor_id or "system",
            action_type="EMPLOYEE_CREATED",
            resource="employee",
            resource_id=row.id,
            details={"employee_code": row.employee_code, "institution_id": institution_id},
        )
        return row

    async def list(
        self,
        session: AsyncSession,
        *,
        q: str | None,
        status: str | None,
        department_id: str | None,
        active: bool | None,
        page: int,
        page_size: int,
        onboarding_status: str | None = None,
        branch: str | None = None,
        branch_group: str | None = None,
        designation: str | None = None,
        hierarchy: str | None = None,
        employment_type: str | None = None,
        employee_category: str | None = None,
        joined_from: date | None = None,
        joined_to: date | None = None,
    ) -> tuple[list[Employee], int]:
        stmt = scope_select(select(Employee), Employee)
        if q:
            like = f"%{q.strip()}%"
            stmt = stmt.where(or_(Employee.display_name.ilike(like), Employee.employee_code.ilike(like), Employee.official_email.ilike(like), Employee.mobile_number.ilike(like)))
        if status:
            stmt = stmt.where(Employee.status == status)
        if onboarding_status:
            stmt = stmt.where(Employee.onboarding_status == onboarding_status)
        if department_id:
            stmt = stmt.where(Employee.department_id == department_id)
        if branch:
            stmt = stmt.where(Employee.branch == branch)
        if branch_group:
            stmt = stmt.where(Employee.branch_group == branch_group)
        if designation:
            stmt = stmt.where(Employee.designation == designation)
        if hierarchy:
            stmt = stmt.where(Employee.hierarchy == hierarchy)
        if employment_type:
            stmt = stmt.where(Employee.employment_type == employment_type)
        if employee_category:
            stmt = stmt.where(Employee.employee_category == employee_category)
        if joined_from:
            stmt = stmt.where(Employee.date_of_joining >= joined_from)
        if joined_to:
            stmt = stmt.where(Employee.date_of_joining <= joined_to)
        if active is not None:
            stmt = stmt.where(Employee.is_active == active)
        count_stmt = select(func.count()).select_from(stmt.subquery())
        total = int((await session.execute(count_stmt)).scalar_one() or 0)
        stmt = stmt.order_by(Employee.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
        rows = list((await session.execute(stmt)).scalars().all())
        return rows, total

    async def get(self, session: AsyncSession, employee_id: str) -> Employee:
        row = guard_fetch_or_none(await session.scalar(scope_select(select(Employee).where(Employee.id == employee_id), Employee)))
        if row is None:
            raise HTTPException(status_code=404, detail="Employee not found")
        return row

    async def stats(self, session: AsyncSession) -> dict[str, Any]:
        institution_id = _require_tenant_id()

        async def _count(*conds) -> int:
            stmt = scope_select(select(func.count()).where(Employee.institution_id == institution_id, *conds), Employee)
            return int((await session.execute(stmt)).scalar_one() or 0)

        total = await _count()
        active = await _count(Employee.is_active.is_(True))
        pending = await _count(Employee.onboarding_status.in_(["not_invited", "invited"]))
        submitted = await _count(Employee.onboarding_status == "submitted")
        completed = await _count(Employee.onboarding_status == "approved")

        dept_rows = (await session.execute(scope_select(
            select(Employee.department_id, func.count().label("count"))
            .where(Employee.institution_id == institution_id)
            .group_by(Employee.department_id),
            Employee,
        ))).all()
        by_department = [
            {"department_id": dept_id, "count": int(cnt)}
            for dept_id, cnt in dept_rows
        ]

        recent_rows = list((await session.execute(scope_select(
            select(Employee).where(Employee.institution_id == institution_id).order_by(Employee.created_at.desc()).limit(5),
            Employee,
        ))).scalars().all())
        recent = [
            {
                "id": r.id,
                "display_name": r.display_name,
                "employee_code": r.employee_code,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "onboarding_status": r.onboarding_status,
                "onboarding_progress": self.onboarding_progress(r)[0],
                "is_active": r.is_active,
            }
            for r in recent_rows
        ]
        return {
            "total": total,
            "active": active,
            "inactive": total - active,
            "pending_onboarding": pending,
            "submitted_onboarding": submitted,
            "completed_onboarding": completed,
            "by_department": by_department,
            "recent": recent,
        }

    async def update(self, session: AsyncSession, employee_id: str, data: dict[str, Any], *, actor_id: str | None) -> Employee:
        row = await self.get(session, employee_id)
        if "department_id" in data or "reporting_manager_user_id" in data:
            await self._validate_org_refs(
                session, row.institution_id or "",
                department_id=data.get("department_id", row.department_id),
                reporting_manager_user_id=data.get("reporting_manager_user_id", row.reporting_manager_user_id),
            )
        # branch_group/hierarchy are legacy columns (removed from UI) — excluded from diffs (D10).
        org_fields = ["department_id", "designation", "branch", "reporting_manager_user_id", "employment_type", "employee_category"]
        before_org = {f: getattr(row, f) for f in org_fields}
        before = {"status": row.status, "is_active": row.is_active, **before_org}
        for field in [
            "first_name","middle_name","last_name","display_name","dob","gender","blood_group","marital_status","photo_url",
            "personal_email","address_line1","address_line2","city","state_name","postal_code","country","date_of_joining",
            "department_id","designation","hierarchy","branch","branch_group","reporting_manager_user_id","employment_type",
            "employee_category","system_role","qualifications","experience","emergency_contacts","skills","documents","notes"
        ]:
            if field in data and data[field] is not None:
                val = data[field]
                if isinstance(val, str) and not val.strip():
                    val = None
                if field in ("dob", "date_of_joining") and isinstance(val, str):
                    from datetime import date as _date

                    try:
                        val = _date.fromisoformat(val)
                    except ValueError as exc:
                        raise HTTPException(status_code=422, detail=f"Invalid {field}") from exc
                if field == "dob":
                    val = self._parse_dob(val)
                setattr(row, field, val)
        after_org = {f: getattr(row, f) for f in org_fields}
        org_changed = before_org != after_org
        if data.get("mobile_number"):
            mobile = _normalize_mobile(str(data["mobile_number"]))
            if mobile != row.mobile_number:
                taken = (await session.execute(scope_select(
                    select(Employee.id).where(
                        Employee.institution_id == row.institution_id,
                        Employee.mobile_number == mobile,
                        Employee.id != row.id,
                    ),
                    Employee,
                ))).scalar_one_or_none()
                if taken:
                    raise HTTPException(status_code=409, detail="An employee with this mobile number already exists in this institution")
                row.mobile_number = mobile
                row.mobile_verified_at = None
                row.mobile_verified_by = None
        if data.get("aadhaar_number"):
            aadhaar_hash = self._hash_aadhaar(data["aadhaar_number"])
            aadhaar_encrypted, aadhaar_last4 = self._encrypt_aadhaar(data["aadhaar_number"])
            if aadhaar_hash and aadhaar_hash != row.aadhaar_hash:
                exists = (await session.execute(scope_select(
                    select(Employee.id).where(
                        Employee.institution_id == row.institution_id,
                        Employee.aadhaar_hash == aadhaar_hash,
                        Employee.id != row.id,
                    ),
                    Employee,
                ))).scalar_one_or_none()
                if exists:
                    raise HTTPException(status_code=409, detail="An employee with this Aadhaar already exists")
                row.aadhaar_hash = aadhaar_hash
                row.aadhaar_encrypted = aadhaar_encrypted
                row.aadhaar_last4 = aadhaar_last4
        # Keep display_name in sync with name parts unless explicitly set.
        name_parts_touched = any(k in data for k in ("first_name", "middle_name", "last_name"))
        display_explicit = "display_name" in data and data.get("display_name")
        if name_parts_touched and not display_explicit:
            row.display_name = " ".join(x for x in [row.first_name, row.middle_name or "", row.last_name or ""] if x).strip() or row.display_name
        elif not row.display_name:
            row.display_name = " ".join(x for x in [row.first_name, row.middle_name or "", row.last_name or ""] if x).strip()
        row.updated_by = actor_id
        session.add(EmployeeEmploymentEvent(
            institution_id=row.institution_id,
            employee_id=row.id,
            event_type="ORG_CHANGED" if org_changed else "UPDATED",
            actor_id=actor_id,
            before_state=before,
            after_state={"status": row.status, "is_active": row.is_active, **after_org},
        ))
        await session.flush()
        await AuditService.log_action(actor_id=actor_id or "system", action_type="EMPLOYEE_UPDATED", resource="employee", resource_id=row.id, details={"fields": list(data.keys()), "org_changed": org_changed})
        return row

    async def history(self, session: AsyncSession, employee_id: str) -> list[EmployeeEmploymentEvent]:
        await self.get(session, employee_id)  # tenant guard
        stmt = scope_select(
            select(EmployeeEmploymentEvent)
            .where(EmployeeEmploymentEvent.employee_id == employee_id)
            .order_by(EmployeeEmploymentEvent.created_at.desc(), EmployeeEmploymentEvent.id.desc()),
            EmployeeEmploymentEvent,
        )
        return list((await session.execute(stmt)).scalars().all())

    async def download_document(self, session: AsyncSession, employee_id: str, key: str) -> tuple[bytes, str]:
        row = await self.get(session, employee_id)  # tenant guard
        prefix = f"employees/{row.institution_id}/{employee_id}/"
        if not key.startswith(prefix) or ".." in key or key.startswith("/") or "\\" in key:
            raise HTTPException(status_code=403, detail="Document does not belong to this employee")
        from app.services.storage.object_store import ObjectStoreUnavailableError, get_object_store

        try:
            data, content_type = await get_object_store().get(key)
        except ObjectStoreUnavailableError as exc:
            raise HTTPException(status_code=404, detail="Document not found") from exc
        return data, content_type or "application/octet-stream"

    async def set_active(self, session: AsyncSession, employee_id: str, *, active: bool, actor_id: str | None, reason: str | None) -> Employee:
        row = await self.get(session, employee_id)
        # State-transition guards: lifecycle ops are not idempotent no-ops;
        # invalid jumps are rejected instead of silently overwriting axes
        # (employment status stays independent from onboarding status).
        if active and row.status != "inactive":
            raise HTTPException(status_code=409, detail=f"Employee cannot be reactivated from status '{row.status}'")
        if not active and row.status == "inactive":
            raise HTTPException(status_code=409, detail="Employee is already inactive")
        if active:
            row.is_active = True
            row.status = "active"
            row.reactivated_at = utc_now()
            row.reactivated_by = actor_id
            row.deactivation_reason = None
            # Deliberate: linked login access is NOT auto-restored here.
            # Deactivation revoked it (auth_status); restoring a login is a
            # separate authorized provisioning decision, not a side effect
            # of employee reactivation. See audit doc (identity axis).
            event = "REACTIVATED"
        else:
            # no hard delete - lifecycle only
            row.is_active = False
            row.status = "inactive"
            row.deactivated_at = utc_now()
            row.deactivated_by = actor_id
            row.deactivation_reason = reason
            event = "DEACTIVATED"
            # revoke login access if linked
            if row.user_id:
                user = guard_fetch_or_none(await session.get(User, row.user_id))
                if user and user.institution_id == row.institution_id:
                    user.is_active = False
                    user.auth_status = "revoked"
                    session.add(user)
        row.updated_by = actor_id
        session.add(EmployeeEmploymentEvent(
            institution_id=row.institution_id, employee_id=row.id, event_type=event,
            actor_id=actor_id, reason=reason, after_state={"status": row.status, "is_active": row.is_active},
        ))
        await session.flush()
        await AuditService.log_action(actor_id=actor_id or "system", action_type=f"EMPLOYEE_{event}", resource="employee", resource_id=row.id, details={"reason": reason})
        return row

    # ------------------------------------------------------------------
    # Configurable onboarding skills questions (institution-owned)
    # ------------------------------------------------------------------
    @staticmethod
    def _question_key(label: str) -> str:
        raw = "".join(ch if ch.isalnum() else "_" for ch in label.lower()).strip("_")
        return "_".join(part for part in raw.split("_") if part)[:80] or "question"

    async def list_questions(self, session: AsyncSession, *, active_only: bool = False) -> list[EmployeeOnboardingQuestion]:
        institution_id = _require_tenant_id()
        stmt = scope_select(
            select(EmployeeOnboardingQuestion).where(EmployeeOnboardingQuestion.institution_id == institution_id),
            EmployeeOnboardingQuestion,
        )
        if active_only:
            stmt = stmt.where(EmployeeOnboardingQuestion.is_active.is_(True))
        return list((await session.execute(stmt.order_by(EmployeeOnboardingQuestion.sort_order, EmployeeOnboardingQuestion.created_at))).scalars().all())

    async def create_question(self, session: AsyncSession, *, label: str, category: str, response_type: str, options: Any, required: bool, sort_order: int | None, actor_id: str | None) -> EmployeeOnboardingQuestion:
        institution_id = _require_tenant_id()
        if response_type not in ("bool", "text", "choice"):
            raise HTTPException(status_code=422, detail="response_type must be bool, text or choice")
        if response_type == "choice" and not options:
            raise HTTPException(status_code=422, detail="Choice questions need at least one option")
        key = self._question_key(label)
        existing = (await session.execute(scope_select(
            select(EmployeeOnboardingQuestion.id).where(
                EmployeeOnboardingQuestion.institution_id == institution_id,
                EmployeeOnboardingQuestion.key == key,
            ),
            EmployeeOnboardingQuestion,
        ))).scalar_one_or_none()
        if existing:
            raise HTTPException(status_code=409, detail="A question with this wording already exists")
        if sort_order is None:
            count = int((await session.execute(scope_select(
                select(func.count()).select_from(EmployeeOnboardingQuestion).where(EmployeeOnboardingQuestion.institution_id == institution_id),
                EmployeeOnboardingQuestion,
            ))).scalar_one() or 0)
            sort_order = count
        row = EmployeeOnboardingQuestion(
            institution_id=institution_id,
            key=key,
            label=label.strip(),
            category=(category or "general").strip() or "general",
            response_type=response_type,
            options=list(options) if options else None,
            required=required,
            is_active=True,
            sort_order=sort_order,
            created_by=actor_id,
        )
        session.add(row)
        await session.flush()
        await AuditService.log_action(actor_id=actor_id or "system", action_type="EMPLOYEE_QUESTION_CREATED", resource="employee_onboarding_question", resource_id=row.id, details={"key": key})
        return row

    async def set_question_active(self, session: AsyncSession, question_id: str, *, is_active: bool, actor_id: str | None) -> EmployeeOnboardingQuestion:
        row = guard_fetch_or_none(await session.scalar(scope_select(
            select(EmployeeOnboardingQuestion).where(EmployeeOnboardingQuestion.id == question_id),
            EmployeeOnboardingQuestion,
        )))
        if row is None:
            raise HTTPException(status_code=404, detail="Onboarding question not found")
        row.is_active = is_active
        row.updated_at = utc_now()
        await session.flush()
        await AuditService.log_action(actor_id=actor_id or "system", action_type="EMPLOYEE_QUESTION_UPDATED", resource="employee_onboarding_question", resource_id=row.id, details={"is_active": is_active})
        return row

    _STARTER_QUESTIONS = [
        ("Can you drive a vehicle?", "mobility", "bool", None, True),
        ("Do you have a valid driving licence?", "mobility", "bool", None, False),
        ("Can you teach additional subjects beyond your primary assignment?", "teaching", "bool", None, True),
        ("Do you have technical or laboratory skills?", "technical", "bool", None, True),
        ("Do you have computer or IT expertise?", "technical", "bool", None, True),
        ("Do you have first-aid training?", "health_safety", "bool", None, False),
        ("Can you support sports, coaching or cultural activities?", "activities", "bool", None, False),
        ("Describe any other useful capabilities", "other", "text", None, False),
    ]

    async def load_starter_questions(self, session: AsyncSession, *, actor_id: str | None) -> list[EmployeeOnboardingQuestion]:
        """Explicit admin action: insert the starter set once (idempotent by key)."""
        institution_id = _require_tenant_id()
        existing_keys = {
            r[0] for r in (await session.execute(scope_select(
                select(EmployeeOnboardingQuestion.key).where(EmployeeOnboardingQuestion.institution_id == institution_id),
                EmployeeOnboardingQuestion,
            ))).all()
        }
        created: list[EmployeeOnboardingQuestion] = []
        for idx, (label, category, rtype, options, required) in enumerate(self._STARTER_QUESTIONS):
            key = self._question_key(label)
            if key in existing_keys:
                continue
            row = EmployeeOnboardingQuestion(
                institution_id=institution_id, key=key, label=label, category=category,
                response_type=rtype, options=options, required=required, is_active=True,
                sort_order=idx, created_by=actor_id,
            )
            session.add(row)
            created.append(row)
        await session.flush()
        if created:
            await AuditService.log_action(actor_id=actor_id or "system", action_type="EMPLOYEE_QUESTIONS_STARTER_LOADED", resource="employee_onboarding_question", resource_id=institution_id, details={"created": len(created)})
        return await self.list_questions(session)

    async def review_onboarding(self, session: AsyncSession, employee_id: str, *, approve: bool, actor_id: str | None, reason: str | None) -> Employee:
        """Admin review of a submitted onboarding.

        Approval is an onboarding-axis decision only; employment activation
        (status draft -> active) happens together with approval here because
        enrollment creates the record as draft — rejecting keeps it draft.
        """
        row = await self.get(session, employee_id)
        if row.onboarding_status != "submitted":
            raise HTTPException(status_code=409, detail=f"Onboarding cannot be reviewed from status '{row.onboarding_status}'")
        if approve:
            row.onboarding_status = "approved"
            row.onboarding_approved_at = utc_now()
            row.onboarding_approved_by = actor_id
            if row.status == "draft":
                row.status = "active"
            event = "APPROVED"
        else:
            row.onboarding_status = "rejected"
            event = "REJECTED"
        row.updated_by = actor_id
        session.add(EmployeeEmploymentEvent(
            institution_id=row.institution_id, employee_id=row.id, event_type=event,
            actor_id=actor_id, reason=reason,
            after_state={"onboarding_status": row.onboarding_status, "status": row.status},
        ))
        await session.flush()
        await AuditService.log_action(actor_id=actor_id or "system", action_type=f"EMPLOYEE_ONBOARDING_{event}", resource="employee", resource_id=row.id, details={"reason": reason})
        return row

    def _mint_onboarding_token(self, row: Employee) -> str:
        exp = utc_now() + _ONBOARDING_TTL
        payload = {
            "purpose": _ONBOARDING_PURPOSE,
            "employee_id": row.id,
            "institution_id": row.institution_id,
            "phone": row.mobile_number,
            "exp": exp.isoformat(),
            # Distinct per invitation even when two links are minted in the
            # same clock tick — token_hash is UNIQUE and must never collide.
            "nonce": __import__("secrets").token_hex(8),
        }
        return _sign(payload)

    def build_onboarding_url(self, row: Employee) -> str:
        token = self._mint_onboarding_token(row)
        base = (getattr(settings, "PUBLIC_APP_URL", None) or "http://localhost:5173").rstrip("/")
        return f"{base}/onboard/employee/{token}"

    @staticmethod
    def build_short_onboarding_url(token_hash: str) -> str:
        base = (getattr(settings, "PUBLIC_APP_URL", None) or "http://localhost:5173").rstrip("/")
        return f"{base}/o/{token_hash[:_SHORT_CODE_LEN]}"

    @staticmethod
    def _onboarding_link_message(row: Employee, url: str, institution_name: str | None) -> str:
        """WhatsApp message carrying the onboarding link on its own line so
        WhatsApp renders it as a tappable link on the employee's phone."""
        greeting = f"Hello {row.display_name}, welcome to {institution_name}." if institution_name else f"Hello {row.display_name}, welcome."
        return "\n".join([
            greeting,
            "Complete your employee onboarding on your mobile phone using this secure link:",
            url,
            "Tap the link above to open it, verify your mobile number with the OTP code, and fill in your details.",
            "This link is single-use and valid for 7 days.",
            "IntelliAttend",
        ])

    async def _resolve_institution_name(self, session: AsyncSession, row: Employee) -> str | None:
        try:
            if row.institution_id:
                inst = await session.get(Institution, row.institution_id)
                return getattr(inst, "name", None) or getattr(inst, "display_name", None)
        except Exception:  # noqa: BLE001 - greeting name is cosmetic
            return None
        return None

    @staticmethod
    def _whatsapp_open_url(row: Employee, message: str) -> str | None:
        """wa.me click-to-open deep link addressed to the employee with the
        onboarding message prefilled (admin taps to open WhatsApp and send)."""
        normalized = normalize_number(row.mobile_number or "")
        if not normalized:
            return None
        from urllib.parse import quote

        return f"https://wa.me/{normalized}?text={quote(message, safe='')}"

    async def _send_onboarding_link_whatsapp(
        self, row: Employee, message: str, *, invitation_id: str
    ) -> tuple[str, str | None]:
        """Best-effort WhatsApp delivery of the onboarding link to the
        employee's verified mobile. Never raises — the invitation stays
        valid and shareable manually whatever happens here.

        Returns (status, masked_phone) where status is one of: accepted,
        skipped_unverified, not_configured, gateway_not_connected, failed,
        invalid_number. "accepted" means the gateway accepted the send;
        it is not proof of handset delivery.
        """
        masked = _mask_mobile(row.mobile_number)
        try:
            if not row.mobile_verified_at:
                return "skipped_unverified", masked
            if not (settings.OPENWA_ENABLED and settings.GUARDIAN_OTP_WHATSAPP_ENABLED):
                return "not_configured", masked
            normalized = normalize_number(row.mobile_number or "")
            jid = phone_to_jid(normalized) if normalized else None
            if not jid:
                return "invalid_number", masked
            result = await send_text(jid, message, idempotency_key=f"employee-onboarding-{invitation_id}")
            if result is None:
                try:
                    gw = await get_session_status()
                    if not gw.get("ready", False):
                        return "gateway_not_connected", masked
                except Exception:  # noqa: BLE001
                    pass
                return "failed", masked
            logger.info("employee onboarding link accepted by WhatsApp gateway for %s", _log_phone(masked))
            return "accepted", masked
        except Exception:  # noqa: BLE001 - link delivery must never fail enrollment
            logger.warning("employee onboarding link WhatsApp send failed", exc_info=True)
            return "failed", masked

    async def create_onboarding_invitation(self, session: AsyncSession, employee_id: str, *, actor_id: str | None) -> dict[str, Any]:
        """Mint a shareable onboarding link (link version of onboarding).

        Records the invitation (token hashed at rest), marks the employee
        invited, and automatically sends the link to the employee's
        verified mobile number on WhatsApp when the gateway is configured
        (best-effort — the admin can still copy/share manually). The
        employee completes the public wizard on their own device after OTP
        verification.
        """
        row = await self.get(session, employee_id)
        if row.status == "inactive":
            raise HTTPException(status_code=409, detail="Employee is inactive")
        if row.onboarding_status in ("submitted", "approved"):
            raise HTTPException(status_code=409, detail="Onboarding already submitted")
        if not row.mobile_number:
            raise HTTPException(status_code=409, detail="Employee mobile number is required before creating an onboarding link")
        token = self._mint_onboarding_token(row)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        url = self.build_short_onboarding_url(token_hash)
        inv = EmployeeOnboardingInvitation(
            institution_id=row.institution_id,
            employee_id=row.id,
            phone=row.mobile_number,
            token_hash=token_hash,
            expires_at=utc_now() + _ONBOARDING_TTL,
            created_by=actor_id,
        )
        session.add(inv)
        if row.onboarding_status == "not_invited":
            row.onboarding_status = "invited"
        row.updated_by = actor_id
        session.add(EmployeeEmploymentEvent(institution_id=row.institution_id, employee_id=row.id, event_type="INVITED", actor_id=actor_id, after_state={"onboarding_status": row.onboarding_status}))
        await session.flush()
        institution_name = await self._resolve_institution_name(session, row)
        message = self._onboarding_link_message(row, url, institution_name)
        whatsapp_status, whatsapp_masked = await self._send_onboarding_link_whatsapp(row, message, invitation_id=inv.id)
        await AuditService.log_action(actor_id=actor_id or "system", action_type="EMPLOYEE_ONBOARDING_LINK_CREATED", resource="employee", resource_id=row.id, details={"invitation_id": inv.id, "expires_at": inv.expires_at.isoformat() if inv.expires_at else None, "whatsapp_status": whatsapp_status})
        return {
            "employee_id": row.id,
            "invitation_id": inv.id,
            "onboarding_url": url,
            "expires_at": inv.expires_at,
            "whatsapp_status": whatsapp_status,
            "whatsapp_masked_phone": whatsapp_masked,
            "whatsapp_open_url": self._whatsapp_open_url(row, message),
        }

    async def assisted_verify(self, session: AsyncSession, employee_id: str, *, actor_id: str | None, reason: str | None) -> Employee:
        """Admin-assisted mobile verification for employees without WhatsApp.

        An authorized administrator who has verified the employee's identity
        in person (e.g. HR desk onboarding for drivers/support staff) stamps
        the mobile as verified on their behalf. Audited with actor + reason;
        distinct from self-serve OTP (mobile_verified_by = admin id).
        """
        row = await self.get(session, employee_id)
        if row.status == "inactive":
            raise HTTPException(status_code=409, detail="Employee is inactive")
        if row.mobile_verified_at is not None:
            raise HTTPException(status_code=409, detail="Mobile is already verified")
        row.mobile_verified_at = utc_now()
        row.mobile_verified_by = actor_id
        if row.onboarding_status in ("not_invited", "invited"):
            row.onboarding_status = "otp_verified"
        row.updated_by = actor_id
        session.add(EmployeeEmploymentEvent(
            institution_id=row.institution_id, employee_id=row.id, event_type="ASSISTED_VERIFIED",
            actor_id=actor_id, reason=reason,
            after_state={"onboarding_status": row.onboarding_status, "assisted": True},
        ))
        await session.flush()
        await AuditService.log_action(actor_id=actor_id or "system", action_type="EMPLOYEE_ASSISTED_VERIFIED", resource="employee", resource_id=row.id, details={"reason": reason})
        return row

    async def _resolve_short_invite(self, session: AsyncSession, code: str) -> Employee:
        """Resolve a short public link code (prefix of the stored token
        hash) to its employee. Same expiry/single-use rules as full links."""
        code = (code or "").strip().lower()
        if not (16 <= len(code) <= 32 and all(c in "0123456789abcdef" for c in code)):
            raise HTTPException(status_code=403, detail="Invalid onboarding link")
        inv = (await session.execute(
            scope_select(
                select(EmployeeOnboardingInvitation).where(
                    EmployeeOnboardingInvitation.token_hash.like(f"{code}%"),
                    EmployeeOnboardingInvitation.revoked_at.is_(None),
                    EmployeeOnboardingInvitation.expires_at > utc_now(),
                ).order_by(EmployeeOnboardingInvitation.created_at.desc()),
                EmployeeOnboardingInvitation,
                allow_no_campus=True,
            )
        )).scalars().first()
        if inv is None:
            raise HTTPException(status_code=403, detail="This onboarding link has expired or was already used")
        row = guard_fetch_or_none(await session.get(Employee, inv.employee_id))
        if row is None:
            raise HTTPException(status_code=404, detail="Onboarding record not found")
        if _normalize_mobile(row.mobile_number) != _normalize_mobile(str(inv.phone or "")):
            raise HTTPException(status_code=403, detail="This onboarding link is no longer valid")
        if row.status == "inactive":
            raise HTTPException(status_code=403, detail="This employee record is inactive")
        # A used link reopens only while the submission is still editable
        # (submitted, awaiting admin approval) — after approval it locks.
        if inv.used_at is not None and row.onboarding_status != "submitted":
            raise HTTPException(status_code=403, detail="This onboarding link has expired or was already used")
        row._active_onboarding_invite = inv  # transient
        return row

    async def resolve_public_invite(self, session: AsyncSession, token: str) -> Employee:
        # Short tap-to-open codes (no "." signature separator) resolve via
        # the stored invitation hash prefix; legacy full signed tokens keep
        # working through the original signed path below.
        if "." not in (token or ""):
            return await self._resolve_short_invite(session, token)
        payload = _unsign(token)
        employee_id = payload.get("employee_id")
        institution_id = payload.get("institution_id")
        phone = payload.get("phone")
        row = guard_fetch_or_none(await session.get(Employee, employee_id))
        if row is None or row.institution_id != institution_id:
            raise HTTPException(status_code=404, detail="Onboarding record not found")
        if _normalize_mobile(row.mobile_number) != _normalize_mobile(str(phone or "")):
            raise HTTPException(status_code=403, detail="This onboarding link is no longer valid")
        if row.status == "inactive":
            raise HTTPException(status_code=403, detail="This employee record is inactive")
        inv = (await session.execute(
            scope_select(
                select(EmployeeOnboardingInvitation).where(
                    EmployeeOnboardingInvitation.employee_id == row.id,
                    EmployeeOnboardingInvitation.revoked_at.is_(None),
                    EmployeeOnboardingInvitation.expires_at > utc_now(),
                ).order_by(EmployeeOnboardingInvitation.created_at.desc()),
                EmployeeOnboardingInvitation,
                allow_no_campus=True,
            )
        )).scalars().first()
        if inv is None:
            raise HTTPException(status_code=403, detail="This onboarding link has expired or was already used")
        # Bind this exact token to the stored invitation: accept the current
        # sha256(token) scheme and the legacy sha256(full-url) scheme used
        # before the foundation-correction migration, for either known base.
        expected_hashes = {hashlib.sha256(token.encode("utf-8")).hexdigest()}
        bases = {"http://localhost:5173"}
        configured_base = (getattr(settings, "PUBLIC_APP_URL", None) or "").rstrip("/")
        if configured_base:
            bases.add(configured_base)
        for base in bases:
            expected_hashes.add(hashlib.sha256(f"{base}/onboard/employee/{token}".encode()).hexdigest())
        if inv.token_hash not in expected_hashes:
            raise HTTPException(status_code=403, detail="This onboarding link is no longer valid")
        # Used links reopen only while submitted (employee self-edit until
        # admin approval); approved/rejected submissions stay locked here.
        if inv.used_at is not None and row.onboarding_status != "submitted":
            raise HTTPException(status_code=403, detail="This onboarding link has expired or was already used")
        row._active_onboarding_invite = inv  # transient
        return row


    _PHOTO_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/webp"}
    _DOC_TYPES = _PHOTO_TYPES | {"application/pdf"}
    _EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".pdf"}

    _ONBOARDING_ALLOWED = {
        "dob", "gender", "blood_group", "marital_status", "photo_url", "personal_email",
        "address_line1", "address_line2", "city", "state_name", "postal_code", "country",
        "qualifications", "experience", "emergency_contacts", "skills", "documents", "notes",
    }

    def _apply_onboarding_fields(self, row: Employee, data: dict[str, Any]) -> None:
        for k, v in data.items():
            if k in self._ONBOARDING_ALLOWED:
                if isinstance(v, str) and not v.strip():
                    v = None
                if k == "dob":
                    v = self._parse_dob(v)
                setattr(row, k, v)
        skills = dict(row.skills or {}) if isinstance(row.skills, dict) else {}
        skills["declaration"] = {"accepted": True, "at": utc_now().isoformat()}
        row.skills = skills

    async def _store_employee_file(self, row: Employee, *, kind: str, filename: str, content_type: str, data: bytes, actor_label: str) -> dict[str, Any]:
        if kind not in ("photo", "document"):
            raise HTTPException(status_code=422, detail="kind must be photo or document")
        allowed_types = self._PHOTO_TYPES if kind == "photo" else self._DOC_TYPES
        max_bytes = 5 * 1024 * 1024 if kind == "photo" else 10 * 1024 * 1024
        ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in (filename or "") else ""
        ctype = (content_type or "").split(";")[0].strip().lower()
        if ext not in self._EXTENSIONS or ctype not in allowed_types:
            raise HTTPException(status_code=422, detail="File type not accepted. Use JPG/PNG/WebP" + (" or PDF for documents." if kind == "document" else " images for the photo."))
        if not data:
            raise HTTPException(status_code=422, detail="Empty file")
        if len(data) > max_bytes:
            raise HTTPException(status_code=422, detail=f"File exceeds the {max_bytes // (1024 * 1024)}MB limit")
        from app.services.storage.clamav_client import scan_bytes

        clean, verdict = await scan_bytes(data)
        if not clean:
            raise HTTPException(status_code=422, detail=f"File rejected by security scan ({verdict})")
        from app.services.storage.object_store import ObjectStoreUnavailableError, get_object_store

        key = f"employees/{row.institution_id}/{row.id}/{kind}/{secrets.token_hex(16)}{ext}"
        try:
            await get_object_store().put(key, data, ctype)
        except ObjectStoreUnavailableError as exc:
            raise HTTPException(status_code=503, detail="Document storage is not available right now. Please try again later.") from exc
        await AuditService.log_action(actor_id=actor_label, action_type="EMPLOYEE_DOCUMENT_UPLOADED", resource="employee", resource_id=row.id, details={"kind": kind, "size": len(data)})
        return {"storage_key": key, "name": filename, "kind": kind, "size": len(data), "content_type": ctype}

    async def submit_public_onboarding(self, session: AsyncSession, token: str, data: dict[str, Any]) -> Employee:
        row = await self.resolve_public_invite(session, token)
        if row.mobile_verified_at is None:
            raise HTTPException(status_code=403, detail="Verify your registered mobile number with the WhatsApp OTP before submitting onboarding details.")
        if data.get("declaration_accepted") is not True:
            raise HTTPException(status_code=422, detail="Declaration and consent must be accepted before submitting onboarding details.")
        # Mandatory supporting documents by role: the employee cannot submit
        # while any required upload is missing. Only files actually uploaded
        # for this employee (tenant-namespaced document keys) count — a
        # pasted photo URL or a fabricated storage key does not satisfy the
        # gate. Each required type matches by explicit doc_type, or by
        # filename keyword for legacy uploads.
        effective_documents = data.get("documents", row.documents)
        document_prefix = f"employees/{row.institution_id}/{row.id}/document/"
        valid_entries = [
            d for d in (effective_documents if isinstance(effective_documents, list) else [])
            if isinstance(d, dict) and str(d.get("storage_key") or "").startswith(document_prefix)
        ]

        def _doc_matches(entry: dict[str, Any], req_key: str, keywords: tuple[str, ...]) -> bool:
            if str(entry.get("doc_type") or "") == req_key:
                return True
            name = str(entry.get("name") or "").lower()
            return any(kw in name for kw in keywords)

        missing_documents = [
            label for req_key, label, keywords in _required_document_types(row)
            if not any(_doc_matches(entry, req_key, keywords) for entry in valid_entries)
        ]
        if missing_documents:
            raise HTTPException(status_code=422, detail=f"Please upload the required supporting document(s) before submitting onboarding: {', '.join(missing_documents)}.")
        # Per-page completeness gates (mirrors the wizard Next/Submit gating):
        # personal + address, one complete qualification, one complete
        # emergency contact, and every institution-required skills answer.
        def _eff(key: str) -> Any:
            return data.get(key, getattr(row, key))

        def _rows(key: str) -> list[dict[str, Any]]:
            raw = _eff(key) or []
            if not isinstance(raw, list):
                return []
            return [r for r in raw if isinstance(r, dict) and any(str(v or "").strip() for v in r.values())]

        def _txt(value: Any) -> str:
            return str(value or "").strip()

        def _phone_ok(value: Any) -> bool:
            digits = "".join(ch for ch in str(value or "") if ch.isdigit())
            return len(digits) == 10 or (len(digits) == 12 and digits.startswith("91"))

        missing_personal = [
            label for key, label in (
                ("dob", "Date of birth"), ("gender", "Gender"),
                ("address_line1", "Address line 1"), ("city", "City"), ("state_name", "State"),
            ) if not _txt(_eff(key))
        ]
        if missing_personal:
            raise HTTPException(status_code=422, detail=f"Please complete your personal details before submitting: {', '.join(missing_personal)}.")
        qual_rows = _rows("qualifications")
        if not qual_rows or any(
            not (_txt(r.get("qualification")) and _txt(r.get("institution")) and len(_txt(r.get("year"))) == 4 and _txt(r.get("year")).isdigit())
            for r in qual_rows
        ):
            raise HTTPException(status_code=422, detail="Please complete at least one qualification with qualification, institution and a 4-digit year (numbers only).")
        emerg_rows = _rows("emergency_contacts")
        if not emerg_rows or any(
            not (_txt(r.get("name")) and _txt(r.get("relationship")) and _phone_ok(r.get("phone")))
            for r in emerg_rows
        ):
            raise HTTPException(status_code=422, detail="Please complete at least one emergency contact with name, relationship and a valid 10-digit mobile number.")
        required_questions = (await session.execute(
            select(EmployeeOnboardingQuestion).where(
                EmployeeOnboardingQuestion.institution_id == row.institution_id,
                EmployeeOnboardingQuestion.required.is_(True),
                EmployeeOnboardingQuestion.is_active.is_(True),
            )
        )).scalars().all()
        effective_skills = _eff("skills") or {}
        if not isinstance(effective_skills, dict):
            effective_skills = {}
        missing_skills = [q.label for q in required_questions if effective_skills.get(q.key) in (None, "")]
        if missing_skills:
            raise HTTPException(status_code=422, detail=f"Please answer the required skills questions: {', '.join(missing_skills)}.")
        self._apply_onboarding_fields(row, data)
        row.onboarding_status = "submitted"
        row.onboarding_submitted_at = utc_now()
        inv = getattr(row, "_active_onboarding_invite", None)
        is_resubmission = bool(inv is not None and inv.used_at is not None)
        if inv is not None:
            inv.used_at = utc_now()
            session.add(inv)
        session.add(EmployeeEmploymentEvent(institution_id=row.institution_id, employee_id=row.id, event_type="ONBOARDING_SUBMITTED", actor_id=None, after_state={"onboarding_status": row.onboarding_status, "source": "public_link", "resubmission": is_resubmission}))
        await session.flush()
        await AuditService.log_action(actor_id="system", action_type="EMPLOYEE_ONBOARDING_SUBMITTED", resource="employee", resource_id=row.id, details={"source": "public_link", "resubmission": is_resubmission})
        return row

    async def upload_onboarding_file(self, session: AsyncSession, token: str, *, kind: str, filename: str, content_type: str, data: bytes) -> dict[str, Any]:
        row = await self.resolve_public_invite(session, token)
        if row.mobile_verified_at is None:
            raise HTTPException(status_code=403, detail="Verify your registered mobile number with the WhatsApp OTP before uploading files.")
        return await self._store_employee_file(row, kind=kind, filename=filename, content_type=content_type, data=data, actor_label="system")

    # ----- Masters CRUD (employment types / categories / designations) -----

    _MASTER_KINDS = {"employment_type", "category", "designation"}
    _MASTER_SEED_DEFAULTS: dict[str, list[str]] = {
        "employment_type": ["permanent", "contract", "temporary", "probation", "intern"],
        "category": ["faculty", "staff", "admin_staff", "support", "driver", "security", "housekeeping", "other"],
    }

    async def list_master_options(self, session: AsyncSession, *, kind: str | None = None, active_only: bool = False) -> list[EmployeeMasterOption]:
        institution_id = _require_tenant_id()
        stmt = scope_select(select(EmployeeMasterOption), EmployeeMasterOption).where(EmployeeMasterOption.institution_id == institution_id)
        if kind:
            if kind not in self._MASTER_KINDS:
                raise HTTPException(status_code=422, detail=f"Unknown master kind '{kind}'")
            stmt = stmt.where(EmployeeMasterOption.kind == kind)
        if active_only:
            stmt = stmt.where(EmployeeMasterOption.is_active.is_(True))
        stmt = stmt.order_by(EmployeeMasterOption.kind, EmployeeMasterOption.sort_order, EmployeeMasterOption.value)
        return list((await session.execute(stmt)).scalars().all())

    async def create_master_option(self, session: AsyncSession, *, kind: str, value: str, sort_order: int = 0, actor_id: str | None) -> EmployeeMasterOption:
        institution_id = _require_tenant_id()
        kind = (kind or "").strip()
        value = (value or "").strip()
        if kind not in self._MASTER_KINDS:
            raise HTTPException(status_code=422, detail=f"Unknown master kind '{kind}'")
        if not value:
            raise HTTPException(status_code=422, detail="Master value is required")
        existing = (await session.execute(scope_select(
            select(EmployeeMasterOption).where(EmployeeMasterOption.institution_id == institution_id, EmployeeMasterOption.kind == kind, EmployeeMasterOption.value == value),
            EmployeeMasterOption,
        ))).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(status_code=409, detail="This value already exists for this kind")
        row = EmployeeMasterOption(institution_id=institution_id, kind=kind, value=value, sort_order=int(sort_order or 0), is_active=True, created_by=actor_id)
        session.add(row)
        await session.flush()
        await AuditService.log_action(actor_id=actor_id or "system", action_type="EMPLOYEE_MASTER_CREATED", resource="employee_master_option", resource_id=row.id, details={"kind": kind, "value": value})
        return row

    async def set_master_option_active(self, session: AsyncSession, option_id: str, *, is_active: bool, actor_id: str | None) -> EmployeeMasterOption:
        institution_id = _require_tenant_id()
        row = guard_fetch_or_none((await session.scalars(scope_select(
            select(EmployeeMasterOption).where(EmployeeMasterOption.id == option_id, EmployeeMasterOption.institution_id == institution_id),
            EmployeeMasterOption,
        ))).first())
        if row is None:
            raise HTTPException(status_code=404, detail="Master option not found")
        row.is_active = bool(is_active)
        session.add(row)
        await session.flush()
        return row

    async def seed_master_defaults(self, session: AsyncSession, *, actor_id: str | None) -> list[EmployeeMasterOption]:
        created: list[EmployeeMasterOption] = []
        for kind, values in self._MASTER_SEED_DEFAULTS.items():
            for i, value in enumerate(values):
                try:
                    created.append(await self.create_master_option(session, kind=kind, value=value, sort_order=i, actor_id=actor_id))
                except HTTPException as exc:
                    if exc.status_code != 409:
                        raise
        return created

    # ----- Salary structures + statutory config (Phase 7 foundation) -----

    _CURRENCIES = {"INR", "USD", "EUR", "GBP", "AED", "SGD", "AUD", "CAD", "JPY", "CHF", "NZD", "ZAR"}

    def _validate_amounts(self, amounts: Any, label: str, *, required: bool) -> dict[str, float]:
        """Salary amounts are money paid out: finite numbers, zero or positive only."""
        import math

        if amounts is None and not required:
            return {}
        if not isinstance(amounts, dict) or (required and not amounts):
            raise HTTPException(status_code=422, detail=f"{label} are required")
        out: dict[str, float] = {}
        for k, v in (amounts or {}).items():
            key = str(k).strip()
            if not key:
                continue
            try:
                amount = float(v)
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=422, detail=f"{label} '{key}' must be a number") from exc
            if not math.isfinite(amount):
                raise HTTPException(status_code=422, detail=f"{label} '{key}' must be a finite number")
            if amount < 0:
                raise HTTPException(status_code=422, detail=f"{label} '{key}' cannot be negative — salary amounts start from 0")
            out[key] = round(amount, 2)
        return out

    def _validate_components(self, components: Any) -> dict[str, float]:
        out = self._validate_amounts(components, "Component", required=True)
        basic = float(out.get("basic") or 0)
        if basic <= 0:
            raise HTTPException(status_code=422, detail="Basic salary is required and must be greater than 0")
        if sum(out.values()) <= 0:
            raise HTTPException(status_code=422, detail="At least one earning component must be greater than 0")
        return out

    def _salary_out(self, row: EmployeeSalaryStructure) -> dict[str, Any]:
        components = {str(k): float(v) for k, v in (row.components or {}).items()}
        deductions = {str(k): float(v) for k, v in (getattr(row, "deductions", None) or {}).items()}
        return {
            "id": row.id,
            "employee_id": row.employee_id,
            "effective_from": row.effective_from.isoformat() if row.effective_from else None,
            "currency": row.currency,
            "components": components,
            "deductions": deductions,
            "deductions_total": round(sum(deductions.values()), 2),
            "gross": round(sum(components.values()), 2),
            "notes": row.notes,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }

    def _statutory_out(self, row: EmployeeStatutoryConfig | None) -> dict[str, Any] | None:
        if row is None:
            return None
        def _num(v: Any) -> float | None:
            return float(v) if v is not None else None
        return {
            "id": row.id,
            "effective_from": row.effective_from.isoformat() if row.effective_from else None,
            "pf_rate_percent": _num(row.pf_rate_percent),
            "pf_employer_rate_percent": _num(getattr(row, "pf_employer_rate_percent", None)),
            "pf_wage_ceiling": _num(row.pf_wage_ceiling),
            "pf_basis": row.pf_basis,
            "esi_wage_ceiling": _num(row.esi_wage_ceiling),
            "esi_employee_rate_percent": _num(row.esi_employee_rate_percent),
            "esi_employer_rate_percent": _num(row.esi_employer_rate_percent),
        }

    async def _statutory_for_date(self, session: AsyncSession, institution_id: str, on_date: date) -> EmployeeStatutoryConfig | None:
        stmt = scope_select(
            select(EmployeeStatutoryConfig).where(EmployeeStatutoryConfig.institution_id == institution_id, EmployeeStatutoryConfig.effective_from <= on_date),
            EmployeeStatutoryConfig,
        ).order_by(EmployeeStatutoryConfig.effective_from.desc())
        return (await session.execute(stmt)).scalars().first()

    def _statutory_estimate(self, structure: dict[str, Any], config: dict[str, Any] | None) -> dict[str, Any] | None:
        if config is None:
            return None
        components: dict[str, float] = structure.get("components") or {}
        gross = float(structure.get("gross") or 0)
        basis = config.get("pf_basis") or "basic"
        if basis == "gross":
            pf_wage_base = gross
        elif basis == "basic_da":
            pf_wage_base = float(components.get("basic", 0)) + float(components.get("da", 0))
        else:
            pf_wage_base = float(components.get("basic", 0))
        pf_ceiling = config.get("pf_wage_ceiling")
        pf_wage = min(pf_wage_base, float(pf_ceiling)) if pf_ceiling is not None else pf_wage_base
        pf_rate = config.get("pf_rate_percent")
        pf_er_rate = config.get("pf_employer_rate_percent")
        estimate: dict[str, Any] = {
            "pf_basis": basis,
            "pf_wage_base": round(pf_wage_base, 2),
            "pf_wage_capped": round(pf_wage, 2),
            "pf_employee": round(pf_wage * float(pf_rate) / 100, 2) if pf_rate is not None else None,
            "pf_employer": round(pf_wage * float(pf_er_rate if pf_er_rate is not None else pf_rate) / 100, 2) if (pf_er_rate is not None or pf_rate is not None) else None,
        }
        esi_ceiling = config.get("esi_wage_ceiling")
        esi_eligible = True if esi_ceiling is None else gross <= float(esi_ceiling)
        estimate["esi_eligible"] = esi_eligible
        esi_emp_rate = config.get("esi_employee_rate_percent")
        esi_er_rate = config.get("esi_employer_rate_percent")
        estimate["esi_employee"] = round(gross * float(esi_emp_rate) / 100, 2) if (esi_eligible and esi_emp_rate is not None) else (0.0 if not esi_eligible else None)
        estimate["esi_employer"] = round(gross * float(esi_er_rate) / 100, 2) if (esi_eligible and esi_er_rate is not None) else (0.0 if not esi_eligible else None)
        fixed_deductions = round(sum(float(v) for v in (structure.get("deductions") or {}).values()), 2)
        estimate["fixed_deductions"] = fixed_deductions
        if estimate["pf_employee"] is not None and estimate["esi_employee"] is not None:
            net = gross - estimate["pf_employee"] - estimate["esi_employee"] - fixed_deductions
            estimate["net_estimate"] = round(net, 2)
            estimate["net_annual"] = round(net * 12, 2)
        else:
            estimate["net_estimate"] = None
            estimate["net_annual"] = None
        if estimate["pf_employer"] is not None and estimate["esi_employer"] is not None:
            ctc = gross + estimate["pf_employer"] + estimate["esi_employer"]
            estimate["ctc_monthly"] = round(ctc, 2)
            estimate["ctc_annual"] = round(ctc * 12, 2)
        else:
            estimate["ctc_monthly"] = None
            estimate["ctc_annual"] = None
        estimate["gross_annual"] = round(gross * 12, 2)
        return estimate

    async def get_salary(self, session: AsyncSession, employee_id: str) -> dict[str, Any]:
        row = await self.get(session, employee_id)
        stmt = scope_select(
            select(EmployeeSalaryStructure).where(EmployeeSalaryStructure.employee_id == row.id, EmployeeSalaryStructure.institution_id == row.institution_id),
            EmployeeSalaryStructure,
        ).order_by(EmployeeSalaryStructure.effective_from.desc())
        structures = list((await session.execute(stmt)).scalars().all())
        structures_out = [self._salary_out(s) for s in structures]
        current = structures_out[0] if structures_out else None
        on_date = structures[0].effective_from if structures else utc_now().date()
        config_row = await self._statutory_for_date(session, row.institution_id or "", on_date)
        config = self._statutory_out(config_row)
        return {
            "employee_id": row.id,
            "current": current,
            "history": structures_out,
            "statutory_config": config,
            "estimate": self._statutory_estimate(current, config) if current else None,
            "estimate_note": None if config else "PF/ESI not configured for this institution yet — add statutory config in Employee Setup to enable estimates. No rates are hardcoded.",
        }

    async def set_salary(self, session: AsyncSession, employee_id: str, data: dict[str, Any], *, actor_id: str | None) -> dict[str, Any]:
        row = await self.get(session, employee_id)
        if row.status == "inactive":
            raise HTTPException(status_code=409, detail="Employee is inactive")
        effective_from_raw = data.get("effective_from")
        if isinstance(effective_from_raw, str) and effective_from_raw.strip():
            try:
                effective_from = date.fromisoformat(effective_from_raw.strip())
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="Invalid effective_from date") from exc
        elif isinstance(effective_from_raw, date):
            effective_from = effective_from_raw
        else:
            effective_from = utc_now().date()
        components = self._validate_components(data.get("components"))
        deductions = self._validate_amounts(data.get("deductions"), "Deduction", required=False)
        currency = str(data.get("currency") or "INR").strip().upper()
        if currency not in self._CURRENCIES:
            raise HTTPException(status_code=422, detail=f"Unsupported currency '{currency}'. Pick one from the currency list.")
        existing = (await session.execute(scope_select(
            select(EmployeeSalaryStructure).where(EmployeeSalaryStructure.employee_id == row.id, EmployeeSalaryStructure.effective_from == effective_from),
            EmployeeSalaryStructure,
        ))).scalar_one_or_none()
        if existing is not None:
            existing.components = components
            existing.deductions = deductions
            existing.currency = currency
            existing.notes = data.get("notes")
            session.add(existing)
            structure_row = existing
        else:
            structure_row = EmployeeSalaryStructure(
                institution_id=row.institution_id, employee_id=row.id, effective_from=effective_from,
                currency=currency, components=components, deductions=deductions, notes=data.get("notes"), created_by=actor_id,
            )
            session.add(structure_row)
        session.add(EmployeeEmploymentEvent(institution_id=row.institution_id, employee_id=row.id, event_type="SALARY_UPDATED", actor_id=actor_id, after_state={"effective_from": effective_from.isoformat(), "currency": currency, "gross": round(sum(components.values()), 2)}))
        await session.flush()
        await AuditService.log_action(actor_id=actor_id or "system", action_type="EMPLOYEE_SALARY_UPDATED", resource="employee", resource_id=row.id, details={"effective_from": effective_from.isoformat(), "currency": currency})
        return await self.get_salary(session, employee_id)

    async def list_statutory_configs(self, session: AsyncSession) -> list[dict[str, Any]]:
        institution_id = _require_tenant_id()
        stmt = scope_select(select(EmployeeStatutoryConfig), EmployeeStatutoryConfig).where(EmployeeStatutoryConfig.institution_id == institution_id).order_by(EmployeeStatutoryConfig.effective_from.desc())
        return [self._statutory_out(r) for r in (await session.execute(stmt)).scalars().all()]

    async def upsert_statutory_config(self, session: AsyncSession, data: dict[str, Any], *, actor_id: str | None) -> dict[str, Any]:
        institution_id = _require_tenant_id()
        effective_raw = data.get("effective_from")
        if not isinstance(effective_raw, str) or not effective_raw.strip():
            raise HTTPException(status_code=422, detail="effective_from is required")
        try:
            effective_from = date.fromisoformat(effective_raw.strip())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid effective_from date") from exc

        def _num_field(key: str) -> float | None:
            v = data.get(key)
            if v is None or (isinstance(v, str) and not v.strip()):
                return None
            try:
                f = float(v)
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=422, detail=f"{key} must be a number") from exc
            if f < 0:
                raise HTTPException(status_code=422, detail=f"{key} cannot be negative")
            return f

        basis = str(data.get("pf_basis") or "basic").strip()
        if basis not in ("basic", "basic_da", "gross"):
            raise HTTPException(status_code=422, detail="pf_basis must be basic, basic_da or gross")
        existing = (await session.execute(scope_select(
            select(EmployeeStatutoryConfig).where(EmployeeStatutoryConfig.institution_id == institution_id, EmployeeStatutoryConfig.effective_from == effective_from),
            EmployeeStatutoryConfig,
        ))).scalar_one_or_none()
        values = {
            "pf_rate_percent": _num_field("pf_rate_percent"),
            "pf_employer_rate_percent": _num_field("pf_employer_rate_percent"),
            "pf_wage_ceiling": _num_field("pf_wage_ceiling"),
            "pf_basis": basis,
            "esi_wage_ceiling": _num_field("esi_wage_ceiling"),
            "esi_employee_rate_percent": _num_field("esi_employee_rate_percent"),
            "esi_employer_rate_percent": _num_field("esi_employer_rate_percent"),
        }
        if existing is not None:
            for k, v in values.items():
                setattr(existing, k, v)
            existing.updated_at = utc_now()
            session.add(existing)
            row = existing
        else:
            row = EmployeeStatutoryConfig(institution_id=institution_id, effective_from=effective_from, created_by=actor_id, **values)
            session.add(row)
        await session.flush()
        await AuditService.log_action(actor_id=actor_id or "system", action_type="EMPLOYEE_STATUTORY_CONFIG_UPDATED", resource="employee_statutory_config", resource_id=row.id, details={"effective_from": effective_from.isoformat()})
        return self._statutory_out(row)  # type: ignore[return-value]

    # ----- Employee <-> login user linking (D4 Option A) -----

    async def list_linkable_users(self, session: AsyncSession, *, q: str | None = None) -> list[dict[str, Any]]:
        """Tenant users not yet linked to any employee, for the link dropdown."""
        institution_id = _require_tenant_id()
        linked_subq = (
            select(Employee.user_id)
            .where(Employee.institution_id == institution_id, Employee.user_id.is_not(None))
            .subquery()
        )
        stmt = scope_select(select(User), User).where(
            User.institution_id == institution_id,
            User.id.notin_(select(linked_subq)),
        )
        if q and q.strip():
            like = f"%{q.strip()}%"
            stmt = stmt.where(or_(User.name.ilike(like), User.email.ilike(like)))
        stmt = stmt.order_by(User.name).limit(50)
        rows = list((await session.execute(stmt)).scalars().all())
        return [{"id": u.id, "name": u.name, "email": u.email, "role": u.role} for u in rows]

    async def link_user(self, session: AsyncSession, employee_id: str, user_id: str, *, actor_id: str | None) -> Employee:
        from sqlalchemy.exc import IntegrityError

        row = await self.get(session, employee_id)
        if row.status == "inactive":
            raise HTTPException(status_code=409, detail="Employee is inactive")
        target_id = (user_id or "").strip()
        if not target_id:
            raise HTTPException(status_code=422, detail="user_id is required")
        if row.user_id == target_id:
            return row  # already linked to this user — idempotent
        target = (await session.execute(scope_select(
            select(User).where(User.id == target_id, User.institution_id == row.institution_id),
            User,
        ))).scalar_one_or_none()
        if target is None:
            raise HTTPException(status_code=404, detail="User not found in this institution")
        conflict = (await session.execute(scope_select(
            select(Employee.id).where(Employee.institution_id == row.institution_id, Employee.user_id == target_id, Employee.id != row.id),
            Employee,
        ))).scalar_one_or_none()
        if conflict is not None:
            raise HTTPException(status_code=409, detail="This login account is already linked to another employee")
        before_user_id = row.user_id
        row.user_id = target_id
        row.updated_by = actor_id
        session.add(EmployeeEmploymentEvent(institution_id=row.institution_id, employee_id=row.id, event_type="USER_LINKED", actor_id=actor_id, before_state={"user_id": before_user_id}, after_state={"user_id": target_id}))
        try:
            await session.flush()
        except IntegrityError as exc:
            await session.rollback()
            raise HTTPException(status_code=409, detail="This login account is already linked to another employee") from exc
        await AuditService.log_action(actor_id=actor_id or "system", action_type="EMPLOYEE_USER_LINKED", resource="employee", resource_id=row.id, details={"before_user_id": before_user_id, "after_user_id": target_id})
        return row

    async def unlink_user(self, session: AsyncSession, employee_id: str, *, actor_id: str | None) -> Employee:
        row = await self.get(session, employee_id)
        if not row.user_id:
            raise HTTPException(status_code=409, detail="Employee is not linked to a login account")
        before_user_id = row.user_id
        row.user_id = None
        row.updated_by = actor_id
        session.add(EmployeeEmploymentEvent(institution_id=row.institution_id, employee_id=row.id, event_type="USER_UNLINKED", actor_id=actor_id, before_state={"user_id": before_user_id}, after_state={"user_id": None}))
        await session.flush()
        await AuditService.log_action(actor_id=actor_id or "system", action_type="EMPLOYEE_USER_UNLINKED", resource="employee", resource_id=row.id, details={"before_user_id": before_user_id})
        return row

    # ----- Attendance summary derived from existing infra (Phase 5) -----

    async def attendance_summary(self, session: AsyncSession, employee_id: str, *, from_date: date | None = None, to_date: date | None = None) -> dict[str, Any]:
        """Derive an employee attendance summary from existing tables.

        Existing attendance is student-centric: AttendanceSession.faculty_id is
        the conducting teacher (a user), AttendanceRecord is per student, and
        LeaveRequest.faculty_id references a user. Employees link to users
        optionally via user_id. When linked, we summarize sessions conducted
        and leave requests for that user; otherwise we report honestly that
        no derivation is available. No second attendance system is created.
        """
        from app.models.attendance_session import AttendanceSession
        from app.models.leave_request import LeaveRequest

        row = await self.get(session, employee_id)
        base: dict[str, Any] = {
            "employee_id": row.id,
            "linked_user_id": row.user_id,
            "linked": bool(row.user_id),
            "sessions_conducted_total": 0,
            "sessions_by_status": {},
            "leaves_total": 0,
            "leaves_by_status": {},
            "leave_days_by_status": {},
            "recent_leaves": [],
            "message": None,
        }
        if not row.user_id:
            base["message"] = "This employee is not linked to a login user account, so existing attendance/leave records cannot be derived for them. Link a user account to enable the summary — no data is fabricated here."
            return base
        # SQL-level aggregation (D7): counts/sums in the database, not Python loops
        # over every session/leave row. Only the 10 most recent leaves are fetched.
        sess_stmt = scope_select(
            select(AttendanceSession.status, func.count()).where(AttendanceSession.faculty_id == row.user_id).group_by(AttendanceSession.status),
            AttendanceSession,
        )
        if from_date:
            sess_stmt = sess_stmt.where(AttendanceSession.created_at >= from_date)
        if to_date:
            sess_stmt = sess_stmt.where(AttendanceSession.created_at < (to_date + timedelta(days=1)))
        by_status: dict[str, int] = {str(st): int(cnt) for st, cnt in (await session.execute(sess_stmt)).all()}
        base["sessions_conducted_total"] = sum(by_status.values())
        base["sessions_by_status"] = by_status

        leave_where = [LeaveRequest.faculty_id == row.user_id]
        if from_date:
            leave_where.append(LeaveRequest.to_date >= from_date)
        if to_date:
            leave_where.append(LeaveRequest.from_date <= to_date)
        agg_stmt = scope_select(
            select(LeaveRequest.status, func.count(), func.coalesce(func.sum(LeaveRequest.days), 0))
            .where(*leave_where)
            .group_by(LeaveRequest.status),
            LeaveRequest,
        )
        leave_by_status: dict[str, int] = {}
        days_by_status: dict[str, int] = {}
        for st, cnt, days_sum in (await session.execute(agg_stmt)).all():
            leave_by_status[str(st)] = int(cnt)
            days_by_status[str(st)] = int(days_sum or 0)
        base["leaves_total"] = sum(leave_by_status.values())
        base["leaves_by_status"] = leave_by_status
        base["leave_days_by_status"] = days_by_status

        recent_stmt = scope_select(select(LeaveRequest), LeaveRequest).where(*leave_where).order_by(LeaveRequest.created_at.desc()).limit(10)
        leaves = list((await session.execute(recent_stmt)).scalars().all())
        base["recent_leaves"] = [
            {
                "id": lv.id,
                "leave_type": lv.leave_type,
                "from_date": lv.from_date.isoformat() if lv.from_date else None,
                "to_date": lv.to_date.isoformat() if lv.to_date else None,
                "days": lv.days,
                "status": lv.status,
                "reason": lv.reason,
            }
            for lv in leaves
        ]
        return base

    @staticmethod
    def onboarding_progress(row: Employee) -> tuple[int, dict[str, bool]]:
        """Profile-completeness progress, mirroring admissions onboarding_tabs.

        Eight sections, equal weight. Identity (name captured at enrollment
        plus a verified mobile) is the first enrollment milestone, so a
        just-verified employee already shows progress in the directory.
        Experience is intentionally excluded (optional career history, not
        required onboarding content).
        """
        skills = row.skills if isinstance(row.skills, dict) else {}
        tabs: dict[str, bool] = {
            "identity": bool((row.first_name or row.display_name) and row.mobile_verified_at),
            "personal": bool(row.dob and row.gender),
            "address": bool(row.address_line1 and row.city and row.state_name),
            "qualifications": bool(row.qualifications),
            "emergency": bool(row.emergency_contacts),
            "skills": bool([k for k in skills.keys() if k != "declaration"]),
            "documents": bool(row.documents),
            "photo": bool(row.photo_url),
        }
        pct = round(sum(1 for v in tabs.values() if v) / len(tabs) * 100)
        return pct, tabs

    def to_out(self, row: Employee) -> dict[str, Any]:
        progress_pct, progress_tabs = self.onboarding_progress(row)
        return {
            "id": row.id,
            "institution_id": row.institution_id,
            "employee_code": row.employee_code,
            "official_email": row.official_email,
            "user_id": row.user_id,
            "first_name": row.first_name,
            "middle_name": row.middle_name,
            "last_name": row.last_name,
            "display_name": row.display_name,
            "dob": row.dob,
            "gender": row.gender,
            "blood_group": row.blood_group,
            "marital_status": row.marital_status,
            "photo_url": row.photo_url,
            # Raw mobile deliberately omitted from API output (D3); masked only.
            "mobile_masked": _mask_mobile(row.mobile_number),
            "personal_email": row.personal_email,
            "address_line1": row.address_line1,
            "address_line2": row.address_line2,
            "city": row.city,
            "state_name": row.state_name,
            "postal_code": row.postal_code,
            "country": row.country,
            "date_of_joining": row.date_of_joining,
            "department_id": row.department_id,
            "designation": row.designation,
            "hierarchy": row.hierarchy,
            "branch": row.branch,
            "branch_group": row.branch_group,
            "reporting_manager_user_id": row.reporting_manager_user_id,
            "employment_type": row.employment_type,
            "employee_category": row.employee_category,
            "system_role": row.system_role,
            "aadhaar_last4": row.aadhaar_last4,
            "mobile_verified_at": row.mobile_verified_at,
            "status": row.status,
            "onboarding_status": row.onboarding_status,
            "onboarding_progress": progress_pct,
            "onboarding_tabs": progress_tabs,
            "is_active": row.is_active,
            "deactivated_at": row.deactivated_at,
            "deactivation_reason": row.deactivation_reason,
            "qualifications": row.qualifications,
            "experience": row.experience,
            "emergency_contacts": row.emergency_contacts,
            "skills": row.skills,
            "documents": row.documents,
            "notes": row.notes,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }

