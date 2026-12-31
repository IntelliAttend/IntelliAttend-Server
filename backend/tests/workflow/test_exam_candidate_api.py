"""Phase 4: HTTP contract tests for candidate groups and final selection.

These drive the real FastAPI routes (including the route-level
``exam:paper_manage`` dependency and the tenant module gate) against an
isolated in-memory database. The live working database is never touched.

The identity resolver is patched at the same seams the product uses
(Firebase verification, the user row, the tenant context and the permission
snapshot), so authorization is still enforced by the real ``authorize()``
dependency: a faculty context without ``exam:paper_manage`` gets a 403 from
the route itself, not from the test.
"""

from __future__ import annotations
import os

import hashlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

pytestmark = pytest.mark.skipif(os.getenv("INTELLIATTEND_TEST_POSTGRES") == "1", reason="SQLite-only fixture harness; covered by CI Test job")
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.core.authorization as authz
import app.core.tenancy.context as tenancy_ctx
import app.models  # noqa: F401 - register every model
import main as app_module
from app.core.authorization import AuthContext
from app.core.rbac.permissions import Permission
from app.core.tenancy.context import (
    TenantContext,
    clear_tenant_context,
    set_tenant_context,
)
from app.core.tenancy.entitlements import Module
from app.models.base import Base
from app.models.exam_management import (
    Examination,
    ExamPaper,
    ExamPaperAssignment,
    ExamPaperGroup,
    ExamPaperSubmission,
    ExamPaperVersion,
    ExamTemplate,
)
from app.models.institution import Institution
from app.models.user import User
from app.modules.exam_management import router as exam_router
from app.repositories.user_repository import UserRepository

TENANT = "tenant_a"
OTHER_TENANT = "tenant_b"
ALL_BRANCH = [
    Permission.EXAM_TEMPLATE_MANAGE,
    Permission.EXAM_PAPER_MANAGE,
    Permission.EXAM_PAPER_ASSIGN,
    Permission.EXAM_PAPER_REVIEW,
]
FACULTY_PERMS = [Permission.EXAM_PAPER_CONTRIBUTE]


def make_ctx(
    user_id: str = "u-admin",
    *,
    role: str = "admin",
    institution_id: str = TENANT,
    permissions: list[Permission] | None = None,
) -> AuthContext:
    return AuthContext(
        uid=user_id,
        user_id=user_id,
        email=f"{user_id}@example.com",
        name=user_id,
        role=role,
        institution_id=institution_id,
        permissions=[
            p.value for p in (permissions if permissions is not None else ALL_BRANCH)
        ],
        auth_time=int(datetime.now(UTC).timestamp()),  # type: ignore[arg-type]
    )


async def _seed(factory) -> dict:
    now = datetime.now(UTC)
    async with factory() as session:
        session.add_all(
            [
                Institution(id=TENANT, name="Test", code="tst", slug="test", status="active"),
                Institution(
                    id=OTHER_TENANT, name="Other", code="oth", slug="other", status="active"
                ),
                User(
                    id="u-admin",
                    institution_id=TENANT,
                    email="u-admin@example.com",
                    role="admin",
                    name="Admin",
                    auth_status="active",
                    is_active=True,
                ),
                User(
                    id="u-fac-1",
                    institution_id=TENANT,
                    email="u-fac-1@example.com",
                    role="faculty",
                    name="Faculty One",
                    auth_status="active",
                    is_active=True,
                ),
                User(
                    id="u-fac-2",
                    institution_id=TENANT,
                    email="u-fac-2@example.com",
                    role="faculty",
                    name="Faculty Two",
                    auth_status="active",
                    is_active=True,
                ),
                ExamTemplate(
                    institution_id=TENANT,
                    name="API Template",
                    code="api-tpl",
                    design_json={"page": {"size": "A4"}},
                ),
                Examination(
                    institution_id=TENANT,
                    name="Mid Term",
                    academic_year="2026-27",
                    settings_json={},
                ),
            ]
        )
        await session.flush()
        template = (
            await session.execute(
                select(ExamTemplate).where(ExamTemplate.institution_id == TENANT)
            )
        ).scalar_one()
        exam = (
            await session.execute(
                select(Examination).where(Examination.institution_id == TENANT)
            )
        ).scalar_one()

        group = ExamPaperGroup(
            institution_id=TENANT,
            examination_id=exam.id,
            subject_name="JAVA",
            subject_code="R22A6678",
            subject_key="r22a6678",
            template_id=template.id,
            created_by="u-admin",
        )
        session.add(group)
        await session.flush()

        ids = {
            "group_id": group.id,
            "exam_id": exam.id,
            "template_id": template.id,
        }
        for index, faculty_id in enumerate(("u-fac-1", "u-fac-2"), start=1):
            paper = ExamPaper(
                institution_id=TENANT,
                examination_id=exam.id,
                template_id=template.id,
                group_id=group.id,
                paper_code=f"EXM-API000{index}",
                title="JAVA",
                subject_name="JAVA",
                subject_code="R22A6678",
                status="locked",
                current_version_no=1,
                created_by="u-admin",
            )
            session.add(paper)
            await session.flush()
            version = ExamPaperVersion(
                institution_id=TENANT,
                paper_id=paper.id,
                version_no=1,
                version_label=f"{paper.paper_code}-V1",
                status="locked",
                is_current=True,
                created_by=faculty_id,
                content_hash="a" * 64,
                content_snapshot={"sections": []},
                submitted_at=now,
                locked_at=now,
            )
            assignment = ExamPaperAssignment(
                institution_id=TENANT,
                paper_id=paper.id,
                faculty_user_id=faculty_id,
                assigned_by="u-admin",
                status="completed",
                assignment_token_hash=hashlib.sha256(
                    f"token-{index}".encode()
                ).hexdigest(),
                deadline_at=now + timedelta(days=2),
                token_expires_at=now + timedelta(days=3),
                instructions=f"Instructions {index}",
            )
            session.add_all([version, assignment])
            await session.flush()
            submission = ExamPaperSubmission(
                institution_id=TENANT,
                paper_id=paper.id,
                version_id=version.id,
                assignment_id=assignment.id,
                submitted_by=faculty_id,
                submission_status="locked",
                content_hash="a" * 64,
                content_snapshot={"sections": []},
                submitted_at=now,
            )
            session.add(submission)
            await session.flush()
            ids.update(
                {
                    f"paper_{index}": paper.id,
                    f"version_{index}": version.id,
                    f"assignment_{index}": assignment.id,
                    f"submission_{index}": submission.id,
                }
            )

        draft_paper = ExamPaper(
            institution_id=TENANT,
            examination_id=exam.id,
            template_id=template.id,
            group_id=group.id,
            paper_code="EXM-API0003",
            title="JAVA",
            subject_name="JAVA",
            subject_code="R22A6678",
            status="assigned",
            current_version_no=1,
            created_by="u-admin",
        )
        session.add(draft_paper)
        await session.flush()
        draft_version = ExamPaperVersion(
            institution_id=TENANT,
            paper_id=draft_paper.id,
            version_no=1,
            version_label=f"{draft_paper.paper_code}-V1",
            status="draft",
            is_current=True,
            created_by="u-admin",
        )
        session.add(draft_version)
        await session.commit()
        ids.update(
            {
                "draft_paper_id": draft_paper.id,
                "draft_version_id": draft_version.id,
            }
        )
        return ids


class ApiHarness(SimpleNamespace):
    def act_as(self, ctx: AuthContext, *, tenant_id: str = TENANT) -> None:
        self.state["ctx"] = ctx
        self.state["tenant"] = TenantContext(
            tenant_id=tenant_id,
            user_id=ctx.user_id,
            role=ctx.role,
            modules=frozenset({Module.EXAMINATIONS, Module.ADMIN_CONSOLE}),
        )
        set_tenant_context(self.state["tenant"])


@pytest.fixture
async def api(monkeypatch):
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(exam_router, "get_session_factory", lambda: factory)

    state: dict = {"ctx": make_ctx(), "tenant": None}

    async def fake_verify(_token: str):
        return {
            "uid": "u-admin",
            "auth_time": int(datetime.now(UTC).timestamp()),
            "email": "u-admin@example.com",
        }

    async def fake_build(_user, _decoded):
        set_tenant_context(state["tenant"])
        return state["ctx"]

    async def fake_resolve(_user, _decoded, **_kwargs):
        return state["tenant"]

    async def fake_permissions(_user, _tenant, _fallback, _ctx=None):
        return list(state["ctx"].permissions)

    fake_user = SimpleNamespace(
        id="u-admin",
        institution_id=TENANT,
        email="u-admin@example.com",
        name="Admin",
        role="admin",
        auth_status="active",
        is_active=True,
        deleted_at=None,
        firebase_uid="u-admin",
        permission_revoked_at=None,
    )

    monkeypatch.setattr(authz, "_verify_firebase_token", fake_verify)
    monkeypatch.setattr(authz, "_build_auth_context", fake_build)
    monkeypatch.setattr(authz, "_resolve_permissions", fake_permissions)
    monkeypatch.setattr(tenancy_ctx, "resolve_tenant_context", fake_resolve)
    monkeypatch.setattr(
        UserRepository, "get_user_by_firebase_uid", AsyncMock(return_value=fake_user)
    )
    monkeypatch.setattr(
        UserRepository, "backfill_firebase_uid", AsyncMock(return_value=None)
    )
    from app.core.tenancy import campus_scope
    monkeypatch.setattr(
        campus_scope, "resolve_accessible_campuses", AsyncMock(return_value=frozenset())
    )

    harness = ApiHarness(
        factory=factory,
        state=state,
        ids=await _seed(factory),
    )
    harness.act_as(make_ctx())
    transport = httpx.ASGITransport(app=app_module.app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"Authorization": "Bearer test-token"},
    ) as client:
        harness.client = client
        yield harness

    clear_tenant_context()
    await engine.dispose()


# ── Authorization ──────────────────────────────────────────────────────────


async def test_group_routes_require_exam_paper_manage(api) -> None:
    api.act_as(make_ctx("u-fac-1", role="faculty", permissions=FACULTY_PERMS))
    response = await api.client.get("/api/v1/exam-papers/groups")
    assert response.status_code == 403
    assert response.json()["error_code"] == "INSUFFICIENT_PERMISSIONS"

    response = await api.client.get(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}/final-selection"
    )
    assert response.status_code == 403

    response = await api.client.post(
        "/api/v1/exam-papers/groups",
        json={"examination_id": api.ids["exam_id"], "subject_name": "JAVA"},
    )
    assert response.status_code == 403


# ── Group and candidate payloads ───────────────────────────────────────────


async def test_group_list_and_detail_expose_candidate_information(api) -> None:
    api.act_as(make_ctx())
    response = await api.client.get("/api/v1/exam-papers/groups")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    group = body["items"][0]
    assert group["subject_key"] == "r22a6678"
    assert group["candidate_count"] == 3
    assert group["has_final_selection"] is False

    response = await api.client.get(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}"
    )
    assert response.status_code == 200
    detail = response.json()
    candidates = {item["paper_id"]: item for item in detail["candidates"]}
    submitted = candidates[api.ids["paper_1"]]
    assert submitted["group_id"] == api.ids["group_id"]
    assert submitted["examination_id"] == api.ids["exam_id"]
    assert submitted["faculty_user_id"] == "u-fac-1"
    assert submitted["faculty_name"] == "Faculty One"
    assert submitted["faculty_email"] == "u-fac-1@example.com"
    assert submitted["assignment_id"] == api.ids["assignment_1"]
    assert submitted["assignment_status"] == "completed"
    assert submitted["deadline_at"] is not None
    assert submitted["token_expires_at"] is not None
    assert submitted["instructions"] == "Instructions 1"
    assert submitted["has_assignment_token"] is True
    assert submitted["submission_id"] == api.ids["submission_1"]
    assert submitted["submission_status"] == "locked"
    assert submitted["submission_content_hash"] == "a" * 64
    assert submitted["submitted_version_no"] == 1
    assert submitted["is_selected_final"] is False
    assert detail["final_selection"]["current"] is None


async def test_create_group_is_idempotent_over_http(api) -> None:
    api.act_as(make_ctx())
    payload = {
        "examination_id": api.ids["exam_id"],
        "subject_name": "Operating Systems",
        "subject_code": "CS301",
        "template_id": api.ids["template_id"],
    }
    first = await api.client.post("/api/v1/exam-papers/groups", json=payload)
    assert first.status_code == 201
    assert first.json()["created"] is True
    second = await api.client.post("/api/v1/exam-papers/groups", json=payload)
    assert second.status_code == 201
    assert second.json()["created"] is False
    assert second.json()["id"] == first.json()["id"]


async def test_candidate_creation_returns_assignment_token_and_empty_draft(api) -> None:
    api.act_as(make_ctx())
    # u-fac-3 does not exist yet; create the user directly through the API DB.
    async with api.factory() as session:
        session.add(
            User(
                id="u-fac-3",
                institution_id=TENANT,
                email="u-fac-3@example.com",
                role="faculty",
                name="Faculty Three",
                auth_status="active",
                is_active=True,
            )
        )
        await session.commit()

    response = await api.client.post(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}/candidates",
        json={
            "faculty_user_id": "u-fac-3",
            "instructions": "Prepare a new paper",
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["group_id"] == api.ids["group_id"]
    assert body["faculty_user_id"] == "u-fac-3"
    assert body["assignment_id"]
    assert body["version_id"]
    assert body["assignment_token"]
    assert body["paper_code"].startswith("EXM-")

    detail = await api.client.get(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}"
    )
    candidate = next(
        item for item in detail.json()["candidates"] if item["paper_id"] == body["id"]
    )
    assert candidate["assignment_status"] == "pending"
    assert candidate["submitted"] is False


async def test_duplicate_candidate_is_a_clear_conflict(api) -> None:
    api.act_as(make_ctx())
    response = await api.client.post(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}/candidates",
        json={"faculty_user_id": "u-fac-1"},
    )
    assert response.status_code == 409
    detail = response.json()
    assert detail["error_code"] == "CANDIDATE_EXISTS"
    assert "already has a candidate" in detail["message"]


async def test_attaching_a_shared_paper_is_rejected(api) -> None:
    api.act_as(make_ctx())
    async with api.factory() as session:
        paper = ExamPaper(
            institution_id=TENANT,
            examination_id=api.ids["exam_id"],
            template_id=api.ids["template_id"],
            paper_code="EXM-API-SHARED",
            title="JAVA",
            subject_name="JAVA",
            subject_code="R22A6678",
            status="assigned",
            created_by="u-admin",
        )
        session.add(paper)
        await session.flush()
        for faculty_id in ("u-fac-1", "u-fac-2"):
            session.add(
                ExamPaperAssignment(
                    institution_id=TENANT,
                    paper_id=paper.id,
                    faculty_user_id=faculty_id,
                    assigned_by="u-admin",
                    status="pending",
                    assignment_token_hash=hashlib.sha256(
                        f"shared-{faculty_id}".encode()
                    ).hexdigest(),
                )
            )
        await session.commit()
        shared_paper_id = paper.id

    response = await api.client.post(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}/papers",
        json={"paper_id": shared_paper_id},
    )
    assert response.status_code == 409
    assert response.json()["error_code"] == "PAPER_HAS_MULTIPLE_ASSIGNMENTS"


# ── Final selection ────────────────────────────────────────────────────────


async def test_draft_version_selection_is_a_clear_400(api) -> None:
    api.act_as(make_ctx())
    response = await api.client.post(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}/final-selection",
        json={
            "paper_id": api.ids["draft_paper_id"],
            "version_id": api.ids["draft_version_id"],
        },
    )
    assert response.status_code == 400
    detail = response.json()
    assert detail["error_code"] == "VERSION_NOT_SUBMITTED"
    assert "submitted" in detail["message"]


async def test_selection_exposes_exact_references_and_enriched_labels(api) -> None:
    api.act_as(make_ctx())
    response = await api.client.post(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}/final-selection",
        json={
            "paper_id": api.ids["paper_1"],
            "version_id": api.ids["version_1"],
            "note": "Chosen",
        },
    )
    assert response.status_code == 200
    body = response.json()
    current = body["current"]
    assert current["paper_id"] == api.ids["paper_1"]
    assert current["version_id"] == api.ids["version_1"]
    assert current["submission_id"] == api.ids["submission_1"]
    assert current["assignment_id"] == api.ids["assignment_1"]
    assert current["faculty_user_id"] == "u-fac-1"
    assert current["paper_code"] == "EXM-API0001"
    assert current["version_no"] == 1
    assert current["submission_status"] == "locked"
    assert current["submission_content_hash"] == "a" * 64
    assert current["assignment_status"] == "completed"
    assert current["content_hash"] == "a" * 64
    assert current["faculty_name"] == "Faculty One"
    assert current["selected_by_name"] == "Admin"
    assert current["is_active"] is True
    assert current["note"] == "Chosen"
    assert len(body["history"]) == 1


async def test_replacing_selection_keeps_history(api) -> None:
    api.act_as(make_ctx())
    first = await api.client.post(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}/final-selection",
        json={
            "paper_id": api.ids["paper_1"],
            "version_id": api.ids["version_1"],
        },
    )
    assert first.status_code == 200
    replaced_id = first.json()["current"]["id"]

    second = await api.client.post(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}/final-selection",
        json={
            "paper_id": api.ids["paper_2"],
            "version_id": api.ids["version_2"],
        },
    )
    assert second.status_code == 200
    body = second.json()
    assert body["replaced_selection_id"] == replaced_id
    assert body["current"]["paper_id"] == api.ids["paper_2"]
    assert len(body["history"]) == 2
    assert sum(1 for item in body["history"] if item["is_active"]) == 1

    read = await api.client.get(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}/final-selection"
    )
    assert read.status_code == 200
    assert read.json()["current"]["paper_id"] == api.ids["paper_2"]


async def test_selected_paper_cannot_be_archived_trashed_or_detached(api) -> None:
    api.act_as(make_ctx())
    selected = await api.client.post(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}/final-selection",
        json={
            "paper_id": api.ids["paper_1"],
            "version_id": api.ids["version_1"],
        },
    )
    assert selected.status_code == 200

    archived = await api.client.post(
        f"/api/v1/exam-papers/{api.ids['paper_1']}/archive"
    )
    assert archived.status_code == 409
    assert archived.json()["error_code"] == "PAPER_FINAL_SELECTED"

    trashed = await api.client.post(
        f"/api/v1/exam-papers/{api.ids['paper_1']}/trash",
        json={"force": True},
    )
    assert trashed.status_code == 409
    assert trashed.json()["error_code"] == "PAPER_FINAL_SELECTED"

    detached = await api.client.delete(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}/candidates/"
        f"{api.ids['paper_1']}"
    )
    assert detached.status_code == 409
    assert detached.json()["error_code"] == "PAPER_FINAL_SELECTED"


async def test_selection_can_be_cleared_without_losing_history(api) -> None:
    api.act_as(make_ctx())
    await api.client.post(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}/final-selection",
        json={
            "paper_id": api.ids["paper_1"],
            "version_id": api.ids["version_1"],
        },
    )
    cleared = await api.client.delete(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}/final-selection"
    )
    assert cleared.status_code == 200
    body = cleared.json()
    assert body["current"] is None
    assert len(body["history"]) == 1
    assert body["history"][0]["superseded_at"] is not None


# ── Tenant isolation and compatibility ─────────────────────────────────────


async def test_another_tenant_cannot_read_or_select_the_group(api) -> None:
    api.act_as(make_ctx("u-other", institution_id=OTHER_TENANT), tenant_id=OTHER_TENANT)
    read = await api.client.get(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}"
    )
    assert read.status_code == 404
    assert read.json()["error_code"] == "GROUP_NOT_FOUND"

    selection = await api.client.post(
        f"/api/v1/exam-papers/groups/{api.ids['group_id']}/final-selection",
        json={
            "paper_id": api.ids["paper_1"],
            "version_id": api.ids["version_1"],
        },
    )
    assert selection.status_code == 404

    listing = await api.client.get("/api/v1/exam-papers/groups")
    assert listing.status_code == 200
    assert listing.json()["items"] == []


async def test_existing_paper_and_review_endpoints_still_work(api) -> None:
    api.act_as(make_ctx())
    papers = await api.client.get("/api/v1/exam-papers")
    assert papers.status_code == 200
    assert papers.json()["total"] >= 2

    reviews = await api.client.get("/api/v1/exam-papers/review/workspace")
    assert reviews.status_code == 200
    assert "summary" in reviews.json()

    assignments = await api.client.get(
        f"/api/v1/exam-papers/{api.ids['paper_1']}/assignments"
    )
    assert assignments.status_code == 200
    assert len(assignments.json()["items"]) == 1


async def test_faculty_mine_endpoint_still_returns_their_papers(api) -> None:
    api.act_as(make_ctx("u-fac-1", role="faculty", permissions=FACULTY_PERMS))
    response = await api.client.get("/api/v1/exam-papers/mine")
    assert response.status_code == 200
    items = response.json()["items"]
    assert any(item["id"] == api.ids["paper_1"] for item in items)
    assert all(item["id"] != api.ids["paper_2"] for item in items)


async def test_blank_subject_is_a_clear_validation_error(api) -> None:
    api.act_as(make_ctx())
    response = await api.client.post(
        "/api/v1/exam-papers/groups",
        json={
            "examination_id": api.ids["exam_id"],
            "subject_name": "   ",
            "subject_code": None,
        },
    )
    assert response.status_code == 400
    assert response.json()["error_code"] == "SUBJECT_REQUIRED"
