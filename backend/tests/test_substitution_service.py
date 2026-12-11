"""Substitution helpers: date bounds and department scoping."""

from datetime import date
from types import SimpleNamespace

import pytest

from app.modules.timetable.substitution_service import (
    SubstitutionError,
    _allowed_section_ids,
    _dates,
)


def test_dates_covers_inclusive_range():
    assert _dates(date(2026, 12, 8), date(2026, 12, 10)) == [
        date(2026, 12, 8),
        date(2026, 12, 9),
        date(2026, 12, 10),
    ]


def test_dates_rejects_ranges_over_the_cap():
    with pytest.raises(SubstitutionError) as exc:
        _dates(date(2026, 1, 1), date(2026, 12, 31))
    assert exc.value.code == "RANGE_TOO_LARGE"


@pytest.mark.asyncio
async def test_institution_scope_is_not_restricted():
    ctx = SimpleNamespace(scope_class="institution", department_id=None)
    assert await _allowed_section_ids(None, ctx) is None


@pytest.mark.asyncio
async def test_department_scope_without_department_denies_everything():
    ctx = SimpleNamespace(scope_class="department", department_id=None)
    assert await _allowed_section_ids(None, ctx) == set()
