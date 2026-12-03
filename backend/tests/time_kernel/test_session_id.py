"""Deterministic session IDs must use the tenant-local date."""

from datetime import datetime

from app.core.session_id import generate_deterministic_session_id
from app.core.timekernel import Clock


def test_session_id_uses_local_date_across_ist_midnight():
    # 18:43 UTC is 00:13 the next day in India.
    clock = Clock(
        "Asia/Kolkata", _utc_now=lambda: datetime.fromisoformat("2026-11-24T18:43:00+00:00")
    )
    local_id = generate_deterministic_session_id(slot_id=101, clock=clock)
    explicit_id = generate_deterministic_session_id(slot_id=101, date="2026-11-25")
    assert local_id == explicit_id
    assert local_id != generate_deterministic_session_id(slot_id=101, date="2026-11-24")


def test_explicit_date_is_never_overridden():
    clock = Clock("America/New_York")
    assert generate_deterministic_session_id(
        section_id="4A", smartboard_id="IASB-1", date="2026-01-01", clock=clock
    ) == generate_deterministic_session_id(
        section_id="4A", smartboard_id="IASB-1", date="2026-01-01"
    )
