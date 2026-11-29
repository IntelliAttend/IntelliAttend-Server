"""ReportEngine contract tests.

The promises this makes:

  * a report is defined by rows, not code - defining one needs no route;
  * a computed column is a formula over the row;
  * a formula is **safe**: a school-typed expression cannot reach anything
    it should not;
  * a saved view reorders and hides columns without touching the report;
  * the tenant boundary holds - a report never shows another campus's rows;
  * the report renders to JSON, CSV, XLSX and HTML.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.report_engine import (
    FormulaError,
    ReportEngine,
    ReportNotFoundError,
    UnknownEntityError,
    evaluate_formula,
)
from app.models.base import Base

TENANT_ID = "tenant_a"


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import (
        TenantContext,
        clear_tenant_context,
        set_tenant_context,
    )

    set_tenant_context(TenantContext(tenant_id=TENANT_ID))
    yield
    clear_tenant_context()


@pytest.fixture
async def session():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s
    await engine.dispose()


async def _students(session: AsyncSession, count: int = 3) -> None:
    from app.core.tenancy.repository import stamp_instance
    from app.models.student_profile import StudentProfile
    from app.models.user import User

    for i in range(1, count + 1):
        sid = f"s{i}@{TENANT_ID}.edu"
        user = User(
            id=sid,
            institution_id=TENANT_ID,
            email=sid,
            role="student",
            name=f"Student {i}",
            is_active=True,
        )
        stamp_instance(user)
        session.add(user)
        profile = StudentProfile(
            user_id=sid,
            roll_number=f"26-00{i}",
            section_id="sec-a",
            program_id="p1",
            year=8,
            enrollment_year=2026,
        )
        stamp_instance(profile)
        session.add(profile)
    await session.commit()


# ── the formula evaluator ─────────────────────────────────────────────
def test_arithmetic_over_a_row():
    row = {"agreed": 100.0, "paid": 30.0}
    assert evaluate_formula("agreed - paid", row) == 70.0
    assert evaluate_formula("agreed * 2", row) == 200.0
    assert evaluate_formula("ROUND(agreed / 3, 2)", row) == 33.33


def test_division_by_zero_is_zero_not_an_error():
    assert evaluate_formula("10 / 0", {}) == 0


def test_comparison_and_conditionals():
    row = {"marks": 45}
    assert evaluate_formula('IF(marks > 40, "pass", "fail")', row) == "pass"
    assert evaluate_formula("marks > 60", row) is False


def test_string_helpers():
    row = {"name": "asha"}
    assert evaluate_formula("UPPER(name)", row) == "ASHA"
    assert evaluate_formula('CONCAT("a", name)', row) == "aasha"


def test_a_formula_cannot_reach_the_filesystem():
    """A formula is data a school typed. It must stay arithmetic."""
    with pytest.raises(FormulaError):
        evaluate_formula("__import__('os').system('ls')", {})


def test_a_formula_cannot_read_an_attribute():
    with pytest.raises(FormulaError):
        evaluate_formula("row.__class__", {})


def test_a_formula_cannot_call_an_unknown_function():
    with pytest.raises(FormulaError):
        evaluate_formula("EVAL('1+1')", {})


def test_a_malformed_formula_is_refused():
    with pytest.raises(FormulaError):
        evaluate_formula("agreed +", {})


# ── defining and running ──────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_report_is_defined_by_rows_not_code(session):
    await _students(session)
    result = await ReportEngine.define_report(
        code="student.test",
        name="Student test",
        entity="student",
        columns=[
            {"column_key": "roll", "label": "Roll", "source_field": "roll_number"},
            {"column_key": "section", "label": "Section", "source_field": "section_id"},
        ],
        session=session,
    )
    assert result["columns"] == 2

    run = await ReportEngine.run("student.test", session=session)
    assert run["row_count"] == 3
    assert run["columns"][0]["key"] == "roll"


@pytest.mark.asyncio
async def test_defining_a_report_with_an_unknown_entity_is_refused(session):
    with pytest.raises(UnknownEntityError):
        await ReportEngine.define_report(
            code="bad.report",
            name="Bad",
            entity="not_a_thing",
            columns=[{"column_key": "x", "label": "X", "source_field": "x"}],
            session=session,
        )


@pytest.mark.asyncio
async def test_a_bad_formula_is_refused_at_definition_time(session):
    """A broken formula must not reach production and fail at render time."""
    with pytest.raises(FormulaError):
        await ReportEngine.define_report(
            code="bad.formula",
            name="Bad",
            entity="student",
            columns=[
                {"column_key": "x", "label": "X", "formula": "roll_number +"}
            ],
            session=session,
        )


@pytest.mark.asyncio
async def test_a_computed_column_is_evaluated_per_row(session):
    await _students(session)
    await ReportEngine.define_report(
        code="student.computed",
        name="Student computed",
        entity="student",
        columns=[
            {"column_key": "roll", "label": "Roll", "source_field": "roll_number"},
            {
                "column_key": "year_label",
                "label": "Year label",
                "formula": 'CONCAT("Class ", year)',
            },
        ],
        session=session,
    )
    run = await ReportEngine.run("student.computed", session=session)
    assert run["row_count"] == 3
    assert all(row["year_label"] == "Class 8" for row in run["rows"])


@pytest.mark.asyncio
async def test_filters_narrow_the_report(session):
    await _students(session)
    await ReportEngine.define_report(
        code="student.filtered",
        name="Student filtered",
        entity="student",
        columns=[{"column_key": "roll", "label": "Roll", "source_field": "roll_number"}],
        session=session,
    )
    run = await ReportEngine.run(
        "student.filtered", params={"section_id": "sec-b"}, session=session
    )
    assert run["row_count"] == 0

    run = await ReportEngine.run(
        "student.filtered", params={"section_id": "sec-a"}, session=session
    )
    assert run["row_count"] == 3


@pytest.mark.asyncio
async def test_a_missing_report_is_refused(session):
    with pytest.raises(ReportNotFoundError):
        await ReportEngine.run("no.such.report", session=session)


# ── saved views ───────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_saved_view_reorders_and_hides_columns(session):
    await _students(session)
    await ReportEngine.define_report(
        code="student.views",
        name="Student views",
        entity="student",
        columns=[
            {"column_key": "roll", "label": "Roll", "source_field": "roll_number"},
            {"column_key": "section", "label": "Section", "source_field": "section_id"},
            {"column_key": "year", "label": "Year", "source_field": "year"},
        ],
        session=session,
    )
    await ReportEngine.save_view(
        report_code="student.views",
        name="My view",
        visible_columns=["year", "roll"],
        user_id="u-1",
        session=session,
    )

    run = await ReportEngine.run("student.views", user_id="u-1", session=session)
    keys = [c["key"] for c in run["columns"]]
    assert keys == ["year", "roll", "section"]


@pytest.mark.asyncio
async def test_a_saved_view_cannot_introduce_a_column_the_report_lacks(session):
    await _students(session)
    await ReportEngine.define_report(
        code="student.views2",
        name="Student views 2",
        entity="student",
        columns=[{"column_key": "roll", "label": "Roll", "source_field": "roll_number"}],
        session=session,
    )
    await ReportEngine.save_view(
        report_code="student.views2",
        name="Bogus",
        visible_columns=["roll", "not_a_column"],
        user_id="u-1",
        session=session,
    )
    run = await ReportEngine.run("student.views2", user_id="u-1", session=session)
    assert [c["key"] for c in run["columns"]] == ["roll"]


@pytest.mark.asyncio
async def test_another_users_view_does_not_apply(session):
    await _students(session)
    await ReportEngine.define_report(
        code="student.views3",
        name="Student views 3",
        entity="student",
        columns=[
            {"column_key": "roll", "label": "Roll", "source_field": "roll_number"},
            {"column_key": "year", "label": "Year", "source_field": "year"},
        ],
        session=session,
    )
    await ReportEngine.save_view(
        report_code="student.views3",
        name="Mine",
        visible_columns=["year"],
        user_id="u-1",
        session=session,
    )
    run = await ReportEngine.run("student.views3", user_id="u-2", session=session)
    assert [c["key"] for c in run["columns"]] == ["roll", "year"]


# ── totals and rendering ──────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_total_column_is_summed(session):
    from app.core.tenancy.repository import stamp_instance
    from app.models.fee import FeeReceipt

    for i in range(1, 4):
        receipt = FeeReceipt(
            student_id=f"s{i}@{TENANT_ID}.edu",
            number=f"RCPT00000{i}",
            amount=100.0 * i,
            mode="cash",
        )
        stamp_instance(receipt)
        session.add(receipt)
    await session.commit()

    await ReportEngine.define_report(
        code="fee.totals",
        name="Fee totals",
        entity="fee_receipt",
        columns=[
            {"column_key": "number", "label": "Receipt", "source_field": "number"},
            {"column_key": "amount", "label": "Amount", "source_field": "amount", "is_total": True},
        ],
        session=session,
    )
    run = await ReportEngine.run("fee.totals", session=session)
    assert run["totals"]["amount"] == 600.0


@pytest.mark.asyncio
async def test_the_report_renders_to_every_format(session):
    await _students(session)
    await ReportEngine.define_report(
        code="student.render",
        name="Student render",
        entity="student",
        columns=[{"column_key": "roll", "label": "Roll", "source_field": "roll_number"}],
        session=session,
    )
    for fmt, marker in (
        ("json", b"roll"),
        ("csv", b"Roll"),
        ("xlsx", b"PK"),
        ("html", b"<table>"),
    ):
        content, content_type = await ReportEngine.render(
            "student.render", fmt=fmt, session=session
        )
        assert content, f"{fmt} rendered empty"
        assert marker in content, f"{fmt} output missing {marker!r}"
        assert content_type


# ── the tenant boundary ───────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_report_never_shows_another_tenants_rows(session):
    """The report engine reads through scope_select like everything else."""
    from app.core.tenancy.context import (
        TenantContext,
        clear_tenant_context,
        set_tenant_context,
    )
    from app.core.tenancy.repository import stamp_instance
    from app.models.student_profile import StudentProfile
    from app.models.user import User

    set_tenant_context(TenantContext(tenant_id="tenant_b"))
    sid = "other@tenant_b.edu"
    user = User(
        id=sid, institution_id="tenant_b", email=sid, role="student", name="Other", is_active=True
    )
    stamp_instance(user)
    session.add(user)
    profile = StudentProfile(user_id=sid, roll_number="26-999", section_id="sec-b")
    stamp_instance(profile)
    session.add(profile)
    await session.commit()

    set_tenant_context(TenantContext(tenant_id=TENANT_ID))
    await _students(session)
    await ReportEngine.define_report(
        code="student.boundary",
        name="Student boundary",
        entity="student",
        columns=[{"column_key": "roll", "label": "Roll", "source_field": "roll_number"}],
        session=session,
    )
    run = await ReportEngine.run("student.boundary", session=session)
    rolls = [row["roll"] for row in run["rows"]]
    assert "26-999" not in rolls
    clear_tenant_context()
