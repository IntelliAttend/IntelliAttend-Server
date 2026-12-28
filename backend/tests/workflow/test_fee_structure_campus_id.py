"""Fee structure schema accepts tenant-scoped campus ids up to varchar(50)."""

import pytest
from pydantic import ValidationError

from app.modules.fees.schemas import FeeStructureCreate


def test_fee_structure_accepts_tenant_scoped_campus_id():
    payload = FeeStructureCreate(
        code="NURSERY-2728-S1",
        name="Nursery 2027-28 SANKALP 1",
        academic_year="2027-28",
        programme_id="NURSERY",
        campus_id="shantiniketan:SANKALP-1",
        lines=[
            {"head_code": "term1", "amount": 10000},
            {"head_code": "term2", "amount": 10000},
            {"head_code": "term3", "amount": 5000},
            {"head_code": "adm", "amount": 3000},
            {"head_code": "sp", "amount": 1500},
            {"head_code": "activity", "amount": 1000},
        ],
    )
    assert payload.campus_id == "shantiniketan:SANKALP-1"
    assert sum(line.amount for line in payload.lines) == 30500


def test_fee_structure_rejects_campus_id_beyond_db_column_length():
    with pytest.raises(ValidationError):
        FeeStructureCreate(
            code="X", name="X", campus_id="a" * 51,
            lines=[{"head_code": "term1", "amount": 100}],
        )
