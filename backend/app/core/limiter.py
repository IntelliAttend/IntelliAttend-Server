import logging

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

logger = logging.getLogger(__name__)


def get_ip_key(request: Request):
    """Default key: Client IP Address"""
    return get_remote_address(request)


def get_auth_key(request: Request):
    """
    Advanced Key Builder for Auth Endpoints.
    Solves the 'Hostel Wi-Fi' (NAT) problem by rate-limiting based on User ID.

    Order of preference:
    1. X-User-ID Header (Explicitly sent by mobile app for rate-limiting)
    2. Client IP Address (Fallback)
    """
    user_id = request.headers.get("X-User-ID") or request.headers.get("X-Identifier")

    if user_id:
        # Rate limit based on the specific account being accessed
        return f"auth_limit:{user_id.strip().lower()}"

    # Fallback to IP if no identifier provided
    return get_remote_address(request)


def get_reader_key(request: Request):
    """Rate-limit device endpoints per reader UID, falling back to client IP.

    A reader UID is authenticated by its pairing secret, but the limit is
    applied before auth — a spoofed UID only throttles its own bucket.
    """
    device_uid = request.headers.get("X-Reader-Device-Uid")
    if device_uid:
        return f"reader_limit:{device_uid.strip().lower()}"
    return get_remote_address(request)


# Global limiter instance.
limiter = Limiter(key_func=get_ip_key)

# A second limiter keyed by the account the client names.
#
# The header is client-controlled, so on its own it is not a limit: a caller
# can rotate it and get a fresh bucket every time. It is still useful for
# the NAT case (many students behind one school gateway), so it is applied
# *in addition to* the per-IP limiter rather than instead of it. The IP
# ceiling is the real control.
auth_limiter = Limiter(key_func=get_auth_key)
