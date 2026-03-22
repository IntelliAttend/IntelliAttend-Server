from slowapi import Limiter
from slowapi.util import get_remote_address
from fastapi import Request
import logging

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

# Global limiter instance
limiter = Limiter(key_func=get_ip_key)
