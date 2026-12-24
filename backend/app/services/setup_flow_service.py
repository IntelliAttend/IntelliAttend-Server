"""Institution setup as a branching, dependency-ordered flow.

Step 1 selects the institution type. Every later step is generated from that
choice — a school, a coaching centre and a college do not share a checklist.
A step is complete only when real data exists (a database row or a validated
setting); nothing here is inferred from a label. Later steps stay locked
until the previous step in the same branch is saved.

The step catalogue is data so the UI can render it without owning business
rules. Counts are computed tenant-scoped from authoritative tables.
"""

from __future__ import annotations

from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings import resolve_setting
from app.core.tenancy.repository import scope_select
from app.models.accounts import Account, AccountHead, AccountsSettings, PayeeType
from app.models.academic_term import AcademicTerm
from app.models.admission import Admission
from app.models.admission_batch import AdmissionBatch
from app.models.campus import Campus
from app.models.department import Course, Department, Program, Section
from app.models.exam_series import ExamSeries
from app.models.faculty_profile import FacultyProfile
from app.models.fee import FeeFirm, FeeHead, FeeStructure
from app.models.institution import Institution
from app.models.stores import StoreItem
from app.models.tenant_onboarding_record import TenantOnboardingRecord
from app.models.user import User

# One definition per step. `source` is the authority used for completion:
#   setting:<key>   a non-empty validated institution setting
#   count:<model>   a tenant-scoped row count
#   onboarding      a locked statutory code in the onboarding snapshot
#   enrollment      admissions created through the admissions flow
STEP_CATALOGUE: Final[dict[str, dict[str, Any]]] = {
    "type_kind": {
        "label": "Institution type & kind",
        "detail": "Choose what you are and save it; the following steps are built from this choice.",
        "source": "setting:institution_subtype",
        "href": "/dashboard/academic/settings#setup-step-1",
        "control": "settings",
    },
    "levels": {
        "label": "Levels you serve",
        "detail": "UDISE+ school categories or AISHE programme levels — the class/level ranges you actually run.",
        "source": "setting:institution_bands",
        "href": "/dashboard/academic/settings#identity-levels",
        "control": "settings",
    },
    "class_levels": {
        "label": "Classes / years you teach",
        "detail": "Your own ordered class levels — Class 10, Inter I, 1st Year — per program where needed.",
        "source": "setting:class_levels",
        "href": "/dashboard/academic/settings#class-levels",
        "control": "settings",
    },
    "calendar": {
        "label": "Academic year & terms",
        "detail": "The session dates that all admissions, fees and attendance hang from.",
        "source": "count:AcademicTerm",
        "href": "/dashboard/academic/structure?tab=terms",
        "control": "link",
    },
    "campuses": {
        "label": "Campuses & blocks",
        "detail": "Sites you operate from and the blocks/infrastructure you have named.",
        "source": "count:Campus",
        "href": "/dashboard/academic/structure?tab=campuses",
        "control": "link",
    },
    "departments": {
        "label": "Departments / wings",
        "detail": "The units that own your courses and staff.",
        "source": "count:Department",
        "href": "/dashboard/academic/structure?tab=departments",
        "control": "link",
    },
    "classes": {
        "label": "Classes / programmes",
        "detail": "Classes or programmes, depending on your institution type.",
        "source": "count:Program",
        "href": "/dashboard/academic/structure?tab=programs",
        "control": "link",
    },
    "batches": {
        "label": "Intake batches",
        "detail": "Cohorts with their admission year, timing and capacity.",
        "source": "count:AdmissionBatch",
        "href": "/dashboard/academic/structure?tab=batches",
        "control": "link",
    },
    "sections": {
        "label": "Sections / class groups",
        "detail": "Where students are placed; only shown when your courses need sections.",
        "source": "count:Section",
        "href": "/dashboard/academic/structure?tab=sections",
        "control": "link",
    },
    "subjects": {
        "label": "Subjects / courses",
        "detail": "What is taught, mapped to classes or programmes.",
        "source": "count:Course",
        "href": "/dashboard/academic/structure?tab=subjects",
        "control": "link",
    },
    "staff": {
        "label": "Faculty & staff",
        "detail": "The people assigned to departments, subjects and class groups.",
        "source": "count:FacultyProfile",
        "href": "/dashboard/academic/faculty",
        "control": "link",
    },
    "affiliation": {
        "label": "Affiliation & recognitions",
        "detail": "Board/AISHE/AICTE affiliation facts locked at onboarding.",
        "source": "onboarding",
        "href": "/dashboard/academic/settings#identity-levels",
        "control": "link",
    },
    "fees": {
        "label": "Fee structures & heads",
        "detail": "Fee heads and structures for your courses and categories.",
        "source": "count:FeeStructure",
        "href": "/dashboard/academic/fees",
        "control": "link",
    },
    "tests": {
        "label": "Test series",
        "detail": "Test patterns and series used by coaching batches.",
        "source": "count:ExamSeries",
        "href": "/dashboard/academic/exams",
        "control": "link",
    },
    "admissions": {
        "label": "Admissions",
        "detail": "Students enter through the admissions flow; the setup loop then closes.",
        "source": "count:Admission",
        "href": "/dashboard/academic/admissions",
        "control": "link",
    },
}

#: Each branch is an ordered list of catalogue keys. The order encodes the
#: dependency: step N must be saved before step N+1 is offered.
FLOW_BY_TYPE: Final[dict[str, tuple[str, ...]]] = {
    "k12": (
        "type_kind", "levels", "class_levels", "calendar", "campuses", "classes", "sections",
        "subjects", "staff", "fees", "admissions",
    ),
    "coaching": (
        "type_kind", "levels", "class_levels", "calendar", "campuses", "classes", "batches",
        "subjects", "staff", "fees", "tests", "admissions",
    ),
    "college": (
        "type_kind", "affiliation", "levels", "class_levels", "calendar", "departments",
        "classes", "batches", "sections", "subjects", "staff", "fees", "admissions",
    ),
    "university": (
        "type_kind", "affiliation", "levels", "class_levels", "calendar", "departments",
        "classes", "batches", "sections", "subjects", "staff", "fees", "admissions",
    ),
}

_COUNT_MODELS: Final[dict[str, Any]] = {
    "AcademicTerm": AcademicTerm,
    "Campus": Campus,
    "Department": Department,
    "Program": Program,
    "AdmissionBatch": AdmissionBatch,
    "Section": Section,
    "Course": Course,
    "FacultyProfile": FacultyProfile,
    "FeeStructure": FeeStructure,
    "ExamSeries": ExamSeries,
    "Admission": Admission,
}


async def _count(session: AsyncSession, model: Any, institution_id: str) -> int:
    stmt = scope_select(
        select(func.count()).select_from(model), model
    ).where(model.institution_id == institution_id)
    deleted_at = getattr(model, "deleted_at", None)
    if deleted_at is not None:
        stmt = stmt.where(deleted_at.is_(None))
    return int((await session.execute(stmt)).scalar() or 0)


async def _onboarding_code_present(session: AsyncSession, institution_id: str) -> bool:
    row = (
        await session.execute(
            select(TenantOnboardingRecord.payload_json)
            .where(TenantOnboardingRecord.institution_id == institution_id)
            .order_by(TenantOnboardingRecord.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if not row:
        return False
    codes = dict((row.get("legal") or {}).get("govt_codes") or {})
    return any(
        str(codes.get(key) or "").strip()
        for key in (
            "udise_plus", "board_affiliation_no", "school_code",
            "state_recognition_no", "aishe_code", "regulatory_approval_id",
            "affiliating_university_code",
        )
    )


async def get_setup_flow(
    session: AsyncSession, institution_id: str
) -> dict[str, Any]:
    """Return the current branch with real completion and lock state."""
    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise ValueError("Institution not found")
    institution_type = str(inst.institution_type or "")
    keys = FLOW_BY_TYPE.get(institution_type, FLOW_BY_TYPE["k12"])
    steps: list[dict[str, Any]] = []
    previous_done = True
    for key in keys:
        definition = STEP_CATALOGUE[key]
        source = definition["source"]
        count: int | None = None
        done: bool
        if source.startswith("setting:"):
            value = await resolve_setting(
                session, source.split(":", 1)[1], institution_id=institution_id
            )
            done = bool(value) if not isinstance(value, (list, tuple)) else len(value) > 0
            count = len(value) if isinstance(value, (list, tuple)) else (1 if value else 0)
        elif source.startswith("count:"):
            model_name = source.split(":", 1)[1]
            count = await _count(session, _COUNT_MODELS[model_name], institution_id)
            done = count > 0
        elif source == "onboarding":
            done = await _onboarding_code_present(session, institution_id)
        else:
            done = False
        locked = not previous_done and not done
        steps.append(
            {
                "key": key,
                "label": definition["label"],
                "detail": definition["detail"],
                "href": definition["href"],
                "control": definition["control"],
                "done": done,
                "count": count,
                "locked": locked,
                "source": source,
            }
        )
        previous_done = done
    completed = sum(1 for s in steps if s["done"])
    checks = [
        ("Institutional cash / bank accounts", Account, "/dashboard/academic/accounts", 1),
        ("Account heads", AccountHead, "/dashboard/academic/accounts", 1),
        ("Accounts settings", AccountsSettings, "/dashboard/academic/accounts", 1),
        ("Payee types", PayeeType, "/dashboard/academic/accounts", 1),
        ("Fee firms (Books, Transport, Hostel)", FeeFirm, "/dashboard/academic/fees?tab=1", 2),
        ("Fee heads", FeeHead, "/dashboard/academic/fees?tab=1", 4),
        ("Books / inventory items", StoreItem, "/dashboard/academic/stores", 1),
    ]
    financial_checks = []
    for label, model, href, minimum in checks:
        count = await _count(session, model, institution_id)
        financial_checks.append({
            "label": label,
            "count": count,
            "minimum": minimum,
            "done": count >= minimum,
            "href": href,
        })
    service_structures = list(
        (
            await session.execute(
                scope_select(
                    select(FeeStructure).where(
                        FeeStructure.institution_id == institution_id,
                        FeeStructure.service.is_not(None),
                    ),
                    FeeStructure,
                )
            )
        ).scalars().all()
    )
    financial_checks.append({
        "label": "Service-based fee structures (Day Scholar / Transport / Residential)",
        "count": len(service_structures),
        "minimum": 1,
        "done": bool(service_structures),
        "href": "/dashboard/academic/fees?tab=2",
    })
    warnings = [c["label"] for c in financial_checks if not c["done"]]
    return {
        "institution_type": institution_type,
        "steps": steps,
        "completed": completed,
        "total": len(steps),
        "ready": completed == len(steps) and not warnings,
        "financial_checks": financial_checks,
        "warnings": warnings,
    }
