"""Signed parent-completion links for office-created admissions.

The office captures the minimum Step-5 data and creates the admission. A
signed link (no new table) lets the guardian open the public form, verify
their phone with the existing WhatsApp OTP service, and fill the remaining
data on the SAME admission — never a duplicate enquiry.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from app.core.config import settings

PURPOSE = "parent_complete_v1"
TTL_SECONDS = 7 * 24 * 3600


class LinkError(Exception):
    """A link is invalid, expired or for the wrong tenant."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(payload: bytes) -> str:
    return hmac.new(
        settings.JWT_SECRET.encode(), f"{PURPOSE}:".encode() + payload, hashlib.sha256
    ).hexdigest()


def make_token(*, admission_id: str, institution_id: str, slug: str) -> tuple[str, int]:
    expires = int(time.time()) + TTL_SECONDS
    body = _b64(json.dumps(
        {"a": admission_id, "i": institution_id, "s": slug, "e": expires},
        separators=(",", ":"),
    ).encode())
    token = f"{body}.{_sign(body.encode())}"
    return token, expires


def parse_token(token: str) -> dict[str, Any]:
    try:
        body, signature = token.split(".", 1)
    except ValueError as exc:
        raise LinkError("Invalid parent link") from exc
    if not hmac.compare_digest(_sign(body.encode()), signature):
        raise LinkError("Invalid parent link")
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, UnicodeDecodeError) as exc:
        raise LinkError("Invalid parent link") from exc
    if int(payload.get("e", 0)) < int(time.time()):
        raise LinkError("This parent link has expired. Ask the office for a new one.")
    for key in ("a", "i", "s"):
        if not payload.get(key):
            raise LinkError("Invalid parent link")
    return payload
