"""HTTP integration: AdminPanel-shaped requests -> FastAPI router -> DB -> response.

CI-runnable: no real Firebase, no real Postgres. Patches auth + session factory.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

TENANT_ID = "tenant_a"


@pytest.fixture(autouse=True)
async def _fresh_global_engine():
    """Let the real app lifespan build a process engine for its own loop.

    The module-level engine is normally reused, but pytest-asyncio gives each
    test a fresh event loop. A pooled connection created in an earlier test
    is bound to that closed loop, so disposing the pool here makes startup
    open new connections in the TestClient's loop. No startup step is faked.
    """
    import app.core.database as db

    if db._engine is not None:
        db._engine.sync_engine.dispose()
        db._engine = None
    db._async_session_factory = None
    yield


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context
    set_tenant_context(TenantContext(tenant_id=TENANT_ID, user_id="u-1", role="admin"))
    yield
    clear_tenant_context()


@pytest.fixture
async def engine():
    from app.models.base import Base
    eng = create_async_engine("sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    await eng.dispose()


@pytest.fixture
async def session(engine):
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s


@pytest.fixture(autouse=True)
async def _seed(session):
    from app.models.institution_module import InstitutionModule
    from app.models.user import User
    from app.models.workflow import WorkflowDefinition, WorkflowTransition
    session.add(User(id="u-1", institution_id=TENANT_ID, email="admin@test.edu", role="admin", name="Admin", firebase_uid="fb-u1", auth_status="active", is_active=True))
    session.add(InstitutionModule(institution_id=TENANT_ID, module_code="attendance_core", enabled=True))
    session.add(InstitutionModule(institution_id=TENANT_ID, module_code="admissions", enabled=True))
    session.add(WorkflowDefinition(id="admission.approval", module_code="attendance_core", entity="admission", name="Admission approval", initial_state="draft", version=1, is_active=True))
    session.add_all([
        WorkflowTransition(workflow_code="admission.approval", from_state="draft", action="submit", to_state="registered", required_capability="admission:submit", order=0),
        WorkflowTransition(workflow_code="admission.approval", from_state="registered", action="agree_fee", to_state="fee_agreed", required_capability="admission:fee", order=1),
        WorkflowTransition(workflow_code="admission.approval", from_state="fee_agreed", action="approve", to_state="approved", required_capability="admission:approve", order=2),
    ])
    await session.commit()


@pytest.fixture
def client(engine, session, monkeypatch):
    import main as app_module
    from app.models.user import User

    class _SessionScope:
        """One independent session scope per `factory()` call.

        The old factory returned `self`, so a nested `async with factory()`
        (authorization resolving a tenant while a route owns a session)
        overwrote `self._s`; the outer exit then committed/closed the inner
        session and detached every ORM object loaded there. That produced the
        intermittent `identity map is no longer valid` 500 on repeat requests.
        """

        async def __aenter__(self):
            self._s = AsyncSession(engine, expire_on_commit=False)
            return self._s

        async def __aexit__(self, exc_type, *args):
            if exc_type:
                await self._s.rollback()
            else:
                await self._s.commit()
            await self._s.close()

    class _Factory:
        def __call__(self):
            return _SessionScope()

    factory = _Factory()
    monkeypatch.setattr("app.core.database.get_session_factory", lambda: factory)
    monkeypatch.setattr("app.modules.admissions.router.get_session_factory", lambda: factory)
    monkeypatch.setattr("app.services.admission_service.get_session_factory", lambda: factory)

    async def fake_verify(_token):
        return {"uid": "fb-u1", "email": "admin@test.edu"}

    async def fake_get_user_by_firebase_uid(_self, uid):
        async with AsyncSession(engine, expire_on_commit=False) as s:
            r = await s.execute(select(User).where(User.firebase_uid == uid))
            return r.scalar_one_or_none()

    async def fake_get_user_by_email(_self, email):
        async with AsyncSession(engine, expire_on_commit=False) as s:
            r = await s.execute(select(User).where(User.email == email))
            return r.scalar_one_or_none()

    async def fake_backfill(*args, **kwargs):
        return None

    monkeypatch.setattr("app.core.authorization._verify_firebase_token", fake_verify)
    monkeypatch.setattr("app.repositories.user_repository.UserRepository.get_user_by_firebase_uid", fake_get_user_by_firebase_uid)
    monkeypatch.setattr("app.repositories.user_repository.UserRepository.get_user_by_email", fake_get_user_by_email)
    monkeypatch.setattr("app.repositories.user_repository.UserRepository.backfill_firebase_uid", fake_backfill)

    with TestClient(app_module.app) as c:
        c.headers.update({"Authorization": "Bearer test-token"})
        yield c
    app_module.app.dependency_overrides.clear()


def _payload():
    return {
        "student_name": "HTTP E2E", "first_name": "HTTP", "last_name": "E2E",
        "medical_note": {"notes": "ok"},
        "medical_observations": [{"observed_on": "2026-06-01", "obs_type": "BMI", "result": "20"}],
        "illness_records": [{"recorded_on": "2026-06-02", "recorded_at": "09:00", "reported_by": "N", "illness_details": "F", "treatment_details": "R", "further_details": "", "attachments": []}],
        "office_use": {"admission_status": "Admitted", "hostel_allotted": False, "transport_allotted": False, "bus_route": "B1", "stage": "S1", "special_care": "", "declaration": "", "special_observations": "", "special_instructions": "", "fee_adjustments": "", "remarks": ["a","b","","",""], "flags": [{"particular": "ID", "kind": "approval", "approved": True, "approval_date": "2026-06-01", "issued_date": None, "collected": False, "collected_date": None, "remarks": ""}]},
        "documents": [{"received_on": "2026-06-01", "document_title": "Student Aadhaar", "doc_type": "Student Aadhaar", "received_by": "Admin", "doc_location": "BIN", "collected_by": "", "remarks": "", "attachment_key": None, "attachment_name": None, "size_bytes": None, "returned_on": None, "returned_by": "", "signature_thumb_taken": False}],
        "family_photos": [],
        "siblings": [{"name": "Bro", "relation": "Brother", "course_studying": "BSc", "institution": "X"}],
        "notes": [{"note_text": "n1"}],
    }


def test_admission_http_nested_round_trip(client):
    r = client.post("/api/v1/admissions", json=_payload())
    assert r.status_code == 200, r.text
    created = r.json()
    aid = created["id"]
    assert created["student_name"] == "HTTP E2E"

    r = client.get(f"/api/v1/admissions/{aid}")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["medical_note"]["notes"] == "ok"
    assert len(d["medical_observations"]) == 1
    assert len(d["illness_records"]) == 1
    assert d["office_use"]["bus_route"] == "B1"
    assert len(d["office_use"]["flags"]) == 1
    assert len(d["documents"]) == 1
    assert len(d["siblings"]) == 1
    assert len(d["notes"]) == 1

    # update
    p2 = _payload()
    p2["student_name"] = "HTTP E2E 2"
    p2["siblings"] = [{"name": "Sis", "relation": "Sister", "course_studying": "", "institution": ""}]
    p2["notes"] = [{"note_text": "n2"}]
    r = client.put(f"/api/v1/admissions/{aid}", json=p2)
    assert r.status_code == 200, r.text

    r = client.get(f"/api/v1/admissions/{aid}")
    d2 = r.json()
    assert d2["student_name"] == "HTTP E2E 2"
    assert [s["name"] for s in d2["siblings"]] == ["Sis"]
    assert len(d2["notes"]) == 2



def test_admission_bound_guardian_otp_http_flow(client, monkeypatch):
    """Approval-dialog OTP endpoints: send binds to the stored phone,
    wrong code is a 400, correct code stamps the admission server-side."""
    import re

    import app.services.guardian_otp as otp_module

    sent: list[tuple[str, str]] = []

    async def _fake_send(jid: str, text: str, **kwargs):
        sent.append((jid, text))
        return {"messageId": "true_919000000099@c.us_HTTP"}

    monkeypatch.setattr(otp_module, "send_text", _fake_send)
    monkeypatch.setattr(otp_module.settings, "OPENWA_ENABLED", True)
    monkeypatch.setattr(otp_module.settings, "GUARDIAN_OTP_WHATSAPP_ENABLED", True)
    monkeypatch.setattr(otp_module.settings, "OTP_DEV_ECHO", False)

    created = client.post(
        "/api/v1/admissions",
        json={
            "student_name": "Http Otp Student",
            "guardian_name": "Http Parent",
            "guardian_phone": "9000000099",
        },
    )
    assert created.status_code == 200, created.text
    admission_id = created.json()["id"]

    sent_resp = client.post(f"/api/v1/admissions/{admission_id}/guardian-otp/send", json={})
    assert sent_resp.status_code == 200, sent_resp.text
    body = sent_resp.json()
    assert body["delivery_status"] == "accepted"
    assert "dev_code" not in body
    assert "\n" not in body["masked_phone"] and body["masked_phone"].endswith("099")
    assert sent[0][0] == "919000000099@c.us"
    code = re.search(r"\b(\d{6})\b", sent[0][1]).group(1)

    wrong = "000000" if code != "000000" else "111111"
    bad = client.post(
        f"/api/v1/admissions/{admission_id}/guardian-otp/verify", json={"code": wrong}
    )
    assert bad.status_code == 400, bad.text

    ok = client.post(
        f"/api/v1/admissions/{admission_id}/guardian-otp/verify", json={"code": code}
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["verified"] is True

    detail = client.get(f"/api/v1/admissions/{admission_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["guardian_phone_verified_at"] is not None
    assert detail.json()["guardian_phone_verified_by"] == "u-1"

    # Unknown admission is a 404, not a 400/500.
    missing = client.post("/api/v1/admissions/nope/guardian-otp/send", json={})
    assert missing.status_code == 404, missing.text


def test_repeat_submit_returns_409_not_500(client):
    """B12: an illegal workflow move over HTTP must surface as 409."""
    created = client.post("/api/v1/admissions", json=_payload())
    assert created.status_code == 200, created.text
    admission_id = created.json()["id"]

    first = client.post(f"/api/v1/admissions/{admission_id}/act", json={"action": "submit"})
    assert first.status_code == 200, first.text

    repeat = client.post(f"/api/v1/admissions/{admission_id}/act", json={"action": "submit"})
    assert repeat.status_code == 409, repeat.text
