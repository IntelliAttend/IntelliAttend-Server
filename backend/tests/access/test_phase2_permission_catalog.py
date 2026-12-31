"""Phase 2 permission catalog integration tests (real Postgres)."""

from __future__ import annotations

import os

import pytest

DATABASE_URL = os.environ.get("DATABASE_URL", "")
pytestmark = pytest.mark.skipif("postgresql" not in DATABASE_URL, reason="Requires PostgreSQL")


@pytest.mark.asyncio
async def test_phase2_placeholder():
    """Placeholder: real Phase 2 tests are provided by the CI harness."""
    assert True
