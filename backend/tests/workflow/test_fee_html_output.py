"""P0-3 regression tests: fee HTML responses must encode stored values.

These call the route handlers directly with stubbed service reads. No network,
no real Firebase/Postgres/R2, no browser.
"""

import pytest
from pydantic import ValidationError

from app.modules.fees import router as fee_router
from app.modules.fees.schemas import FeeCollectRequest


class FakeSession:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, *args):
        return None


def _patch_session(monkeypatch):
    # Routes call get_session_factory() to obtain a factory, then call it.
    monkeypatch.setattr(fee_router, "get_session_factory", lambda: FakeSession)


@pytest.mark.asyncio
async def test_print_receipt_escapes_reference_and_remarks(monkeypatch):
    receipt = {
        "id": "r1",
        "number": "R<1>",
        "student_id": "s<script>",
        "amount": 100.0,
        "mode": "cash",
        "received_at": None,
        "reference": "<b>ref</b>",
        "remarks": '<img src=x onerror="alert(1)">',
        "cancelled_at": None,
    }

    async def fake_get_receipt(session, receipt_id):
        return receipt

    monkeypatch.setattr(fee_router.FeeService, "get_receipt", fake_get_receipt)
    _patch_session(monkeypatch)

    response = await fee_router.print_receipt("r1", ctx=None)
    body = response.body.decode()

    assert "&lt;b&gt;ref&lt;/b&gt;" in body
    assert "&lt;img" in body
    assert "<img" not in body
    assert "&lt;script&gt;" in body


@pytest.mark.asyncio
async def test_intimation_and_tax_certificate_escape_path_values(monkeypatch):
    async def fake_ledger(session, student_id, *, academic_year=None):
        return {"totals": {"agreed": 10, "paid": 5, "due": 5}}

    monkeypatch.setattr(fee_router.FeeService, "ledger", fake_ledger)
    _patch_session(monkeypatch)

    intimation = await fee_router.fee_intimation("<script>x</script>", ctx=None)
    body = intimation.body.decode()
    assert "&lt;script&gt;" in body
    assert "<script>" not in body

    cert = await fee_router.tax_certificate(
        "<script>x</script>", academic_year="<year>", ctx=None
    )
    body = cert.body.decode()
    assert "&lt;script&gt;" in body
    assert "&lt;year&gt;" in body


@pytest.mark.asyncio
async def test_bulk_print_escapes_receipt_fields(monkeypatch):
    receipt = {
        "id": "r1",
        "number": "<b>R1</b>",
        "student_id": "<i>s</i>",
        "amount": 10.0,
        "mode": "cash",
        "received_at": None,
        "cancelled_at": None,
    }

    async def fake_get_receipt(session, receipt_id):
        return receipt

    monkeypatch.setattr(fee_router.FeeService, "get_receipt", fake_get_receipt)
    _patch_session(monkeypatch)

    response = await fee_router.bulk_print_receipts(
        fee_router.BulkPrintRequest(receipt_ids=["r1"]), ctx=None
    )
    body = response.body.decode()
    assert "&lt;b&gt;R1&lt;/b&gt;" in body
    assert "&lt;i&gt;s&lt;/i&gt;" in body
    assert "<b>R1</b>" not in body


def test_collect_remarks_is_length_bounded():
    with pytest.raises(ValidationError):
        FeeCollectRequest(
            student_id="s1",
            amount=10,
            remarks="x" * 1001,
        )
