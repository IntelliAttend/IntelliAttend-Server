import hashlib
import logging

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

logger = logging.getLogger(__name__)


def get_ip_key(request: Request):
    """Default key: Client IP Address"""
    return get_remote_address(request)


def _hash_token(raw: str) -> str:
    # Short, non-reversible per-token fingerprint. Avoids logging or storing
    # raw JWTs in Redis / SlowAPI internal state, but is stable enough that
    # the same caller across requests produces the same key.
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def get_authenticated_uid_key(request: Request):
    """
    Identity-bound rate-limit key for authenticated endpoints.

    The "Hostel WiFi" (NAT) problem: 500 students on one dorm router share
    a single egress IP. Keying SlowAPI by IP would let one spamming student
    DoS all 499 honest classmates. So we key by the JWT bearer-token
    fingerprint, which uniquely identifies the *caller*, not the network.

    We cannot key by `current_user.uid` directly because SlowAPI runs in
    middleware *before* FastAPI's dependency injection. Verifying the JWT
    twice (once here, once in `get_current_user`) is wasteful, so we use
    a stable hash of the bearer token as a proxy:

      - same token → same key → same student → throttled correctly
      - different tokens at same IP → different keys → no collateral damage

    If the request has no Authorization header (public endpoints), we fall
    back to IP so the limiter still has *some* protection.
    """
    auth_header = request.headers.get("authorization") or request.headers.get(
        "Authorization"
    )
    if auth_header and auth_header.lower().startswith("bearer "):
        token = auth_header.split(" ", 1)[1].strip()
        if token:
            return f"uid:{_hash_token(token)}"

    return f"ip:{get_remote_address(request)}"


# Backwards-compat alias — old code referenced `get_auth_key`.
# New code should prefer `get_authenticated_uid_key` for clarity.
get_auth_key = get_authenticated_uid_key


# Global limiter instance.
# We default to UID-bound keying because every authenticated route should
# benefit from it. Public routes can override with `key_func=get_ip_key` on
# the decorator if needed.
limiter = Limiter(key_func=get_authenticated_uid_key)
