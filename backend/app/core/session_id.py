"""
Deterministic Session ID Key Derivation Function (KDF).

Unifies session_id generation so that SmartBoard preflight and
faculty ignition produce the same ID for the same scheduled class.

Formulas:
  - Scheduled (slot_id known): SHA256(slot_id + date)[:20]
  - Adhoc (no slot_id):        SHA256(section_id + smartboard_id + date)[:20]

Both are deterministic for a given (slot_id, date) or (section_id, board_id, date)
pair respectively.  The 20-hex-char output is compact enough for URLs and
Firestore document IDs while providing 80 bits of collision resistance.
"""

import hashlib
from datetime import UTC, datetime
from typing import Optional


def generate_deterministic_session_id(
    slot_id: Optional[str] = None,
    section_id: Optional[str] = None,
    smartboard_id: Optional[str] = None,
    date: Optional[str] = None,
) -> str:
    if date is None:
        date = datetime.now(UTC).date().isoformat()

    if slot_id:
        raw = f"{slot_id}_{date}"
    elif section_id and smartboard_id:
        raw = f"{section_id}_{smartboard_id}_{date}"
    else:
        raw = f"{date}"

    return hashlib.sha256(raw.encode()).hexdigest()[:20]
