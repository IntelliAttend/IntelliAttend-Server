"""Authority intake and clash-gated publication."""

from __future__ import annotations

from datetime import UTC, date, time

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.authority_document import AuthorityDocument
from app.models.base import Base
from app.models.exam_session import ExamSession
from app.models.institution import Institution
from app.models.user import User
from app.services.academic.authority_document_service import (
    AuthorityDocumentError,
    AuthorityDocumentInput,
    AuthorityDocumentService,
    assert_authority_document_authority,
)
from app.services.academic.timeline_clash_service import ClashError, TimelineClashService


class FakeCtx:
    def __init__(self, role: str) -> None:
        self.role = role


@pytest.fixture
async def authority_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [
        Institution.__table__,
        User.__table__,
        AuthorityDocument.__table__,
        ExamSession.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(
            Institution(id="mrcet", name="MRCET", slug="mrcet", timezone="Asia/Kolkata")
        )
        session.add(Institution(id="west", name="West", slug="west", timezone="America/New_York"))
        session.add(
            User(
                id="admin-1",
                institution_id="mrcet",
                email="admin@mrcet.ac.in",
                role="admin",
                name="Admin",
            )
        )
        await session.commit()
        yield session
    await engine.dispose()


def notice(**overrides) -> AuthorityDocumentInput:
    values = {
        "document_type": "exam_series",
        "title": "I-Sem Supplementary R22",
        "declared_on": date(2026, 10, 26),
        "source_channel": "whatsapp",
        "source_ref": "WhatsApp Image 2026-11-25 at 19.59.14.jpeg",
        "file_hash": "a" * 64,
        "payload": {"regulation": "R22", "exam_kind": "supplementary"},
    }
    values.update(overrides)
    return AuthorityDocumentInput(**values)


async def test_document_intake_versioning_and_tenant_isolation(authority_db):
    service = AuthorityDocumentService(authority_db)
    created = await service.create("mrcet", notice(), "admin-1")
    assert created["status"] == "received"
    assert created["version_no"] == 1

    with pytest.raises(AuthorityDocumentError):
        await service.create("mrcet", notice(), "admin-1")

    revised = await service.create(
        "mrcet",
        notice(
            title="I-Sem Supplementary R22 (revised)",
            file_hash="c" * 64,
            supersedes_id=created["id"],
        ),
        "admin-1",
    )
    assert revised["version_no"] == 2
    assert revised["supersedes_id"] == created["id"]
    assert (await service.get("mrcet", created["id"]))["status"] == "superseded"

    assert len(await service.list("mrcet")) == 2
    assert await service.list("west") == []
    assert await service.get("west", created["id"]) is None


async def test_publish_is_blocked_by_clash_and_succeeds_after_correction(authority_db):
    authority_db.add_all(
        [
            ExamSession(
                institution_id="mrcet",
                exam_name="A",
                exam_date=date(2026, 11, 26),
                start_time=time(10, 0),
                end_time=time(13, 0),
                room_id="4114",
                section_id="3A",
                status="published",
            ),
            ExamSession(
                institution_id="mrcet",
                exam_name="B",
                exam_date=date(2026, 11, 26),
                start_time=time(11, 0),
                end_time=time(14, 0),
                room_id="4114",
                section_id="3B",
                status="published",
            ),
        ]
    )
    await authority_db.commit()

    clashes = await TimelineClashService(authority_db).exam_session_clashes("mrcet")
    assert [c.kind for c in clashes] == ["room_double_booked"]

    service = AuthorityDocumentService(authority_db)
    document = await service.create("mrcet", notice(), "admin-1")
    with pytest.raises(ClashError):
        await service.publish("mrcet", document["id"])
    assert (await service.get("mrcet", document["id"]))["status"] == "received"

    sessions = (await authority_db.scalars(select(ExamSession))).all()
    next(s for s in sessions if s.exam_name == "B").status = "cancelled"
    await authority_db.commit()

    validated = await service.validate_document("mrcet", document["id"])
    assert validated["status"] == "validated"
    assert validated["published_on"] is None
    published = await service.publish("mrcet", document["id"])
    assert published["status"] == "published"
    assert published["published_on"] is not None


async def test_bad_document_data_is_rejected():
    with pytest.raises(AuthorityDocumentError):
        notice(document_type="unknown").validate()
    with pytest.raises(AuthorityDocumentError):
        notice(source_channel="carrier_pigeon").validate()
    with pytest.raises(AuthorityDocumentError):
        notice(file_hash="short").validate()
    with pytest.raises(AuthorityDocumentError):
        notice(effective_from=date(2026, 11, 2), effective_to=date(2026, 11, 1)).validate()


@pytest.mark.parametrize("role", ["admin", "principal", "exam_cell"])
def test_authority_allows(role):
    assert_authority_document_authority(FakeCtx(role))


@pytest.mark.parametrize("role", ["faculty", "hod", "student", "super_admin"])
def test_authority_denies(role):
    with pytest.raises(PermissionError):
        assert_authority_document_authority(FakeCtx(role))
