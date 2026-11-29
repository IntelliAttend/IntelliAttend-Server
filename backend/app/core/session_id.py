"""
Deterministic Session ID Key Derivation Function (KDF).

Unifies session_id generation so that SmartBoard preflight and
faculty ignition produce the same ID for the same scheduled class.

Formulas:
  - Scheduled (slot_id known): SHA256(slot_id + date)[:20]
  - Adhoc (no slot_id):        SHA256(section_id + smartboard_id + date)[:20]

Both are deterministic for a given (slot_id, date) or (section_id, board_id, date)
pair respectively.  The 20-hex-char output is compact enough for URLs
while providing 80 bits of collision resistance.
"""

import hashlib
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from app.core.timekernel.clock import Clock


def generate_deterministic_session_id(
    slot_id: str | None = None,
    section_id: str | None = None,
    smartboard_id: str | None = None,
    date: str | None = None,
    clock: "Clock | None" = None,
) -> str:
    if date is None:
        # The old code used the UTC date while session freshness used the
        # tenant-local date. Between 00:00 and 05:30 IST a class could get an
        # ID for "yesterday" while being validated as today.
        from app.core.timekernel import context_clock

        date = (clock or context_clock()).today().isoformat()

    if slot_id:
        raw = f"{slot_id}_{date}"
    elif section_id and smartboard_id:
        raw = f"{section_id}_{smartboard_id}_{date}"
    else:
        raw = f"{date}"

    return hashlib.sha256(raw.encode()).hexdigest()[:20]
