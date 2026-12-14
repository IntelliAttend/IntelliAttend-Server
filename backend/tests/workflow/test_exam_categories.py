"""The examination-category catalogue and the setup lookups it feeds.

The Examination Setup ``Category`` dropdown is derived from the institution's
own ``institution_type``: a school tenant is offered school categories, a
college/university tenant higher-education ones. These tests pin that mapping,
the API payload ``ExamSetupService.categories`` returns, and the fact that the
wider ``examinations.category`` CHECK accepts the new vocabulary while every
legacy value still validates.
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.authorization import AuthContext
from app.core.exam_categories import (
    EXAM_CATEGORY_VALUES,
    categories_for_institution_type,
    exam_audience_for_institution_type,
    exam_category_labels,
)
from app.models.base import Base
from app.models.department import Department
from app.models.exam_management import Examination
from app.models.institution import Institution
from app.modules.exam_management.errors import ExamValidationError
from app.modules.exam_management.schemas import ExaminationCreate, ExaminationUpdate
from app.modules.exam_management.service import ExaminationService, ExamSetupService

TENANT_ID = "tenant_a"
LEGACY_VALUES = ("internal_assessment", "mid_term", "semester_end", "school")


def make_ctx(institution_id: str = TENANT_ID) -> AuthContext:
    return AuthContext(
        uid="u-admin",
        user_id="u-admin",
        email="admin@example.com",
        name="Admin",
        role="admin",
        institution_id=institution_id,
        permissions=[],
    )


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import (
        TenantContext,
        clear_tenant_context,
        set_tenant_context,
    )

    set_tenant_context(TenantContext(tenant_id=TENANT_ID, user_id="u-admin", role="admin"))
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
        s.add(
            Institution(
                id=TENANT_ID,
                name="School",
                code="SCH",
                slug="school",
                institution_type="k12",
            )
        )
        s.add(
            Institution(
                id="tenant_college",
                name="College",
                code="COL",
                slug="college",
                institution_type="college",
            )
        )
        await s.commit()
        yield s
    await engine.dispose()


def test_audience_is_derived_from_institution_type() -> None:
    assert exam_audience_for_institution_type("k12") == "school"
    assert exam_audience_for_institution_type("coaching") == "school"
    assert exam_audience_for_institution_type("college") == "college"
    assert exam_audience_for_institution_type("university") == "college"
    # Unknown/None falls back to the higher-education system, never a school one.
    assert exam_audience_for_institution_type(None) == "college"


def test_school_and_college_lists_are_the_expected_ones() -> None:
    school = [o.value for o in categories_for_institution_type("k12")]
    assert school == [
        "formative_assessment",
        "summative_assessment",
        "unit_test",
        "periodic_test",
        "quarterly_examination",
        "half_yearly_examination",
        "annual_examination",
        "pre_board_examination",
        "board_examination",
        "practical_examination",
    ]
    college = [o.value for o in categories_for_institution_type("university")]
    assert college == [
        "mid_term_examination",
        "internal_assessment",
        "semester_examination",
        "end_semester_examination",
        "supplementary_examination",
        "backlog_examination",
        "improvement_examination",
        "re_examination",
        "practical_examination",
        "viva_voce",
    ]
    # The two lists share Practical Examination but are otherwise distinct.
    assert set(school) & set(college) == {"practical_examination"}


def test_catalogue_covers_legacy_values_with_labels() -> None:
    labels = exam_category_labels()
    for value in LEGACY_VALUES:
        assert value in labels
    for value in EXAM_CATEGORY_VALUES:
        assert labels[value]


async def test_categories_endpoint_returns_school_list(session) -> None:
    out = await ExamSetupService.categories(session, ctx=make_ctx())
    assert out["institution_type"] == "k12"
    assert out["audience"] == "school"
    values = [c["value"] for c in out["categories"]]
    assert "formative_assessment" in values
    assert "viva_voce" not in values
    # all_categories keeps the legacy vocabulary for label lookups.
    all_values = {c["value"] for c in out["all_categories"]}
    assert set(LEGACY_VALUES) <= all_values


async def test_categories_endpoint_returns_college_list(session) -> None:
    out = await ExamSetupService.categories(session, ctx=make_ctx("tenant_college"))
    assert out["institution_type"] == "college"
    assert out["audience"] == "college"
    values = [c["value"] for c in out["categories"]]
    assert "viva_voce" in values
    assert "formative_assessment" not in values


@pytest.mark.parametrize("category", EXAM_CATEGORY_VALUES)
async def test_model_check_accepts_every_catalogue_value(session, category) -> None:
    session.add(
        Examination(
            id=f"exam-{category}",
            institution_id=TENANT_ID,
            name="Exam",
            category=category,
            academic_year="2026-27",
        )
    )
    await session.flush()
    await session.rollback()


async def test_model_check_rejects_an_unknown_category(session) -> None:
    session.add(
        Examination(
            id="exam-bad",
            institution_id=TENANT_ID,
            name="Exam",
            category="not_a_category",
            academic_year="2026-27",
        )
    )
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


def test_create_schema_accepts_new_and_legacy_categories() -> None:
    assert (
        ExaminationCreate(name="Annual", category="annual_examination", academic_year="2026-27")
        .category
        == "annual_examination"
    )
    assert (
        ExaminationCreate(name="Old", category="semester_end", academic_year="2026-27").category
        == "semester_end"
    )


def test_schemas_reject_an_unknown_category() -> None:
    with pytest.raises(ValueError):
        ExaminationCreate(name="Bad", category="nope", academic_year="2026-27")
    with pytest.raises(ValueError):
        ExaminationUpdate(category="nope")


async def test_departments_are_scoped_to_the_caller_tenant(session) -> None:
    from app.core.tenancy.context import TenantContext, set_tenant_context

    session.add_all(
        [
            Department(id="dept_a", institution_id=TENANT_ID, name="Alpha", code="A"),
            Department(id="dept_b", institution_id="tenant_college", name="Beta", code="B"),
            Institution(id="tenant_empty", name="Empty", slug="empty", institution_type="k12"),
        ]
    )
    await session.commit()

    rows = await ExamSetupService.departments(session)
    assert [row["id"] for row in rows] == ["dept_a"]

    # A tenant with no departments gets an empty list, never a fallback.
    set_tenant_context(TenantContext(tenant_id="tenant_empty", user_id="u", role="admin"))
    assert await ExamSetupService.departments(session) == []


async def test_new_category_and_department_round_trip(session) -> None:
    session.add(
        Department(id="dept_cs", institution_id=TENANT_ID, name="Computer Science", code="CS")
    )
    await session.commit()

    created = await ExaminationService.create(
        session,
        make_ctx(),
        fields={
            "name": "Semester Exam",
            "category": "semester_examination",
            "academic_year": "2026-27",
            "department_id": "dept_cs",
            "settings_json": {},
        },
    )
    assert created["category"] == "semester_examination"
    assert created["department_id"] == "dept_cs"

    fetched = await ExaminationService.get(session, created["id"])
    assert fetched["category"] == "semester_examination"
    assert fetched["department_id"] == "dept_cs"


async def test_foreign_department_is_rejected(session) -> None:
    session.add(
        Department(
            id="dept_other",
            institution_id="tenant_college",
            name="Other",
            code="OTH",
        )
    )
    await session.commit()

    with pytest.raises(ExamValidationError) as caught:
        await ExaminationService.create(
            session,
            make_ctx(),
            fields={
                "name": "Leaky",
                "category": "semester_examination",
                "academic_year": "2026-27",
                "department_id": "dept_other",
                "settings_json": {},
            },
        )
    assert caught.value.code == "DEPARTMENT_NOT_FOUND"
