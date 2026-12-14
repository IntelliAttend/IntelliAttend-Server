"""Leave applications bind and expose artifact attachments."""

from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context
from app.models.artifact import Artifact  # noqa: F401
from app.models.institution import Institution
from app.models.leave_request import LeaveRequest
from app.models.user import User
from app.modules.leaves.schemas import LeaveApplyRequest
from app.modules.leaves.service import LeaveService


@pytest.fixture
async def seeded(db_session):
    db_session.add(Institution(id="t1", slug="test-one", name="One", timezone="UTC"))
    db_session.add(
        User(id="u1", institution_id="t1", email="u1@test.test", role="faculty", name="U")
    )
    await db_session.flush()
    set_tenant_context(TenantContext(tenant_id="t1", user_id="u1", role="faculty"))
    yield db_session
    clear_tenant_context()


def test_apply_request_accepts_attachment_ids():
    body = LeaveApplyRequest(
        leave_type="cl", from_date=date(2026, 1, 1), to_date=date(2026, 1, 2), reason="sick"
    )
    assert body.attachment_ids == []


@pytest.mark.asyncio
async def test_faculty_apply_binds_attachments_to_new_leave(seeded):
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=seeded)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    with (
        patch("app.modules.leaves.service.get_session_factory", return_value=factory),
        patch(
            "app.services.storage.artifact_service.ArtifactService.bind",
            new=AsyncMock(),
        ) as bind,
    ):
        result = await LeaveService.apply(
            faculty_id="u1",
            institution_id="t1",
            leave_type="CL",
            from_date=date(2026, 1, 1),
            to_date=date(2026, 1, 2),
            reason="sick",
            attachment_ids=["art_1"],
        )

    bind.assert_awaited_once()
    assert bind.await_args.kwargs["entity_id"] == result["id"]
    assert bind.await_args.kwargs["entity_type"] == "leave_request"
    assert bind.await_args.kwargs["artifact_ids"] == ["art_1"]


@pytest.mark.asyncio
async def test_overlapping_leave_application_is_refused(seeded):
    """API-019: a second active leave with intersecting dates is rejected."""
    seeded.add(
        LeaveRequest(
            id="lr_existing",
            institution_id="t1",
            faculty_id="u1",
            applicant_type="faculty",
            leave_type="CL",
            from_date=date(2026, 1, 1),
            to_date=date(2026, 1, 5),
            days=5,
            reason="existing",
            status="approved",
        )
    )
    await seeded.flush()

    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=seeded)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    with patch("app.modules.leaves.service.get_session_factory", return_value=factory):
        with pytest.raises(ValueError, match="overlaps"):
            await LeaveService.apply(
                faculty_id="u1",
                institution_id="t1",
                leave_type="CL",
                from_date=date(2026, 1, 4),
                to_date=date(2026, 1, 6),
                reason="sick",
            )


@pytest.mark.asyncio
async def test_serialized_leave_carries_attachment_descriptors(seeded):
    leave = LeaveRequest(
        id="lr_1", institution_id="t1", faculty_id="u1", leave_type="CL",
        from_date=date(2026, 1, 1), to_date=date(2026, 1, 2), days=2,
        reason="sick", status="pending",
    )
    artifact = Artifact(
        id="art_1", institution_id="t1", owner_id="u1",
        entity_type="leave_request", entity_id="lr_1", kind="leave_request",
        storage_path="t1/artifacts/leave_request/lr_1/art_1.pdf",
        sha256="abc", mime="application/pdf", size_bytes=10, security_status="CLEAN",
    )
    seeded.add_all([leave, artifact])
    await seeded.flush()

    rows = await LeaveService._serialize_many(seeded, [leave])

    assert rows[0]["attachments"] == [
        {
            "artifact_id": "art_1",
            "file_name": "art_1.pdf",
            "mime": "application/pdf",
            "size_bytes": 10,
            "security_status": "CLEAN",
        }
    ]
