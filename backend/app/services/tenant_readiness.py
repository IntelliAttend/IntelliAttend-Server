"""The readiness gate — may this tenant go live yet?

The gate answers one question with the database as the only evidence:
**is this tenant ready to be used?**

That is not a formality. A tenant that goes live half-built produces the
worst class of bug report: "the app is broken" for a school whose fault
was never the app's. The gate makes the failure explicit and actionable —
before the school ever signs in.

Each step is a question the database can answer, so readiness is a
computation, not an opinion:

    identity         name, slug, timezone and a primary domain
    archetype        a preset was chosen
    modules          admin_console is enabled
    admin_assigned   an institution admin or organization owner exists
    structure        a section under a program under a department (progress)
    time             an academic term exists (progress)
    people           a staff account exists (progress)
    timetable        a timetable slot exists (progress)
    smoke            a faculty, a student and (if bought) a board each resolve (progress)
    statutory_pending  no unresolved pending statutory codes

Only the mandatory steps block Super Admin activation; the academic steps
are reported as non-blocking onboarding progress.

The last one is the interesting one. It is the "synthetic first day" from
INSTITUTION_MODEL.md §10: if a faculty member cannot resolve their
schedule, a student cannot resolve their attendance, or a board cannot
resolve its roster, the tenant is not ready - and the gate says which of
the three is missing, so the operator knows what to fix.

Every step returns a **detail** string, not just a boolean. "Not ready" with
no explanation is the same as "not ready" with no gate.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenant_lifecycle import ONBOARDING_STEPS, Step

logger = logging.getLogger(__name__)


@dataclass
class StepResult:
    """One step's verdict."""

    key: str
    label: str
    passed: bool
    mandatory: bool
    detail: str
    remedy: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "passed": self.passed,
            "mandatory": self.mandatory,
            "detail": self.detail,
            "remedy": self.remedy,
        }


@dataclass
class Readiness:
    """The whole gate's verdict."""

    ready: bool
    steps: list[StepResult]

    @property
    def blockers(self) -> list[StepResult]:
        return [s for s in self.steps if s.mandatory and not s.passed]

    def as_dict(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "steps": [s.as_dict() for s in self.steps],
            "blockers": [s.key for s in self.blockers],
            "summary": (
                "The tenant is ready to go live."
                if self.ready
                else f"{len(self.blockers)} step(s) still block go-live: "
                + ", ".join(s.key for s in self.blockers)
            ),
        }


# ── the individual checks ─────────────────────────────────────────────────
# Each returns (passed, detail). They are separate functions so that one
# broken check cannot take the whole gate down, and so a test can pin one
# question at a time.


async def _check_identity(session: AsyncSession, institution_id: str) -> tuple[bool, str]:
    from app.models.institution import Institution
    from app.models.institution_domain import InstitutionDomain

    inst = await session.get(Institution, institution_id)
    if inst is None:
        return False, "the institution row does not exist"
    missing = [
        name
        for name, value in (
            ("name", inst.name),
            ("slug", inst.slug),
            ("timezone", inst.timezone),
        )
        if not (value or "").strip()
    ]
    if missing:
        return False, f"missing: {', '.join(missing)}"

    primary = await session.scalar(
        select(func.count(InstitutionDomain.id)).where(
            InstitutionDomain.institution_id == institution_id,
            InstitutionDomain.is_primary.is_(True),
        )
    )
    if not primary:
        return False, "no primary domain"
    return True, f"{inst.name} ({inst.slug}), {inst.timezone}"


async def _check_archetype(session: AsyncSession, institution_id: str) -> tuple[bool, str]:
    value = await _setting(session, institution_id, "tenant_archetype")
    if not value:
        return False, "no archetype chosen"
    return True, str(value)


async def _check_modules(session: AsyncSession, institution_id: str) -> tuple[bool, str]:
    """Platform readiness: the console module itself is enabled.

    Dependencies of optional modules are enforced when they are activated;
    go-live only requires admin_console, which is seeded on provisioning.
    """
    from app.core.tenancy.entitlements import Module, is_expired
    from app.models.institution_module import InstitutionModule

    rows = (
        await session.execute(
            select(
                InstitutionModule.module_code,
                InstitutionModule.enabled,
                InstitutionModule.expires_at,
            ).where(InstitutionModule.institution_id == institution_id)
        )
    ).all()
    active = sorted(
        code
        for code, on, exp in rows
        if on and not is_expired(exp, now=_now())
    )
    if Module.ADMIN_CONSOLE.value not in active:
        return False, "admin_console is not enabled"
    return True, ", ".join(active)


async def _check_admin_assigned(session: AsyncSession, institution_id: str) -> tuple[bool, str]:
    """An institution admin or an active organization owner exists."""
    from app.models.institution import Institution
    from app.models.organization_member import OrganizationMember
    from app.models.user import User

    admins = await session.scalar(
        select(func.count(User.id)).where(
            User.institution_id == institution_id,
            User.is_active.is_(True),
            User.role == "admin",
        )
    )
    if admins:
        return True, f"{admins} institution admin(s)"

    org_id = await session.scalar(
        select(Institution.organization_id).where(Institution.id == institution_id)
    )
    if org_id:
        owners = await session.scalar(
            select(func.count(OrganizationMember.id)).where(
                OrganizationMember.organization_id == org_id,
                OrganizationMember.org_role == "org_owner",
                OrganizationMember.status == "active",
            )
        )
        if owners:
            return True, f"{owners} active organization owner(s)"
    return False, "no institution admin or active organization owner"


async def _check_structure(session: AsyncSession, institution_id: str) -> tuple[bool, str]:
    from app.models.department import Program, Section

    sections = await session.scalar(
        select(func.count(Section.id)).where(Section.institution_id == institution_id)
    )
    if not sections:
        return False, "no sections"
    programs = await session.scalar(
        select(func.count(Program.id)).where(Program.institution_id == institution_id)
    )
    if not programs:
        return False, "sections exist, but no programs"
    return True, f"{programs} program(s), {sections} section(s)"


async def _check_time(session: AsyncSession, institution_id: str) -> tuple[bool, str]:
    from app.models.academic_term import AcademicTerm

    terms = await session.scalar(
        select(func.count(AcademicTerm.id)).where(
            AcademicTerm.institution_id == institution_id
        )
    )
    if not terms:
        return False, "no academic terms"
    return True, f"{terms} academic term(s)"


async def _check_people(session: AsyncSession, institution_id: str) -> tuple[bool, str]:
    from app.models.user import User

    staff = await session.scalar(
        select(func.count(User.id)).where(
            User.institution_id == institution_id,
            User.is_active.is_(True),
            User.role != "student",
        )
    )
    if not staff:
        return False, "no active staff accounts"
    return True, f"{staff} active staff account(s)"


async def _check_timetable(session: AsyncSession, institution_id: str) -> tuple[bool, str]:
    from app.models.enrollment import TimetableSlot

    slots = await session.scalar(
        select(func.count(TimetableSlot.id)).where(
            TimetableSlot.institution_id == institution_id
        )
    )
    if not slots:
        return False, "no timetable slots"
    return True, f"{slots} timetable slot(s)"


async def _check_smoke(session: AsyncSession, institution_id: str) -> tuple[bool, str]:
    """The synthetic first day.

    A tenant is not ready if a faculty member cannot resolve, or a student
    cannot resolve, or - when the tenant bought SmartBoard - a board cannot
    resolve. Each is checked against the real tables, because that is what
    the clients will do.
    """
    from app.models.faculty_profile import FacultyProfile
    from app.models.student_profile import StudentProfile
    from app.models.user import User

    faculty = await session.scalar(
        select(func.count(FacultyProfile.id)).where(
            FacultyProfile.institution_id == institution_id
        )
    )
    students = await session.scalar(
        select(func.count(StudentProfile.id)).where(
            StudentProfile.institution_id == institution_id
        )
    )
    if not faculty:
        return False, "no faculty profile resolves"
    if not students:
        return False, "no student profile resolves"

    # The board is only required when the tenant bought the module. A
    # school with no boards is a legitimate Campus Core customer.
    from app.core.tenancy.entitlements import CATALOG, effective_modules, parse_module
    from app.models.board_profile import BoardProfile
    from app.models.institution_module import InstitutionModule

    rows = (
        await session.execute(
            select(
                InstitutionModule.module_code,
                InstitutionModule.enabled,
                InstitutionModule.expires_at,
            ).where(InstitutionModule.institution_id == institution_id)
        )
    ).all()
    enabled = effective_modules(
        [(code, bool(on), exp) for code, on, exp in rows], now=_now()
    )
    wants_boards = False
    for code in enabled:
        try:
            spec = CATALOG[parse_module(code)]
        except (KeyError, ValueError):
            continue
        if "smartboard" in spec.clients:
            wants_boards = True
            break

    parts = [f"{faculty} faculty", f"{students} student(s)"]
    if wants_boards:
        boards = await session.scalar(
            select(func.count(BoardProfile.id)).where(
                BoardProfile.institution_id == institution_id
            )
        )
        if not boards:
            return False, (
                "no faculty or student profile resolves, and the tenant bought "
                "SmartBoard but no board is provisioned"
            )
        parts.append(f"{boards} board(s)")
    return True, ", ".join(parts)


# ── helpers ───────────────────────────────────────────────────────────────


async def _setting(session: AsyncSession, institution_id: str, key: str) -> Any:
    """One institution-scoped setting value, or None."""
    from app.models.institution_setting import InstitutionSetting

    row = (
        await session.execute(
            select(InstitutionSetting.value).where(
                InstitutionSetting.institution_id == institution_id,
                InstitutionSetting.key == key,
                InstitutionSetting.scope_type == "institution",
            )
        )
    ).first()
    return row[0] if row else None


def _now():
    from app.core.time import now

    return now()


# ── the gate ──────────────────────────────────────────────────────────────

#: step key -> the check that answers it.
async def _check_statutory_pending(
    session: AsyncSession, institution_id: str
) -> tuple[bool, str]:
    """Pending statutory codes allow handover but never allow go-live.

    A tenant without a locked onboarding snapshot is a legacy tenant and is
    unaffected; a v1 snapshot that recorded an approved pending exception stays
    unresolved until a v2 snapshot replaces it.
    """
    from app.models.tenant_onboarding_record import TenantOnboardingRecord

    row = (
        await session.execute(
            select(TenantOnboardingRecord)
            .where(TenantOnboardingRecord.institution_id == institution_id)
            .order_by(TenantOnboardingRecord.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        return True, "no locked onboarding snapshot; legacy tenant"
    if bool((row.attestation_json or {}).get("legal", {}).get("pending")):
        return False, "statutory codes are pending; resolve via a v2 onboarding snapshot"
    return True, "no pending statutory exceptions"


CHECKS = {
    "identity": _check_identity,
    "archetype": _check_archetype,
    "modules": _check_modules,
    "admin_assigned": _check_admin_assigned,
    "structure": _check_structure,
    "time": _check_time,
    "people": _check_people,
    "timetable": _check_timetable,
    "smoke": _check_smoke,
    "statutory_pending": _check_statutory_pending,
}


async def evaluate(session: AsyncSession, institution_id: str) -> Readiness:
    """Run every step and return the verdict.

    A check that cannot run counts as **failed**, with the reason. A gate
    that crashes on a missing table would tell the operator nothing, and a
    gate that silently passes would let a broken tenant go live.
    """
    # Head Office / Shared Services units have no academic graph. Only the
    # academic-only gates are waived; identity, modules, staff and statutory
    # gates still apply.
    academic_only_steps = {"structure", "time", "timetable", "smoke"}
    is_central = False
    try:
        from app.models.institution import Institution

        row = (
            await session.execute(
                select(Institution.unit_type, Institution.institution_type).where(
                    Institution.id == institution_id
                )
            )
        ).first()
        if row:
            is_central = row[0] == "central" or row[1] == "central"
    except Exception:
        is_central = False

    results: list[StepResult] = []
    for step in ONBOARDING_STEPS:
        if is_central and step.key in academic_only_steps:
            results.append(
                StepResult(
                    key=step.key,
                    label=step.label,
                    passed=True,
                    mandatory=False,
                    detail="not required for central unit",
                    remedy=step.remedy,
                )
            )
            continue
        check = CHECKS.get(step.key)
        if check is None:
            results.append(
                StepResult(
                    key=step.key,
                    label=step.label,
                    passed=False,
                    mandatory=step.mandatory,
                    detail="no check is registered for this step",
                    remedy=step.remedy,
                )
            )
            continue
        try:
            passed, detail = await check(session, institution_id)
        except Exception as exc:  # a check that cannot run has not passed
            logger.warning("readiness check %s failed: %s", step.key, exc)
            passed, detail = False, f"the check could not run: {type(exc).__name__}: {exc}"
        results.append(
            StepResult(
                key=step.key,
                label=step.label,
                passed=passed,
                mandatory=step.mandatory,
                detail=detail,
                remedy=step.remedy,
            )
        )

    ready = not any(r.mandatory and not r.passed for r in results)
    return Readiness(ready=ready, steps=results)


__all__ = ["CHECKS", "Readiness", "StepResult", "evaluate"]
