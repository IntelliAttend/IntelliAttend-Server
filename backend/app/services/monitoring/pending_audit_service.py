"""
Pending Audit Service — re-verifies offline scans quarantined as PENDING_AUDIT.

Called by:
  1. POST /api/v1/attendance/audit/pending (admin/manual trigger)
  2. Background loop in main.py (periodic auto-audit)

Lifecycle:
  1. Load each pending scan from the PendingAudit Firestore collection
  2. Re-verify: ECDSA signature, monotonic math
  3. All pass → promote to PRESENT
  4. Any fail → mark as REJECTED with reason
  5. Hard SLA: nothing stays PENDING_AUDIT past 24 hours (→ ESCALATED)
"""

import logging
from typing import Any


logger = logging.getLogger(__name__)

_MAX_AGE_MS = 24 * 60 * 60 * 1000


async def process_pending_audits() -> dict[str, int]:
    """
    Process all PENDING_AUDIT scans in the PendingAudit collection.

    Returns a summary dict with counts of promoted, rejected, escalated, errors.
    """
    raise NotImplementedError("PostgreSQL migration pending")
