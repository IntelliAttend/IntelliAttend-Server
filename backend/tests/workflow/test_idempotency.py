"""Edge case #1: idempotency keys with payload hashing and tenant isolation."""

from pathlib import Path

import pytest
from pydantic import BaseModel

from app.core.idempotency import (
    IdempotencyConflictError,
    begin_idempotency,
    complete_idempotency,
    request_hash,
)
from app.models.idempotency import IdempotencyKey
from app.models.institution import Institution

BACKEND = Path(__file__).resolve().parents[2]


class Body(BaseModel):
    student_id: str
    amount: float


@pytest.mark.asyncio
async def test_replay_returns_original_response(session):
    body = Body(student_id="s1", amount=100)
    row, replay = await begin_idempotency(
        session, institution_id="tenant_a", key="k1", endpoint="POST /fees/receipts", body=body
    )
    assert replay is None

    await complete_idempotency(session, row, status_code=200, response_body={"id": "r1"})
    row2, replay2 = await begin_idempotency(
        session, institution_id="tenant_a", key="k1", endpoint="POST /fees/receipts", body=body
    )
    assert replay2 == {"status_code": 200, "body": {"id": "r1"}}
    assert row2.key == row.key


@pytest.mark.asyncio
async def test_same_key_different_payload_conflicts(session):
    await begin_idempotency(
        session, institution_id="tenant_a", key="k2", endpoint="POST /fees/refunds",
        body=Body(student_id="s1", amount=100),
    )
    with pytest.raises(IdempotencyConflictError) as exc:
        await begin_idempotency(
            session, institution_id="tenant_a", key="k2", endpoint="POST /fees/refunds",
            body=Body(student_id="s1", amount=200),
        )
    assert exc.value.code == "IDEMPOTENCY_CONFLICT"


@pytest.mark.asyncio
async def test_cross_tenant_same_key_is_independent(session):
    session.add(
        Institution(
            id="tenant_b", name="B", code="B", slug="tenant-b", domain="b.edu",
            timezone="Asia/Kolkata", status="active",
        )
    )
    await session.commit()
    await begin_idempotency(
        session, institution_id="tenant_a", key="k3", endpoint="POST /fees/receipts",
        body=Body(student_id="s1", amount=100),
    )
    row_b, replay_b = await begin_idempotency(
        session, institution_id="tenant_b", key="k3", endpoint="POST /fees/receipts",
        body=Body(student_id="s2", amount=900),
    )
    assert row_b.institution_id == "tenant_b"
    assert replay_b is None
    assert (
        await session.get(IdempotencyKey, ("tenant_a", "k3", "POST /fees/receipts"))
    ).institution_id == "tenant_a"


def test_request_hash_is_canonical():
    assert request_hash(Body(student_id="s1", amount=100)) == request_hash(
        {"student_id": "s1", "amount": 100.0}
    )


def test_mutating_routes_require_idempotency_header():
    fees = (BACKEND / "app" / "modules" / "fees" / "router.py").read_text(encoding="utf-8")
    admissions = (BACKEND / "app" / "modules" / "admissions" / "router.py").read_text(encoding="utf-8")
    assert 'alias="Idempotency-Key"' in fees
    assert 'alias="Idempotency-Key"' in admissions
    assert "begin_idempotency(" in fees and "complete_idempotency(" in fees
    assert "begin_idempotency(" in admissions and "complete_idempotency(" in admissions
    migration = (BACKEND / "alembic" / "versions" / "0116_idempotency_keys.py").read_text(encoding="utf-8")
    assert "FORCE ROW LEVEL SECURITY" in migration

