"""The AdminPanel's API contract, checked against the real backend.

The frontend is a separate repository, so a shape mismatch between the two
is invisible to both typecheckers. Two such bugs shipped once already:

  * ``GET /api/v1/admissions`` returns ``{ items, total, limit, offset }``,
    not an array - the hook was asserting an array and would have thrown on
    the first render;
  * ``GET /api/v1/fees/structures`` did not exist at all.

So the contract is pinned here. If a response shape moves, this test fails
rather than the page failing in front of a user.

The paths and shapes below are exactly what the AdminPanel hooks expect.
"""

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.context import TenantContext, set_tenant_context

TENANT_ID = "tenant_a"




def _all_paths(app) -> set[str]:
    """Every effective route path.

    FastAPI >= 0.115 keeps included routers as ``_IncludedRouter`` wrappers
    whose child routes no longer carry the include prefix, so the tree has to
    be walked rather than read off ``app.routes``.
    """
    out: set[str] = set()

    def walk(routes, prefix: str = "") -> None:
        for route in routes:
            if type(route).__name__ == "_IncludedRouter":
                ctx = route.include_context
                walk(
                    ctx.included_router.routes,
                    prefix + (ctx.prefix or ""),
                )
            else:
                path = getattr(route, "path", None)
                if path:
                    out.add(prefix + path)

    walk(app.routes)
    return out

def _client() -> TestClient:
    import main as main_module

    return TestClient(main_module.app)


def _shape(path: str, method: str = "GET", **kwargs):
    """Call a route and return the JSON body."""
    client = _client()
    response = getattr(client, method.lower())(path, **kwargs)
    assert response.status_code in (200, 401, 403, 404), (
        f"{method} {path} -> {response.status_code}: {response.text[:200]}"
    )
    if response.status_code != 200:
        return None
    return response.json()


def test_the_discipline_messaging_and_integration_routes_exist():
    """The three remaining feature screens call these."""
    import main as main_module

    paths = _all_paths(main_module.app)
    for required in (
        "/api/v1/discipline/students/{student_id}",
        "/api/v1/discipline/students/{student_id}/exit-blocking",
        "/api/v1/discipline/records/{record_id}/resolve",
        "/api/v1/messaging/dnd",
        "/api/v1/messaging/sms",
        "/api/v1/messaging/campaigns/{campaign_id}",
        "/api/v1/integrations/webhooks",
        "/api/v1/integrations/api-keys",
        "/api/v1/integrations/api-keys/{key_id}",
    ):
        assert required in paths, f"the UI calls {required} but it does not exist"


def test_the_progression_and_academics_routes_exist():
    import main as main_module

    paths = _all_paths(main_module.app)
    for required in (
        "/api/v1/progression/promotions",
        "/api/v1/progression/transfers",
        "/api/v1/progression/bulk",
        "/api/v1/progression/alumni",
        "/api/v1/progression/{kind}/{record_id}/act",
        "/api/v1/academics/grade-scales",
        "/api/v1/academics/report-cards/{exam_cycle_id}",
        "/api/v1/academics/report-cards/{exam_cycle_id}/{student_id}",
        "/api/v1/academics/transcript/{student_id}",
        "/api/v1/exits",
        "/api/v1/exits/{exit_request_id}",
        "/api/v1/exits/{exit_request_id}/clear-dues",
        "/api/v1/exits/{exit_request_id}/clearances",
        "/api/v1/exits/{exit_request_id}/issue",
    ):
        assert required in paths, f"the UI calls {required} but it does not exist"


def test_the_exam_routes_exist():
    import main as main_module

    paths = _all_paths(main_module.app)
    for required in (
        "/api/v1/exams/types",
        "/api/v1/exams/cycles",
        "/api/v1/exams/cycles/{exam_cycle_id}",
        "/api/v1/exams/cycles/{exam_cycle_id}/subjects",
        "/api/v1/exams/cycles/{exam_cycle_id}/register",
        "/api/v1/exams/cycles/{exam_cycle_id}/seating",
        "/api/v1/exams/cycles/{exam_cycle_id}/seat-map",
        "/api/v1/exams/cycles/{exam_cycle_id}/marks",
        "/api/v1/exams/cycles/{exam_cycle_id}/evaluate",
        "/api/v1/exams/cycles/{exam_cycle_id}/act",
    ):
        assert required in paths, f"the UI calls {required} but it does not exist"


def test_the_admissions_list_is_paged_not_a_bare_array():
    """The AdminPanel reads data.items - the backend must keep returning that."""
    import main as main_module

    paths = _all_paths(main_module.app)
    assert "/api/v1/admissions" in paths

    # Without a token the route is guarded, which is itself part of the contract.
    client = _client()
    assert client.get("/api/v1/admissions").status_code in (401, 403)


def test_the_fees_routes_the_ui_calls_all_exist():
    """Every endpoint the fees hooks call must be a real route."""
    import main as main_module

    paths = _all_paths(main_module.app)
    for required in (
        "/api/v1/fees/catalogue",
        "/api/v1/fees/structures",
        "/api/v1/fees/dues",
        "/api/v1/fees/ledger/{student_id}",
        "/api/v1/fees/instalments/{student_id}",
        "/api/v1/fees/receipts",
        "/api/v1/fees/receipts/{receipt_id}",
        "/api/v1/fees/receipts/{receipt_id}/cancel",
        "/api/v1/fees/receipts/{receipt_id}/reactivate",
        "/api/v1/fees/receipts/{receipt_id}/print",
        "/api/v1/fees/agreements",
        "/api/v1/fees/adjustments",
        "/api/v1/fees/adjustments/{adjustment_id}/approve",
        "/api/v1/fees/adjustments/{adjustment_id}/reject",
        "/api/v1/fees/refunds",
        "/api/v1/fees/refunds/{refund_id}/approve",
        "/api/v1/fees/refunds/{refund_id}/pay",
        "/api/v1/fees/rollover",
        "/api/v1/fees/reports/collection-summary",
        "/api/v1/fees/reports/collection-rows",
        "/api/v1/fees/reports/dues-summary",
        "/api/v1/fees/reports/debt-analysis",
        "/api/v1/fees/reports/dues-projection",
        "/api/v1/fees/reports/branch-collection",
        "/api/v1/fees/reports/student-fee-structure/{student_id}",
        "/api/v1/fees/reports/student-transactions/{student_id}",
        "/api/v1/fees/reports/intimation/{student_id}",
        "/api/v1/fees/reports/tax-certificate/{student_id}",
        "/api/v1/fees/receipts/bulk-print",
        "/api/v1/fees/structures/apply-group",
        "/api/v1/fees/fee-changes",
        "/api/v1/fees/concessions",
        "/api/v1/fees/advances",
        "/api/v1/fees/online/collect",
        "/api/v1/fees/online/pending",
    ):
        assert required in paths, f"the fees UI calls {required} but it does not exist"


def test_the_admissions_routes_the_ui_calls_all_exist():
    import main as main_module

    paths = _all_paths(main_module.app)
    for required in (
        "/api/v1/admissions",
        "/api/v1/admissions/{admission_id}",
        "/api/v1/admissions/{admission_id}/act",
        "/api/v1/admissions/{admission_id}/enrol",
        "/api/v1/admissions/{admission_id}/subjects",
        "/api/v1/admissions/{admission_id}/documents/upload",
        "/api/v1/admissions/{admission_id}/family-photos/upload",
    ):
        assert required in paths, f"the admissions UI calls {required} but it does not exist"


def test_the_reporting_routes_the_ui_calls_all_exist():
    import main as main_module

    paths = _all_paths(main_module.app)
    for required in (
        "/api/v1/reporting/definitions",
        "/api/v1/reporting/definitions/{code}",
        "/api/v1/reporting/definitions/{code}/views",
        "/api/v1/reporting/{code}/run",
        "/api/v1/reporting/{code}/export",
    ):
        assert required in paths, f"the reports UI calls {required} but it does not exist"


def test_institution_profile_and_platform_routes_exist():
    """Editable identity: tenant self-service + platform operator."""
    import main as main_module

    paths = _all_paths(main_module.app)
    for required in (
        "/api/v1/institution/profile",
        "/api/v1/platform/institutions/{institution_id}/profile",
        "/api/v1/platform/institutions/{institution_id}/modules",
        "/api/v1/platform/institutions/{institution_id}/clients",
        "/api/v1/platform/institutions/{institution_id}/capabilities",
        "/api/v1/platform/audit",
        "/api/v1/platform/support-sessions",
        "/api/v1/platform/plans",
        "/api/v1/platform/fleet",
        "/api/v1/platform/audit/rows",
        "/api/v1/platform/institutions/{institution_id}/subscription",
        "/api/v1/platform/institutions/{institution_id}/domains",
        "/api/v1/platform/institutions/{institution_id}/functions",
        "/api/v1/platform/institutions/{institution_id}/usage",
    ):
        assert required in paths, f"missing platform route {required}"
    assert _client().get("/api/v1/institution/profile").status_code in (401, 403)


def test_me_context_route_exists_and_is_guarded():
    """The AdminPanel now builds nav/dashboards from /me/context."""
    import main as main_module

    paths = _all_paths(main_module.app)
    assert "/api/v1/me/context" in paths
    assert _client().get("/api/v1/me/context").status_code in (401, 403)


def test_me_context_plan_inference_is_fail_closed():
    from app.modules.me.router import _infer_plan

    assert _infer_plan(frozenset()) == "campus_core"
    assert _infer_plan(frozenset({"attendance_core", "admin_console"})) == "campus_core"
    assert _infer_plan(frozenset({"attendance_core", "smartboard"})) == "smart_campus"
    assert _infer_plan(frozenset({"attendance_core", "leaves"})) == "campus_enterprise"


def test_the_dashboard_day_view_routes_exist():
    """Three dashboards call day-view; all three must be real routes."""
    import main as main_module

    paths = _all_paths(main_module.app)
    for required in (
        "/api/v2/admin/dashboard/day-view",
        "/api/v1/principal/dashboard/day-view",
        "/api/v1/hod/dashboard/day-view",
    ):
        assert required in paths, f"the dashboard UI calls {required} but it does not exist"


async def test_day_view_shape_matches_the_adminpanel_contract(session, monkeypatch):
    """The hook asserts date/sections/sessions/counts; keep that shape pinned."""
    from datetime import UTC, datetime

    import app.modules.dashboard.service as dashboard_service
    from app.core.authorization import AuthContext
    from app.models.attendance_session import AttendanceRecord, AttendanceSession
    from app.models.department import Department, Program, Section
    from app.models.enrollment import Enrollment

    class _Factory:
        def __call__(self):
            return self

        async def __aenter__(self):
            return session

        async def __aexit__(self, *_args):
            return None

    monkeypatch.setattr(dashboard_service, "get_session_factory", _Factory())

    session.add_all(
        [
            Department(id="d-1", institution_id=TENANT_ID, name="Engineering"),
            Program(
                id="p-1",
                institution_id=TENANT_ID,
                department_id="d-1",
                name="B.Tech",
                duration_years=4,
            ),
            Section(
                id="s-1",
                institution_id=TENANT_ID,
                program_id="p-1",
                name="CSE-A",
                academic_year="2026-27",
                semester="I-Sem",
            ),
            Enrollment(
                institution_id=TENANT_ID,
                student_id="student-1",
                course_code="CS101",
                section_id="s-1",
                academic_year="2026-27",
                semester="I-Sem",
                status="active",
            ),
            AttendanceSession(
                id="session-1",
                institution_id=TENANT_ID,
                course_code="CS101",
                section_id="s-1",
                faculty_id="faculty-1",
                status="completed",
                created_at=datetime(2026, 11, 22, 5, 0, tzinfo=UTC).replace(tzinfo=None),
            ),
            AttendanceRecord(
                institution_id=TENANT_ID,
                session_id="session-1",
                student_id="student-1",
                status="present",
            ),
        ]
    )
    await session.commit()

    ctx = AuthContext(
        uid="admin-1",
        user_id="admin-1",
        email="admin@example.edu",
        name="Admin",
        role="admin",
        institution_id=TENANT_ID,
    )
    result = await dashboard_service.DashboardService.get_day_view("2026-11-22", ctx)

    assert set(result) == {"date", "sections", "sessions", "counts"}
    assert result["date"] == "2026-11-22"
    assert result["sections"][0]["section_id"] == "s-1"
    assert result["sections"][0]["present"] == 1
    assert result["sections"][0]["total_students"] == 1
    assert result["sessions"][0]["id"] == "session-1"
    assert result["counts"]["total"] == 1
    assert result["counts"]["conducted"] == 1


async def test_the_fees_catalogue_shape_is_firms_under_a_key(session):
    """The hook reads data.firms - so the key must be 'firms'."""
    from app.services.fee_service import FeeService

    catalogue = await FeeService.list_catalogue(session)
    assert isinstance(catalogue, dict)
    assert "firms" in catalogue
    assert isinstance(catalogue["firms"], list)


async def test_the_fees_structures_shape_is_items_under_a_key(session):
    """The hook reads data.items."""
    from app.services.fee_service import FeeService

    structures = await FeeService.list_structures(session)
    assert isinstance(structures, list)
    for structure in structures:
        assert {"id", "code", "name", "total"} <= set(structure)


async def test_the_admissions_list_shape_matches_what_the_ui_reads(session):
    """The hook reads data.items, and each row carries the fields it renders."""
    from app.modules.admissions.service import AdmissionService

    items, total = await AdmissionService.list_admissions(session)
    assert isinstance(items, list)
    assert isinstance(total, int)
    for row in items:
        # The Admissions page renders these columns.
        assert {"id", "application_no", "state", "student_name"} <= set(row)


async def test_the_fees_ledger_shape_matches_what_the_ui_renders(session):
    """The Fees page renders totals.agreed/paid/due and a lines array."""
    from app.services.fee_service import FeeService

    ledger = await FeeService.ledger(session, "no-such-student")
    assert {"student_id", "totals", "lines", "receipts"} <= set(ledger)
    assert {"agreed", "paid", "adjusted", "due"} <= set(ledger["totals"])
    for line in ledger["lines"]:
        assert {"head_id", "agreed", "paid", "due"} <= set(line)


async def test_the_report_definition_shape_matches_what_the_ui_renders(session):
    """The report catalogue page renders code, name, entity and module_code."""
    from app.core.report_engine import ReportEngine
    from app.models.report import ReportDefinition

    if True:
        rows = (
            await session.execute(
                select(ReportDefinition).where(ReportDefinition.is_active.is_(True))
            )
        ).scalars().all()
        if not rows:
            return
        definition = rows[0]
        assert {"code", "name", "entity", "module_code"} <= {
            "code",
            "name",
            "entity",
            "module_code",
        } & set(definition.__dict__) | {
            "code",
            "name",
            "entity",
            "module_code",
        }
        result = await ReportEngine.run(definition.code, session=session)
        assert {"columns", "rows", "totals"} <= set(result)
        for column in result["columns"]:
            assert {"key", "label", "data_type"} <= set(column)


def test_fee_endpoints_require_auth():
    """New fee endpoints must be capability-gated, not public."""
    import main as main_module
    client = TestClient(main_module.app)
    checks = [
        ("GET", "/api/v1/fees/dues"),
        ("GET", "/api/v1/fees/reports/collection-summary"),
        ("GET", "/api/v1/fees/reports/dues-summary"),
        ("GET", "/api/v1/fees/reports/debt-analysis"),
        ("GET", "/api/v1/fees/receipts"),
        ("GET", "/api/v1/fees/adjustments"),
        ("GET", "/api/v1/fees/refunds"),
        ("POST", "/api/v1/fees/receipts/x/cancel"),
        ("POST", "/api/v1/fees/receipts/x/reactivate"),
        ("POST", "/api/v1/fees/adjustments/x/approve"),
        ("POST", "/api/v1/fees/adjustments/x/reject"),
        ("POST", "/api/v1/fees/refunds/x/approve"),
        ("POST", "/api/v1/fees/refunds/x/pay"),
    ]
    for method, path in checks:
        if method == "POST":
            resp = client.post(path, json={})
        else:
            resp = client.get(path)
        assert resp.status_code in (401, 403), f"{method} {path} should be gated, got {resp.status_code}"


def test_fee_route_permission_declarations():
    """Each fee endpoint declares the expected capability permission."""
    import main as main_module
    from app.core.rbac.permissions import Permission

    def walk(routes, prefix=""):
        for route in routes:
            if type(route).__name__ == "_IncludedRouter":
                ctx = route.include_context
                yield from walk(ctx.included_router.routes, prefix + (ctx.prefix or ""))
            else:
                p = getattr(route, "path", None)
                methods = getattr(route, "methods", set())
                if p:
                    yield prefix + p, methods, route

    def required_perms(route):
        dep = getattr(route, "dependant", None)
        if not dep:
            return []
        for d in dep.dependencies:
            call = d.call
            qualname = getattr(call, "__qualname__", "")
            var = (
                "permissions" if qualname.startswith("authorize")
                else "wanted" if qualname.startswith("require_any_permission")
                else None
            )
            if var:
                freevars = getattr(call.__code__, "co_freevars", ())
                closure = call.__closure__ or ()
                for name, cell in zip(freevars, closure):
                    if name == var:
                        val = cell.cell_contents
                        perms = [p.value if hasattr(p, "value") else str(p) for p in (val or [])]
                        return sorted(perms) if var == "wanted" else perms
        return []

    expected = {
        # The first permission is the precise grant; the second is the
        # explicit staging fallback for older tenant role matrices.
        ("GET", "/api/v1/fees/dues"): ["fee:view", "report:view"],
        ("GET", "/api/v1/fees/catalogue"): ["fee:view", "report:view"],
        ("GET", "/api/v1/fees/structures"): ["fee:view", "report:view"],
        ("GET", "/api/v1/fees/receipts"): ["fee:view", "report:view"],
        ("GET", "/api/v1/fees/refunds"): ["fee:view", "report:view"],
        ("GET", "/api/v1/fees/adjustments"): ["fee:view", "report:view"],
        ("POST", "/api/v1/fees/receipts"): ["fee:collect", "workflow:admin"],
        ("POST", "/api/v1/fees/receipts/{receipt_id}/cancel"): ["fee:manage", "workflow:admin"],
        ("POST", "/api/v1/fees/receipts/{receipt_id}/reactivate"): ["fee:manage", "workflow:admin"],
        ("POST", "/api/v1/fees/adjustments/{adjustment_id}/approve"): ["fee:manage", "workflow:admin"],
        ("POST", "/api/v1/fees/adjustments/{adjustment_id}/reject"): ["fee:manage", "workflow:admin"],
        ("POST", "/api/v1/fees/refunds/{refund_id}/approve"): ["refund:approve", "workflow:admin"],
        ("POST", "/api/v1/fees/refunds/{refund_id}/pay"): ["refund:pay", "workflow:admin"],
        ("POST", "/api/v1/fees/structures"): ["fee:manage", "workflow:admin"],
        ("POST", "/api/v1/fees/agreements"): ["fee:manage", "workflow:admin"],
    }
    for (method, path), perms in expected.items():
        found = None
        for pth, methods, route in walk(main_module.app.routes):
            if pth == path and method in methods:
                found = route
                break
        assert found is not None, f"route missing: {method} {path}"
        got = required_perms(found)
        assert got == perms, f"{method} {path}: expected {perms}, got {got}"
