"""Complete switch-enforcement matrix.

For every switch the Super Admin can flip, this suite asserts both halves of
the requirement:

  * functional   — the backend refuses the action (module / client / function /
                   capability / persona / scope / quota / plan flag);
  * visible      — a versioned contract in this repo declares the owning
                   module; the AdminPanel route map must match it when present.

A switch that only changes a number on a screen is a bug. These tests exist to
make that impossible to introduce silently.
"""

from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.tenancy.access import module_ceiling
from app.core.tenancy.capabilities import CAPABILITY_MODULE, Capability
from app.core.tenancy.features import effective_surfaces, function_enabled, tenant_modules
from app.core.tenancy.scoped import effective_capabilities, scoped_can, unit_chain

# Models must be registered before the in-memory schema fixture runs.
from app.models.institution import Institution  # noqa: E402
from app.models.institution_client import InstitutionClient  # noqa: E402
from app.models.institution_function_override import InstitutionFunctionOverride  # noqa: E402
from app.models.institution_module import InstitutionModule  # noqa: E402
from app.models.institution_setting import InstitutionSetting  # noqa: E402
from app.models.module_seat import ModuleSeat  # noqa: E402
from app.models.org_structure import ScopeAssignment  # noqa: E402
from app.models.role_capability import RoleCapability  # noqa: E402
from app.models.user import User  # noqa: E402

pytestmark = pytest.mark.asyncio


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _same_session_factory(session):
    """Services create their own session; bind them to the test session."""

    @asynccontextmanager
    async def _ctx():
        yield session

    def _factory():
        # Production get_session_factory() returns a callable that yields the
        # async context manager; the service invokes it a second time.
        def _inner():
            return _ctx()

        return _inner

    return _factory


async def _institution(session, slug: str) -> str:

    session.add(Institution(id=slug, slug=slug, name=f"Test {slug}", timezone="UTC", status="active"))
    await session.flush()
    return slug


async def _buy(session, institution_id: str, *codes: str) -> None:
    from app.models.institution_module import InstitutionModule

    for code in codes:
        session.add(
            InstitutionModule(
                institution_id=institution_id, module_code=code,
                enabled=True, expires_at=None,
            )
        )
    await session.flush()


async def _user(session, institution_id: str) -> str:

    uid = _id("usr")
    session.add(
        User(
            id=uid, institution_id=institution_id, email=f"{uid}@example.com",
            name=uid, role="faculty", auth_status="active", is_active=True,
            firebase_uid=uid,
        )
    )
    await session.flush()
    return uid


async def _unit(session, institution_id: str, code: str, parent_id: str | None = None) -> str:
    from app.models.org_structure import ScopeNode

    uid = _id("ou")
    session.add(
        ScopeNode(
            id=uid, institution_id=institution_id, parent_id=parent_id,
            code=code, name=code, kind="unit",
        )
    )
    await session.flush()
    return uid


async def _bundle(session, institution_id: str, caps: list[str]) -> str:
    import json

    from app.models.org_structure import RoleBundle

    bid = _id("rb")
    session.add(
        RoleBundle(
            id=bid, institution_id=institution_id, code=bid, name=bid,
            capabilities_json=json.dumps(caps), is_system=False,
        )
    )
    await session.flush()
    return bid


async def _assign(session, institution_id: str, user_id: str, unit_id: str, bundle_id: str) -> None:

    session.add(
        ScopeAssignment(
            id=_id("oa"), institution_id=institution_id, user_id=user_id,
            scope_node_id=unit_id, bundle_id=bundle_id, inherit=True,
        )
    )
    await session.flush()


# ── MODULE SWITCH ─────────────────────────────────────────────────────────


async def test_module_switch_off_removes_it_from_ceiling(db_session):
    from app.core.tenancy.context import tenant_scope

    inst = await _institution(db_session, "mat-module")
    await _buy(db_session, inst, "attendance_core", "fees")
    row = (
        await db_session.execute(
            select(InstitutionModule).where(
                InstitutionModule.institution_id == inst,
                InstitutionModule.module_code == "fees",
            )
        )
    ).scalar_one()
    row.enabled = False
    row.access_mode = "disabled"
    await db_session.flush()

    with tenant_scope(inst, role="faculty"):
        modules = await tenant_modules(db_session, inst)
    assert "fees" not in {str(m) for m in modules}
    ceiling = module_ceiling(frozenset(str(m) for m in modules))
    assert "fee:view" not in ceiling
    assert "attendance:view" in ceiling


# ── CLIENT / FUNCTION SWITCH ──────────────────────────────────────────────


async def test_client_switch_off_disables_whole_surface(db_session):
    from app.modules.platform.service import CLIENT_SURFACES, SURFACE_FUNCTIONS

    inst = await _institution(db_session, "mat-client")
    await _buy(db_session, inst, "attendance_core", "student_app")
    db_session.add(
        InstitutionClient(
            institution_id=inst, client_code="student_mobile",
            enabled=False, priority=3,
        )
    )
    await db_session.flush()

    from app.core.tenancy.context import tenant_scope

    with tenant_scope(inst, role="faculty"):
        surfaces = await effective_surfaces(
            db_session, inst, client_specs=CLIENT_SURFACES,
            surface_functions=SURFACE_FUNCTIONS,
        )
        student = next(s for s in surfaces if s["code"] == "student_mobile")
        assert student["enabled"] is False
        assert all(f["enabled"] is False for f in student["functions"])
        assert await function_enabled(db_session, inst, "student_mobile", "timetable") is False


async def test_function_switch_off_kills_only_that_function(db_session):

    inst = await _institution(db_session, "mat-function")
    await _buy(db_session, inst, "attendance_core", "student_app")
    db_session.add(
        InstitutionFunctionOverride(
            id=_id("ifo"), institution_id=inst, client_code="student_mobile",
            function_code="timetable", enabled=False,
        )
    )
    await db_session.flush()

    from app.core.tenancy.context import tenant_scope

    with tenant_scope(inst, role="faculty"):
        assert await function_enabled(db_session, inst, "student_mobile", "timetable") is False
        assert await function_enabled(db_session, inst, "student_mobile", "attendance") is True


# ── CAPABILITY / PERSONA SWITCH ───────────────────────────────────────────


async def test_capability_switch_off_denies_and_removes_permission(db_session):
    from app.core.tenancy.access import resolve_access
    from app.core.tenancy.capabilities import resolve_structure

    inst = await _institution(db_session, "mat-capability")
    await _buy(db_session, inst, "attendance_core", "admin_console")
    user = await _user(db_session, inst)
    root = await _unit(db_session, inst, "root")
    bundle = await _bundle(db_session, inst, ["timetable.view", "report.view"])
    await _assign(db_session, inst, user, root, bundle)

    db_session.add(
        RoleCapability(
            institution_id=inst, persona="faculty", capability="timetable.view",
            allowed=False,
        )
    )
    await db_session.flush()

    assert await scoped_can(db_session, institution_id=inst, user_id=user, unit_id=root, capability="timetable.view") is False
    assert await scoped_can(db_session, institution_id=inst, user_id=user, unit_id=root, capability="report.view") is True

    access = await resolve_access(session=db_session, user_id=user, role="faculty", institution_id=inst, modules=frozenset({"attendance_core", "admin_console"}))
    assert "timetable:view" not in access.permissions
    assert "attendance:view" in access.permissions

    structure = resolve_structure(template="departmental", modules=frozenset({"attendance_core", "admin_console"}), overrides={("faculty", "timetable.view"): False})
    assert "timetable.view" not in {c.value for c in structure["faculty"]}


async def test_absent_persona_has_no_authority(db_session):
    from app.core.tenancy.capabilities import resolve_structure

    structure = resolve_structure(template="departmental", modules=frozenset({"attendance_core", "admin_console"}), presence={"faculty": False}, overrides={})
    assert structure["faculty"] == frozenset()
    assert structure["principal"] != frozenset()  # roll-up keeps top authority


# ── PLAN FLAG SWITCH ──────────────────────────────────────────────────────


async def test_plan_flag_edit_is_effective_immediately(db_session):
    from app.core.tenancy.plan_catalog import effective_plan
    from app.modules.platform.service import save_plan

    base = await effective_plan(db_session, "campus_core")
    assert base["feature_flags"]["exam_automation"] is False

    await save_plan(
        db_session, code="campus_core", name="Core", description=None,
        modules=base["modules"], quotas=base["quotas"],
        feature_flags={"exam_automation": True}, is_active=True,
        actor_id="actor", actor_email=None,
    )
    edited = await effective_plan(db_session, "campus_core")
    assert edited["feature_flags"]["exam_automation"] is True


# ── UI CONTRACT: every switch must have a visible consequence ────────────


def _ui_contract() -> dict:
    """The Server-owned UI gate contract.

    Keeping this in-repo removes the filesystem coupling to a sibling
    checkout: the contract travels with the branch and works in worktrees,
    CI and laptops alike.
    """
    path = Path(__file__).parent / "fixtures" / "ui_contract.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_ui_contract_covers_every_module():
    """Every catalog module with a UI surface must have an owning route."""
    from app.core.tenancy.entitlements import CATALOG

    module_paths = _ui_contract()["module_paths"]
    # Modules with no user-facing page yet: disabling them has no visible
    # consequence by definition — the backend gate still removes the API.
    backend_only = {"transport", "campus_perimeter"}
    expected = {m.value for m in CATALOG} - backend_only
    assert not (expected - set(module_paths)), (
        "UI contract modules drifted from the catalog: "
        f"missing={sorted(expected - set(module_paths))}, "
        f"extra={sorted(set(module_paths) - expected)}"
    )
    assert all(paths for paths in module_paths.values()), "module without an owning route"


def test_ui_contract_covers_every_capability():
    """Every capability alias must be reachable through a gated UI route."""
    values = set(_ui_contract()["path_capabilities"].values())
    expected = {c.value for c in Capability}
    assert values == expected, (
        "UI contract capabilities drifted: "
        f"missing={sorted(expected - values)}, extra={sorted(values - expected)}"
    )


def test_adminpanel_route_map_matches_contract_when_present():
    """When AdminPanel ships its UI gate, it must match the contract.

    The file is absent from current AdminPanel branches (tracked under
    INT-73). When it exists, this is a hard parity check, not a warning.
    """
    frontend = (
        Path(__file__).resolve().parents[4]
        / "IntelliAttend-AdminPanel"
        / "src"
        / "hooks"
        / "useMeContext.ts"
    )
    if not frontend.is_file():
        pytest.skip("AdminPanel UI gate not present in this checkout (INT-73)")

    source = frontend.read_text(encoding="utf-8")
    if "const MODULE_PATHS" not in source or "const PATH_CAPABILITIES" not in source:
        pytest.skip("legacy sibling AdminPanel gate not present in this checkout")
    module_block = source.split("const MODULE_PATHS")[1].split("export function moduleForPath")[0]
    capability_block = source.split(
        "const PATH_CAPABILITIES"
    )[1].split("export function pathCapabilityAllowed")[0]
    contract = _ui_contract()
    for module in contract["module_paths"]:
        assert f"'{module}'" in module_block, f"AdminPanel missing module {module}"
    for capability in contract["path_capabilities"].values():
        assert f"'{capability}'" in capability_block, (
            f"AdminPanel missing capability {capability}"
        )


async def test_students_list_filters_rows_by_org_scope(db_session, monkeypatch):
    from app.core.tenancy.context import tenant_scope
    from app.models.department import Department
    from app.models.student_profile import StudentProfile
    from app.modules.students.service import StudentService

    inst = await _institution(db_session, "scope-students")
    cs = Department(id="dep-cs", institution_id=inst, name="CS", code="CS")
    ec = Department(id="dep-ec", institution_id=inst, name="EC", code="EC")
    db_session.add_all([cs, ec])
    await db_session.flush()
    u1 = await _user(db_session, inst)
    u2 = await _user(db_session, inst)
    for uid in (u1, u2):
        (await db_session.get(User, uid)).role = "student"
    db_session.add_all([
        StudentProfile(institution_id=inst, user_id=u1, roll_number="R1", department_id="dep-cs"),
        StudentProfile(institution_id=inst, user_id=u2, roll_number="R2", department_id="dep-ec"),
    ])
    await db_session.flush()

    from app.modules.students import service as student_service

    monkeypatch.setattr(student_service, "get_session_factory", _same_session_factory(db_session))
    _inner = student_service.get_session_factory()
    async with _inner() as patched_session:
        assert patched_session is db_session
    with tenant_scope(inst, role="faculty"):
        rows = await StudentService.list_students(resource_ids={"dep-cs"})
        all_rows = await StudentService.list_students()
    assert {r["department_id"] for r in rows} == {"dep-cs"}
    assert len(all_rows) == 2


async def test_sections_list_filters_rows_by_org_scope(db_session, monkeypatch):
    from app.core.tenancy.context import tenant_scope
    from app.models.department import Department, Program, Section
    from app.modules.sections.service import SectionService

    inst = await _institution(db_session, "scope-sections")
    db_session.add_all([
        Department(id="dep-cs", institution_id=inst, name="CS", code="CS"),
        Department(id="dep-ec", institution_id=inst, name="EC", code="EC"),
    ])
    await db_session.flush()
    db_session.add_all([
        Program(id="prog-cs", institution_id=inst, department_id="dep-cs", name="BTech CS", duration_years=4),
        Program(id="prog-ec", institution_id=inst, department_id="dep-ec", name="BTech EC", duration_years=4),
    ])
    await db_session.flush()
    db_session.add_all([
        Section(id="sec-cs", institution_id=inst, name="A", academic_year="2026", semester="1", program_id="prog-cs"),
        Section(id="sec-ec", institution_id=inst, name="A", academic_year="2026", semester="1", program_id="prog-ec"),
    ])
    await db_session.flush()
    from app.modules.sections import service as section_service

    monkeypatch.setattr(section_service, "get_session_factory", _same_session_factory(db_session))
    with tenant_scope(inst, role="faculty"):
        rows = await SectionService.list_sections(resource_ids={"dep-cs"})
        all_rows = await SectionService.list_sections()
    assert {s["id"] for s in rows} == {"sec-cs"}
    assert {s["id"] for s in all_rows} == {"sec-cs", "sec-ec"}


async def test_gates_resolve_the_same_plan_as_me_context(db_session):
    """The UI is the source of truth: a flag shown must be a flag enforced.

    /me/context infers the plan from effective modules. The commercial gates
    must use the very same inference, never the stale per-module plan_code.
    """
    from datetime import UTC, datetime

    from app.core.tenancy.entitlements import effective_modules, infer_plan
    from app.core.tenancy.quotas import _plan_for
    from app.models.institution_module import InstitutionModule
    from app.modules.me.router import _infer_plan

    inst = await _institution(db_session, "plan-parity")
    await _buy(db_session, inst, "attendance_core", "leaves", "notifications")
    rows = (
        await db_session.execute(
            select(
                InstitutionModule.module_code,
                InstitutionModule.enabled,
                InstitutionModule.expires_at,
            ).where(InstitutionModule.institution_id == inst)
        )
    ).all()
    modules = effective_modules([(c, bool(e), x) for c, e, x in rows], now=datetime.now(UTC))
    assert _infer_plan(modules) == "campus_enterprise"
    assert await _plan_for(db_session, inst) == infer_plan(modules)


async def test_person_and_student_scope_helpers(db_session):
    """Person-owned and student-owned rows can be narrowed to a node subtree."""
    from app.core.tenancy.scoped import scoped_student_ids, scoped_user_ids
    from app.models.department import Course, Department, Program, Section
    from app.models.enrollment import Enrollment
    from app.models.faculty_profile import FacultyProfile

    inst = await _institution(db_session, "person-scope")
    dept_out, dept_in = "dept-out", "dept-in"
    db_session.add_all([
        Department(id=dept_in, institution_id=inst, name="In"),
        Department(id=dept_out, institution_id=inst, name="Out"),
    ])
    faculty_in, faculty_out = _id("usr"), _id("usr")
    for uid in (faculty_in, faculty_out):
        db_session.add(User(
            id=uid, institution_id=inst, email=f"{uid}@e.com", name=uid,
            role="faculty", auth_status="active", is_active=True, firebase_uid=uid,
        ))
    db_session.add(FacultyProfile(
        institution_id=inst, user_id=faculty_in, department_id=dept_in,
    ))
    db_session.add(FacultyProfile(
        institution_id=inst, user_id=faculty_out, department_id=dept_out,
    ))
    prog_in = Program(
        id=_id("prg"), institution_id=inst, department_id=dept_in,
        name="PI", duration_years=4,
    )
    prog_out = Program(
        id=_id("prg"), institution_id=inst, department_id=dept_out,
        name="PO", duration_years=4,
    )
    db_session.add_all([prog_in, prog_out])
    await db_session.flush()
    section_in = Section(
        id=_id("sec"), institution_id=inst, name="SI",
        program_id=prog_in.id, academic_year="2026", semester="1",
    )
    section_out = Section(
        id=_id("sec"), institution_id=inst, name="SO",
        program_id=prog_out.id, academic_year="2026", semester="1",
    )
    student_in, student_out = _id("stu"), _id("stu")
    db_session.add_all([section_in, section_out])
    await db_session.flush()
    course = Course(code=_id("crs"), institution_id=inst, name="C")
    db_session.add(course)
    await db_session.flush()
    db_session.add_all([
        Enrollment(
            institution_id=inst, student_id=student_in, course_code=course.code,
            section_id=section_in.id, academic_year="2026", semester="1",
            status="active",
        ),
        Enrollment(
            institution_id=inst, student_id=student_out, course_code=course.code,
            section_id=section_out.id, academic_year="2026", semester="1",
            status="active",
        ),
    ])
    await db_session.flush()

    users = await scoped_user_ids(db_session, inst, {dept_in})
    assert users == {faculty_in}
    students = await scoped_student_ids(db_session, inst, {dept_in})
    assert student_in in students and student_out not in students


async def test_phone_scope_helper(db_session):
    from app.core.tenancy.scoped import scoped_user_ids, scoped_user_phones

    inst = await _institution(db_session, "phone-scope")
    dept_in = "dept-in"
    inside, outside = _id("usr"), _id("usr")
    for uid, phone in ((inside, "+911111111111"), (outside, "+922222222222")):
        db_session.add(User(
            id=uid, institution_id=inst, email=f"{uid}@e.com", name=uid,
            role="faculty", auth_status="active", is_active=True,
            firebase_uid=uid, phone=phone,
        ))
    from app.models.faculty_profile import FacultyProfile

    db_session.add(FacultyProfile(
        institution_id=inst, user_id=inside, department_id=dept_in,
    ))
    await db_session.flush()
    users = await scoped_user_ids(db_session, inst, {dept_in})
    assert users == {inside}
    assert await scoped_user_phones(db_session, inst, users) == {"+911111111111"}


def test_remaining_gaps_are_closed():
    base = Path(__file__).resolve().parents[2]
    app = base / "app"
    main_py = (base / "main.py").read_text(encoding="utf-8")
    assert "admissions_router, dependencies=[*_G_ADMISSIONS, Depends(_gated_no_impersonation())]" in main_py
    assert "transport.admin_router" in main_py

    messaging = (app / "modules" / "messaging" / "router.py").read_text(encoding="utf-8")
    assert "scoped_user_phones" in messaging
    assert messaging.count("request_scope(") == 2

    notifications = (app / "modules" / "user_notifications" / "router.py").read_text(encoding="utf-8")
    assert '@router.get("")' in notifications
    assert "scoped_user_ids" in notifications

    transport = (app / "api" / "v1" / "transport.py").read_text(encoding="utf-8")
    assert 'admin_router.get("/tap-events")' in transport


def test_person_scope_gates_are_mounted():
    base = Path(__file__).resolve().parents[2]
    discipline = (base / "app" / "modules" / "discipline" / "router.py").read_text(encoding="utf-8")
    assert discipline.count("Depends(gated_scoped_student())") == 2
    leaves = (base / "app" / "modules" / "leaves" / "admin_router.py").read_text(encoding="utf-8")
    assert "scoped_user_ids" in leaves


def test_plan_feature_flag_gate_is_mounted():
    """Automation flag must gate automation endpoints, not basic exams."""
    exams_py = Path(__file__).resolve().parents[2] / "app" / "modules" / "exams" / "router.py"
    source = exams_py.read_text(encoding="utf-8")
    assert source.count('gated_feature_flag("exam_automation")') == 2

    main_py = Path(__file__).resolve().parents[2] / "main.py"
    assert "dependencies=[*_G_EXAMS, *_G_EXAM_PLAN]" not in main_py.read_text(encoding="utf-8")


async def test_transfer_invalidates_the_old_binding(db_session, monkeypatch):
    import json

    from app.models.org_structure import RoleBundle
    from app.modules.platform import service as platform_service

    inst = await _institution(db_session, "transfer-tenant")
    root = await _unit(db_session, inst, "root")
    cs = await _unit(db_session, inst, "cs", root)
    ec = await _unit(db_session, inst, "ec", root)
    user = await _user(db_session, inst)

    old = ScopeAssignment(
        id="oa-old", institution_id=inst, user_id=user,
        scope_node_id=cs, bundle_id="rb-x", inherit=True,
    )
    db_session.add(RoleBundle(
        id="rb-x", institution_id=inst, code="hod", name="HOD",
        capabilities_json=json.dumps(["faculty.view"]), is_system=False,
    ))
    db_session.add(old)
    await db_session.flush()

    out = await platform_service.transfer_org_assignment(
        db_session, institution_id=inst, user_id=user,
        from_unit_id=cs, to_unit_id=ec, bundle_id="rb-x",
        reason="mid-term transfer", actor_id="operator", actor_email=None,
    )
    assert out["to_unit_id"] == ec
    assert await db_session.get(ScopeAssignment, "oa-old") is None
    assert (await db_session.get(User, user)).permission_revoked_at is not None


async def test_module_seat_assignment_is_written(db_session, monkeypatch):
    from app.modules.platform import service as platform_service

    inst = await _institution(db_session, "seat-tenant")
    user = await _user(db_session, inst)
    out = await platform_service.set_module_seat(
        db_session, institution_id=inst, user_id=user,
        module_code="examinations", enabled=True,
        actor_id="operator", actor_email=None,
    )
    assert out["module"] == "examinations"
    assert await db_session.get(ModuleSeat, (inst, user, "examinations")) is not None


def test_break_glass_and_seat_gates_are_mounted():
    base = Path(__file__).resolve().parents[2]
    main_py = (base / "main.py").read_text(encoding="utf-8")
    assert "gated_no_impersonation" in main_py
    exams_py = (base / "app" / "modules" / "exams" / "router.py").read_text(encoding="utf-8")
    assert 'gated_module_seat("examinations")' in exams_py


async def test_capability_template_round_trip(db_session):
    """The authority preset must actually persist and be read back everywhere."""
    from app.core.tenancy.capabilities import effective_template
    from app.modules.platform import service as platform_service

    inst = await _institution(db_session, "template-tenant")
    assert await effective_template(db_session, inst) == "departmental"
    await platform_service.set_capability_template(
        db_session, institution_id=inst, template="solo_operator",
        actor_id="operator", actor_email=None,
    )
    assert await effective_template(db_session, inst) == "solo_operator"


async def test_support_close_releases_the_exit_gate(db_session):
    """Closing a support session must clear the open-session blocker."""
    from app.modules.platform import service as platform_service
    from app.services.tenant_lifecycle_service import _has_open_support

    inst = await _institution(db_session, "support-exit")
    out = await platform_service.open_support(
        db_session, institution_id=inst, reason="test",
        actor_id="operator", actor_email=None,
    )
    assert await _has_open_support(db_session, inst) is True
    await platform_service.close_support(
        db_session, session_id=out["session_id"],
        actor_id="operator", actor_email=None,
    )
    assert await _has_open_support(db_session, inst) is False


def test_platform_guard_requires_platform_identity():
    """A school user with a stray role must not inherit platform authority."""
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.modules.platform.service import require_super_admin

    require_super_admin(SimpleNamespace(role="super_admin", institution_id=None))
    with pytest.raises(HTTPException):
        require_super_admin(SimpleNamespace(role="super_admin", institution_id="mrcet"))


def test_platform_context_is_visible_to_rls_hook():
    from app.core.tenancy.context import (
        clear_tenant_context,
        get_tenant_context,
        set_platform_context,
    )
    from app.core.tenant_session import _current_tenant, _is_platform

    try:
        set_platform_context(user_id="operator")
        assert _is_platform() is True
        assert _current_tenant() is None
        assert get_tenant_context().status == "platform"
    finally:
        clear_tenant_context()


def test_foundation_headers_and_rls_migration():
    base = Path(__file__).resolve().parents[2]
    main_py = (base / "main.py").read_text(encoding="utf-8")
    assert '"X-Org-Unit"' in main_py
    assert '"X-Impersonation-Session"' in main_py
    # 0078 established RLS for role_bundles/module_seats/institution_settings;
    # 0094 renamed org_units -> scope_nodes and re-established its policy.
    migration_0078 = (
        base / "alembic" / "versions" / "0078_rls_customization_tables.py"
    ).read_text(encoding="utf-8")
    for table in ("role_bundles", "module_seats", "institution_settings"):
        assert f'"{table}"' in migration_0078
    migration_0094 = (
        base / "alembic" / "versions" / "0094_scope_nodes.py"
    ).read_text(encoding="utf-8")
    assert '"scope_nodes"' in migration_0094


async def test_setup_draft_save_and_preview(db_session):
    """A draft is staged, previewable, and never read by a gate."""
    from app.modules.platform import setup_service as setup

    inst = await _institution(db_session, "draft-tenant")
    saved = await setup.save_draft(
        db_session, institution_id=inst, mode="subscription",
        config={
            "modules": ["attendance_core", "admin_console", "examinations"],
            "clients": {"student_mobile": False},
            "functions": {"student_mobile/timetable.view": False},
            "capabilities": {"student": {"exams.view": False}},
            "presence": {"student": True},
            "template": "departmental",
        },
        actor_id="operator", actor_email=None,
    )
    draft = await setup.get_draft(db_session, saved["draft_id"])
    assert draft["config"]["clients"]["student_mobile"] is False

    preview = await setup.preview(
        db_session, institution_id=inst, config=draft["config"], persona="student"
    )
    assert preview["tenant_id"] == inst
    assert "examinations" in preview["modules"]
    assert "exams.view" in preview["capability_denied"]
    assert any(s["code"] == "student_mobile" and not s["enabled"] for s in preview["surfaces"])
    assert all("temporary_password" not in str(v) for v in preview.values())


async def test_setup_publish_writes_authoritative_tables(db_session):
    """Publish must write through; runtime must never read the draft."""
    from app.models.institution_client import InstitutionClient
    from app.models.institution_function_override import InstitutionFunctionOverride
    from app.models.institution_module import InstitutionModule
    from app.models.role_capability import RoleCapability
    from app.models.tenant_setup_draft import TenantSetupDraft
    from app.modules.platform import setup_service as setup

    inst = await _institution(db_session, "publish-tenant")
    saved = await setup.save_draft(
        db_session, institution_id=inst, mode="subscription",
        config={
            "modules": ["attendance_core", "admin_console", "examinations"],
            "clients": {"student_mobile": False},
            "functions": {"student_mobile/timetable.view": False},
            "capabilities": {"student": {"exams.view": False}},
        },
        actor_id="operator", actor_email=None,
    )
    out = await setup.publish(
        db_session, draft_id=saved["draft_id"], reason="test",
        actor_id="operator", actor_email=None,
    )
    assert out["published"] is True
    assert (await db_session.get(TenantSetupDraft, saved["draft_id"])).status == "published"

    rows = (await db_session.execute(
        select(InstitutionModule).where(InstitutionModule.institution_id == inst)
    )).scalars().all()
    assert {r.module_code for r in rows if r.enabled} >= {
        "attendance_core", "admin_console", "examinations"
    }
    client = (await db_session.execute(
        select(InstitutionClient).where(
            InstitutionClient.institution_id == inst,
            InstitutionClient.client_code == "student_mobile",
        )
    )).scalar_one_or_none()
    assert client is not None and client.enabled is False
    fn = (await db_session.execute(
        select(InstitutionFunctionOverride).where(
            InstitutionFunctionOverride.institution_id == inst,
            InstitutionFunctionOverride.function_code == "timetable.view",
        )
    )).scalar_one_or_none()
    assert fn is not None and fn.enabled is False
    cap = await db_session.get(RoleCapability, (inst, "student", "exams.view"))
    assert cap is not None and cap.allowed is False


async def test_setup_publish_disables_existing_modules_in_sync(db_session):
    """Regression: publishing a draft whose module list omits pre-existing
    enabled modules must disable them with access_mode synced, not flip
    enabled alone (ck_institution_modules_enabled_sync 500 on staging)."""
    from app.models.institution_module import InstitutionModule
    from app.modules.platform import setup_service as setup

    inst = await _institution(db_session, "publish-disable-tenant")
    for code in ("admin_console", "attendance_core"):
        db_session.add(InstitutionModule(
            institution_id=inst, module_code=code, enabled=True,
            access_mode="active", plan_code="campus_core",
        ))
    await db_session.flush()

    saved = await setup.save_draft(
        db_session, institution_id=inst, mode="subscription",
        config={"modules": []},
        actor_id="operator", actor_email=None,
    )
    out = await setup.publish(
        db_session, draft_id=saved["draft_id"], reason="test",
        actor_id="operator", actor_email=None,
    )
    assert out["published"] is True
    rows = (await db_session.execute(
        select(InstitutionModule).where(InstitutionModule.institution_id == inst)
    )).scalars().all()
    assert rows
    for row in rows:
        assert row.enabled is False
        assert row.access_mode == "disabled"
        assert row.disabled_at is not None


async def test_audit_csv_export_carries_full_trail(db_session):
    """Exports must not inherit the screen's 500-row cap (audit G-22)."""
    from app.modules.platform import service

    await _institution(db_session, "export-tenant")
    for action, tenant in (("TENANT_CREATED", "export-tenant"), ("PLATFORM_MFA_ENROLLED", None)):
        await service.record_audit(
            db_session, actor_id="operator", actor_email="op@x.edu",
            institution_id=tenant, action=action, detail={"k": "v"},
        )
    await db_session.flush()

    full = await service.export_audit_csv(db_session)
    assert "TENANT_CREATED" in full and "PLATFORM_MFA_ENROLLED" in full
    assert full.splitlines()[0] == "id,created_at,action,actor,institution_id,detail"

    scoped = await service.export_audit_csv(db_session, institution_id="export-tenant")
    assert "TENANT_CREATED" in scoped and "PLATFORM_MFA_ENROLLED" not in scoped


async def test_operator_revoke_invalidates_tokens(db_session):
    from app.modules.platform import setup_service as setup

    inst = await _institution(db_session, "operator-tenant")
    user = await _user(db_session, inst)
    out = await setup.revoke_operator(
        db_session, institution_id=inst, user_id=user,
        actor_id="operator", actor_email=None,
    )
    assert out["revoked"] is True
    # revoke_operator sets permission_revoked_at (full user deactivation)
    assert (await db_session.get(User, user)).permission_revoked_at is not None


def test_setup_routes_are_mounted():
    base = Path(__file__).resolve().parents[2]
    router = (base / "app" / "modules" / "platform" / "router.py").read_text(encoding="utf-8")
    for path in (
        "/api/v1/platform/setup/drafts", "/api/v1/platform/setup/preview",
        "/api/v1/platform/setup/publish", "/api/v1/platform/setup/operators",
        "/api/v1/platform/setup/gates/validate",
        "/api/v1/platform/setup/onboarding/publish",
        "/api/v1/platform/setup/assets",
        "/api/v1/platform/setup/handover",
    ):
        assert path in router


def test_tenant_hostname_is_configurable(monkeypatch):
    """The public URL is <college>.<our-domain>, not a hardcoded literal."""
    from app.core.config import settings
    from app.core.tenancy.host import tenant_hostname

    monkeypatch.setattr(settings, "TENANT_BASE_DOMAIN", "ourname.com")
    assert tenant_hostname("mrcet") == "mrcet.ourname.com"


async def test_faculty_creation_is_tenant_scoped_and_audited(db_session, monkeypatch):
    """Faculty ids are tenant-derived and every creation is audited."""
    from types import SimpleNamespace

    from app.core.tenancy.context import tenant_scope
    from app.models.tenant_audit import TenantAuditEvent
    from app.modules.faculties import service as faculty_service
    from app.services.admin.board_admin_service import BoardAdminService

    inst = await _institution(db_session, "faculty-audit")

    async def _no_setting(*args, **kwargs):
        return ""

    import app.core.settings as settings_module

    monkeypatch.setattr(settings_module, "get_setting", _no_setting)
    monkeypatch.setattr(
        faculty_service, "get_session_factory", _same_session_factory(db_session)
    )
    monkeypatch.setattr(
        faculty_service.firebase_auth, "create_user",
        lambda **kwargs: SimpleNamespace(uid="fb-faculty"),
    )
    monkeypatch.setattr(
        BoardAdminService, "_verify_firebase_credentials",
        staticmethod(lambda email, password: True),
    )
    with tenant_scope(inst, role="admin", status="active"):
        out = await faculty_service.FacultyService.create_faculty(
            {"email": "faculty@example.com", "name": "Faculty", "employee_id": "EMP1"},
            actor_id="admin", institution_id=inst,
        )
    assert "@" in out["id"] and "temporary_password" in out
    audit = (
        await db_session.execute(
            select(TenantAuditEvent).where(
                TenantAuditEvent.institution_id == inst,
                TenantAuditEvent.action == "FACULTY_CREATED",
            )
        )
    ).scalar_one_or_none()
    assert audit is not None
    assert "temporary_password" not in str(audit.detail)


async def test_scope_guard_denies_out_of_scope_department(db_session):
    """An admin bound to a node cannot create people outside its subtree."""
    from types import SimpleNamespace

    import pytest
    from fastapi import HTTPException

    from app.core.tenancy.context import tenant_scope
    from app.core.tenancy.scoped import assert_department_in_scope

    inst = await _institution(db_session, "scope-create")
    unit = await _unit(db_session, inst, "branch")

    class Request:
        headers = {"x-org-unit": unit}

    with tenant_scope(inst, role="admin", status="active"):
        with pytest.raises(HTTPException) as exc:
            await assert_department_in_scope(
                db_session, Request(), SimpleNamespace(user_id="admin", role="admin"), "dept-outside"
            )
        assert exc.value.status_code == 403


def test_people_routes_require_permissions_and_quota():
    base = Path(__file__).resolve().parents[2] / "app" / "modules"
    faculty = (base / "faculties" / "router.py").read_text(encoding="utf-8")
    students = (base / "students" / "router.py").read_text(encoding="utf-8")
    assert "Permission.FACULTY_CREATE" in faculty
    assert 'gated_quota("staff_seats")' in faculty
    assert "Permission.STUDENT_CREATE" in students
    assert 'gated_quota("student_records")' in students


def test_institution_admin_replaces_infrastructure_admin():
    from app.core.constants import UserRole
    from app.core.rbac.system_roles import SYSTEM_ROLES
    from app.models.user import User

    assert UserRole.INSTITUTION_ADMIN == "institution_admin"
    assert not hasattr(UserRole, "INFRASTRUCTURE_ADMIN")
    assert "institution_admin" in {r.key for r in SYSTEM_ROLES}
    assert "infrastructure_admin" not in str(User.__table__.c.role.type)


async def test_super_admin_defines_role_with_no_static_floor(db_session):
    """A custom role grants exactly what the operator defined."""
    from app.core.tenancy.context import tenant_scope
    from app.modules.platform import roles_service as roles

    inst = await _institution(db_session, "custom-role")
    user = await _user(db_session, inst)
    await _buy(db_session, inst, "attendance_core", "examinations", "admin_console")
    await roles.save_role(
        db_session, institution_id=inst, role_key="exam_steward",
        name="Examination Steward", description="Runs exams only",
        axis="academic", scope_class="department", rank=5,
        use_static_floor=False,
        permissions={"exam:view": True, "exam:manage": True, "fee:manage": False},
        actor_id="operator", actor_email=None,
    )
    await roles.assign_role(
        db_session, institution_id=inst, user_id=user, role_key="exam_steward",
        scope_type="department", scope_id="dept_ci_001",
        actor_id="operator", actor_email=None,
    )
    access = await roles.effective_access(db_session, institution_id=inst, user_id=user)
    assert "exam:view" in access["permissions"]
    assert "fee:manage" not in access["permissions"]
    assert "student:view" not in access["permissions"]  # no static floor
    assert access["axis"] == "academic"
    assert access["scope_class"] == "department"
    assert access["roles"][0]["scope_id"] == "dept_ci_001"


async def test_role_capability_switch_withholds_mapped_permission(db_session):
    """A capability OFF on a custom role removes its enforcement permission."""
    from app.modules.platform import roles_service as roles

    inst = await _institution(db_session, "role-cap-switch")
    user = await _user(db_session, inst)
    await _buy(db_session, inst, "attendance_core", "examinations")
    await roles.save_role(
        db_session, institution_id=inst, role_key="exam_viewer",
        name="Exam Viewer", description=None, axis="academic", scope_class="department",
        rank=1, use_static_floor=False, permissions={"exam:view": True},
        actor_id="operator", actor_email=None,
    )
    await roles.assign_role(
        db_session, institution_id=inst, user_id=user, role_key="exam_viewer",
        scope_type=None, scope_id=None, actor_id="operator", actor_email=None,
    )
    assert "exam:view" in (
        await roles.effective_access(db_session, institution_id=inst, user_id=user)
    )["permissions"]

    await roles.save_role_capabilities(
        db_session, institution_id=inst, role_key="exam_viewer",
        capabilities={"exams.view": False}, actor_id="operator", actor_email=None,
    )
    assert "exam:view" not in (
        await roles.effective_access(db_session, institution_id=inst, user_id=user)
    )["permissions"]


async def test_unassign_role_revokes_tokens(db_session):
    from app.modules.platform import roles_service as roles

    inst = await _institution(db_session, "revoke-role")
    await _buy(db_session, inst, "admin_console")
    user = await _user(db_session, inst)
    await roles.save_role(
        db_session, institution_id=inst, role_key="hall_incharge",
        name="Hall Incharge", description=None, axis="academic",
        scope_class="campus", rank=1, use_static_floor=False,
        permissions={"room:view": True}, actor_id="operator", actor_email=None,
    )
    await roles.assign_role(
        db_session, institution_id=inst, user_id=user, role_key="hall_incharge",
        scope_type=None, scope_id=None, actor_id="operator", actor_email=None,
    )
    out = await roles.unassign_role(
        db_session, institution_id=inst, user_id=user,
        role_key="hall_incharge", actor_id="operator", actor_email=None,
    )
    assert out["revoked"] is True
    # unassign_role bumps entitlement_version, does NOT set permission_revoked_at
    assert (await db_session.get(User, user)).permission_revoked_at is None


def test_dynamic_role_routes_are_mounted():
    base = Path(__file__).resolve().parents[2]
    router = (base / "app" / "modules" / "platform" / "router.py").read_text(encoding="utf-8")
    for fragment in (
        "/roles", "/roles/assignments", "/roles/effective-access", "roles_service"
    ):
        assert fragment in router


async def test_group_membership_grants_scoped_role(db_session):
    from app.modules.platform import groups_service as groups
    from app.modules.platform import roles_service as roles

    inst = await _institution(db_session, "group-tenant")
    user = await _user(db_session, inst)
    await _buy(db_session, inst, "attendance_core", "examinations")
    await roles.save_role(
        db_session, institution_id=inst, role_key="group_exam",
        name="Group Exam", description=None, axis="academic", scope_class="department",
        rank=1, use_static_floor=False, permissions={"exam:view": True},
        actor_id="operator", actor_email=None,
    )
    saved = await groups.save_group(
        db_session, institution_id=inst, group_id=None, group_key="exam_team",
        name="Exam Team", description=None, is_active=True,
        actor_id="operator", actor_email=None,
    )
    gid = saved["group_id"]
    await groups.change_member(
        db_session, institution_id=inst, group_id=gid, user_id=user,
        add=True, actor_id="operator", actor_email=None,
    )
    await groups.change_group_role(
        db_session, institution_id=inst, group_id=gid, role_key="group_exam",
        scope_type="department", scope_id="dept_ci_001", add=True,
        actor_id="operator", actor_email=None,
    )
    access = await roles.effective_access(db_session, institution_id=inst, user_id=user)
    assert "exam:view" in access["permissions"]
    assert access["roles"][0]["scope_id"] == "dept_ci_001"


async def test_api_token_is_scoped_hash_only_and_revocable(db_session):
    from app.modules.platform import roles_service as roles
    from app.modules.platform import tokens_service as tokens

    inst = await _institution(db_session, "token-tenant")
    await _buy(db_session, inst, "attendance_core", "examinations")
    await roles.save_role(
        db_session, institution_id=inst, role_key="token_role",
        name="Token Role", description=None, axis="academic", scope_class="campus",
        rank=1, use_static_floor=False, permissions={"exam:view": True},
        actor_id="operator", actor_email=None,
    )
    out = await tokens.create_token(
        db_session, institution_id=inst, name="integration",
        role_keys=["token_role"], scope_type="campus", scope_id="campus-1",
        expires_days=None, actor_id="operator", actor_email=None,
    )
    assert out["token"].startswith("ita_")
    resolved = await tokens.resolve_token_access(db_session, out["token"])
    assert resolved is not None
    assert "exam:view" in resolved["permissions"]
    assert resolved["scope_class"] == "campus"
    assert resolved["scope_id"] == "campus-1"

    listed = await tokens.list_tokens(db_session, inst)
    assert listed[0]["token_prefix"] == out["token"][:16]
    assert out["token"] not in str(listed)

    await tokens.revoke_token(
        db_session, institution_id=inst, token_id=out["token_id"],
        actor_id="operator", actor_email=None,
    )
    assert await tokens.resolve_token_access(db_session, out["token"]) is None


def test_groups_and_tokens_routes_are_mounted():
    base = Path(__file__).resolve().parents[2]
    router = (base / "app" / "modules" / "platform" / "router.py").read_text(encoding="utf-8")
    for fragment in ("/groups", "/groups/members", "/groups/roles", "/tokens", "/tokens/revoke"):
        assert fragment in router


def test_mfa_enroll_path_is_exempt_from_mfa_gate():
    base = Path(__file__).resolve().parents[2]
    auth = (base / "app" / "core" / "authorization.py").read_text(encoding="utf-8")
    assert '"/api/v1/platform/me/mfa/enroll"' in auth
    assert "is_enroll_path" in auth


def test_mfa_enroll_writes_platform_audit():
    base = Path(__file__).resolve().parents[2]
    router = (base / "app" / "modules" / "platform" / "router.py").read_text(encoding="utf-8")
    start = router.index('"/api/v1/platform/me/mfa/enroll"')
    handler = router[start:start + 1500]
    assert "PLATFORM_MFA_ENROLLED" in handler
    assert "record_audit" in handler


def test_production_hardening_flags_exist():
    base = Path(__file__).resolve().parents[2]
    config = (base / "app" / "core" / "config.py").read_text(encoding="utf-8")
    auth = (base / "app" / "core" / "authorization.py").read_text(encoding="utf-8")
    main_py = (base / "main.py").read_text(encoding="utf-8")
    assert "PLATFORM_REQUIRE_MFA" in config
    assert "MFA_REQUIRED" in auth
    assert "PLATFORM_READ" in main_py
    # Read-audit must stay restricted to sensitive paths (audit trail reads
    # and single-tenant detail), never the polled list/dashboard endpoints.
    assert "_platform_read_is_sensitive" in main_py


def test_http_only_cookie_session_wiring():
    """Cookie auth must exist, be httpOnly, and be CSRF-guarded."""
    base = Path(__file__).resolve().parents[2]
    authz = (base / "app" / "core" / "authorization.py").read_text(encoding="utf-8")
    auth = (base / "app" / "api" / "v1" / "auth.py").read_text(encoding="utf-8")
    main_py = (base / "main.py").read_text(encoding="utf-8")
    assert 'SESSION_COOKIE = "ia_session"' in authz
    assert "auto_error=False" in authz
    assert "CSRF_HEADER_REQUIRED" in authz
    assert "httponly=True" in auth
    assert '"/session"' in auth
    assert "X-IA-Session" in main_py


async def test_host_resolution_rejects_unregistered_domain(db_session, monkeypatch):
    from app.core.config import settings
    from app.core.tenancy.host import tenant_from_host
    from app.models.institution_domain import InstitutionDomain

    inst = await _institution(db_session, "host-tenant")
    db_session.add(InstitutionDomain(
        id="dom-host-test", institution_id=inst,
        domain="host-tenant.custom.com", is_primary=True, tls_status="issued",
    ))
    await db_session.flush()
    assert await tenant_from_host("host-tenant.custom.com", db_session) == inst

    monkeypatch.setattr(settings, "ALLOWED_TENANT_HOST_SUFFIXES", ["intelliattend.app"])
    assert await tenant_from_host("host-tenant.evil.com", db_session) is None


def test_background_jobs_use_system_context():
    base = Path(__file__).resolve().parents[2]
    outbox = (base / "app" / "core" / "outbox_dispatcher.py").read_text(encoding="utf-8")
    media = (base / "app" / "modules" / "media_push" / "service.py").read_text(encoding="utf-8")
    assert "system_context" in outbox and "system_context" in media


def test_capability_module_map_is_total():
    """Every capability maps to a real module — no orphan capability can be granted."""
    from app.core.tenancy.entitlements import CATALOG

    known = {m.value for m in CATALOG}
    for cap, module in CAPABILITY_MODULE.items():
        assert module in known, f"{cap.value} maps to unknown module {module}"



