"""Regression tests for P0-1: admission uploads must be tenant-bound.

The upload handlers previously interpolated the raw ``admission_id`` path
parameter into an R2 object key with no tenant/owner check. These tests use
dummy tenants, a stubbed R2 client and in-memory SQLite — no network, no real
Firebase, no real Postgres.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

TENANT_A = "tenant_a"
TENANT_B = "tenant_b"
OWNED_ADMISSION_ID = "adm-owned-by-a"

_PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


class FakeR2:
    def __init__(self):
        self.calls: list[dict] = []

    def put_object(self, **kwargs):
        self.calls.append(kwargs)


@pytest.fixture
async def engine():
    from app.models.base import Base

    eng = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    await eng.dispose()


@pytest.fixture
async def session(engine):
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

    set_tenant_context(TenantContext(tenant_id=TENANT_A, user_id="u-a", role="admin"))
    yield
    clear_tenant_context()


@pytest.fixture(autouse=True)
async def _seed(session):
    from app.models.admission import Admission
    from app.models.institution import Institution
    from app.models.institution_module import InstitutionModule
    from app.models.user import User

    for tenant, name, domain, slug in (
        (TENANT_A, "Tenant A", "a.edu", "tenant-a"),
        (TENANT_B, "Tenant B", "b.edu", "tenant-b"),
    ):
        if (
            await session.execute(select(Institution).where(Institution.id == tenant))
        ).scalar_one_or_none() is None:
            session.add(
                Institution(
                    id=tenant,
                    name=name,
                    code=slug,
                    slug=slug,
                    domain=domain,
                    timezone="Asia/Kolkata",
                    status="active",
                )
            )
        session.add(
            InstitutionModule(institution_id=tenant, module_code="admissions", enabled=True)
        )
        session.add(
            InstitutionModule(institution_id=tenant, module_code="attendance_core", enabled=True)
        )

    session.add(
        User(
            id="u-a",
            institution_id=TENANT_A,
            email="admin@a.edu",
            role="admin",
            name="Admin A",
            firebase_uid="fb-a",
            auth_status="active",
            is_active=True,
        )
    )
    session.add(
        User(
            id="u-b",
            institution_id=TENANT_B,
            email="admin@b.edu",
            role="admin",
            name="Admin B",
            firebase_uid="fb-b",
            auth_status="active",
            is_active=True,
        )
    )
    session.add(
        Admission(
            id=OWNED_ADMISSION_ID,
            institution_id=TENANT_A,
            application_no="APP-A",
            student_name="Student A",
            state="draft",
            workflow_code="admission.approval",
        )
    )
    await session.commit()


@pytest.fixture
def fake_r2(monkeypatch):
    client = FakeR2()
    monkeypatch.setattr(
        "app.services.storage.r2_client.get_r2_client", lambda: client
    )
    return client


@pytest.fixture
def client(engine, monkeypatch, fake_r2):
    import main as app_module
    from app.models.user import User

    class _SessionCtx:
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
            return _SessionCtx()

    factory = _Factory()
    monkeypatch.setattr("app.core.database.get_session_factory", lambda: factory)
    monkeypatch.setattr(
        "app.modules.admissions.router.get_session_factory", lambda: factory
    )

    async def fake_verify(token):
        users = {
            "token-a": ("fb-a", "admin@a.edu"),
            "token-b": ("fb-b", "admin@b.edu"),
        }
        uid, email = users[token]
        return {"uid": uid, "email": email}

    async def get_by_uid(_self, uid):
        async with AsyncSession(engine, expire_on_commit=False) as s:
            r = await s.execute(select(User).where(User.firebase_uid == uid))
            return r.scalar_one_or_none()

    async def get_by_email(_self, email):
        async with AsyncSession(engine, expire_on_commit=False) as s:
            r = await s.execute(select(User).where(User.email == email))
            return r.scalar_one_or_none()

    async def backfill(*args, **kwargs):
        return None

    monkeypatch.setattr("app.core.authorization._verify_firebase_token", fake_verify)
    monkeypatch.setattr(
        "app.repositories.user_repository.UserRepository.get_user_by_firebase_uid",
        get_by_uid,
    )
    monkeypatch.setattr(
        "app.repositories.user_repository.UserRepository.get_user_by_email",
        get_by_email,
    )
    monkeypatch.setattr(
        "app.repositories.user_repository.UserRepository.backfill_firebase_uid",
        backfill,
    )

    with TestClient(app_module.app) as c:
        yield c
    app_module.app.dependency_overrides.clear()


def test_own_tenant_upload_uses_tenanted_key(client, fake_r2):
    client.headers.update({"Authorization": "Bearer token-a"})
    resp = client.post(
        f"/api/v1/admissions/{OWNED_ADMISSION_ID}/documents/upload",
        files={"file": ("note.pdf", _PDF, "application/octet-stream")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    key = body["attachment_key"]
    assert key.startswith(f"admissions/{TENANT_A}/{OWNED_ADMISSION_ID}/documents/")
    assert key.endswith(".pdf")
    assert len(fake_r2.calls) == 1
    assert fake_r2.calls[0]["Key"] == key
    # Content type comes from the allowlist, not the client header.
    assert fake_r2.calls[0]["ContentType"] == "application/pdf"
    assert body["content_type"] == "application/pdf"


def test_cross_tenant_upload_is_refused_before_r2_write(client, fake_r2):
    client.headers.update({"Authorization": "Bearer token-b"})
    resp = client.post(
        f"/api/v1/admissions/{OWNED_ADMISSION_ID}/documents/upload",
        files={"file": ("note.pdf", _PDF, "application/pdf")},
    )
    assert resp.status_code == 404, resp.text
    assert fake_r2.calls == []


def test_family_photo_upload_uses_tenanted_key(client, fake_r2):
    png = b"\x89PNG\r\n\x1a\n"
    client.headers.update({"Authorization": "Bearer token-a"})
    resp = client.post(
        f"/api/v1/admissions/{OWNED_ADMISSION_ID}/family-photos/upload",
        files={"file": ("child.png", png, "text/plain")},
    )
    assert resp.status_code == 200, resp.text
    key = resp.json()["attachment_key"]
    assert key.startswith(f"admissions/{TENANT_A}/{OWNED_ADMISSION_ID}/family-photos/")
    assert fake_r2.calls[0]["ContentType"] == "image/png"


def test_unsupported_extension_is_refused_before_r2_write(client, fake_r2):
    client.headers.update({"Authorization": "Bearer token-a"})
    resp = client.post(
        f"/api/v1/admissions/{OWNED_ADMISSION_ID}/documents/upload",
        files={"file": ("shell.html", b"<script>", "text/html")},
    )
    assert resp.status_code == 400, resp.text
    assert fake_r2.calls == []

@pytest.mark.asyncio
async def test_canonical_attachment_key_is_presigned(session, monkeypatch):
    from app.services.admission_service import AdmissionService

    called: list[str] = []

    async def fake_presign(key, **kwargs):
        called.append(key)
        return f"https://signed/{key}"

    monkeypatch.setattr(
        "app.services.storage.r2_client.generate_presigned_url", fake_presign
    )
    key = f"admissions/{TENANT_A}/{OWNED_ADMISSION_ID}/documents/a.pdf"
    payload = [{"attachment_key": key, "document_title": "A", "received_on": None}]
    await AdmissionService._sync_documents(
        session, OWNED_ADMISSION_ID, payload, TENANT_A
    )

    out = await AdmissionService.get(session, OWNED_ADMISSION_ID)
    assert out["documents"][0]["attachment_url"] == f"https://signed/{key}"
    assert called == [key]


@pytest.mark.asyncio
async def test_foreign_attachment_key_is_rejected_on_write(session):
    from app.models.document import StudentDocument
    from app.services.admission_service import AdmissionError, AdmissionService

    foreign = f"admissions/{TENANT_B}/other-admission/documents/a.pdf"
    with pytest.raises(AdmissionError):
        await AdmissionService._sync_documents(
            session,
            OWNED_ADMISSION_ID,
            [{"attachment_key": foreign, "document_title": "A"}],
            TENANT_A,
        )
    await session.rollback()
    rows = (
        await session.execute(
            select(StudentDocument).where(
                StudentDocument.admission_id == OWNED_ADMISSION_ID
            )
        )
    ).scalars().all()
    assert rows == []


@pytest.mark.asyncio
async def test_foreign_attachment_key_is_not_presigned_on_read(session, monkeypatch):
    from app.models.document import StudentDocument
    from app.services.admission_service import AdmissionService

    called: list[str] = []

    async def fake_presign(key, **kwargs):
        called.append(key)
        return f"https://signed/{key}"

    monkeypatch.setattr(
        "app.services.storage.r2_client.generate_presigned_url", fake_presign
    )
    session.add(
        StudentDocument(
            admission_id=OWNED_ADMISSION_ID,
            institution_id=TENANT_A,
            attachment_key=f"admissions/{TENANT_B}/other-admission/documents/a.pdf",
            document_title="Injected",
        )
    )
    await session.commit()

    out = await AdmissionService.get(session, OWNED_ADMISSION_ID)
    assert out["documents"][0]["attachment_url"] is None
    assert called == []


def test_schema_rejects_arbitrary_attachment_key():
    from pydantic import ValidationError

    from app.modules.admissions.schemas import StudentDocumentCreate

    with pytest.raises(ValidationError):
        StudentDocumentCreate(attachment_key="https://example.com/secret")
