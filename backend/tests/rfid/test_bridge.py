"""Reader bridge: a scan is handed to the assignment station."""

import pytest

from app.modules.rfid.bridge import latest_scan, publish_scan
from app.modules.rfid.registry import normalize_uid

TENANT = "mrcet"


async def test_latest_scan_roundtrip():
    uid = normalize_uid("aa:bb:cc:dd")
    published = await publish_scan(TENANT, "desk-reader", uid)
    latest = await latest_scan(TENANT, "desk-reader")
    assert latest is not None
    assert latest["uid"] == "AABBCCDD"
    assert latest["device_uid"] == "desk-reader"
    assert latest["scanned_at"] == published["scanned_at"]


async def test_unknown_reader_has_no_scan():
    assert await latest_scan(TENANT, "reader-that-never-scanned") is None
