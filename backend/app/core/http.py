"""
HTTP Client Configuration (v2.1.1)
=================================
Standardized HTTP client configuration for the IntelliAttend Server.
Implements remediation Gap 2.3: Explicit timeouts on all HTTP calls.
"""

import logging

import httpx

logger = logging.getLogger(__name__)

# Standard timeout of 10 seconds as per Remediation Plan Gap 2.3
DEFAULT_TIMEOUT = 10.0

# Standard limits to prevent resource exhaustion
DEFAULT_LIMITS = httpx.Limits(max_keepalive_connections=10, max_connections=50)


def get_async_client() -> httpx.AsyncClient:
    """
    Returns an AsyncClient with standardized timeouts and limits.
    Usage:
        async with get_async_client() as client:
            response = await client.get("https://api.example.com")
    """
    return httpx.AsyncClient(
        timeout=DEFAULT_TIMEOUT,
        limits=DEFAULT_LIMITS,
        headers={"User-Agent": "IntelliAttend-Server/2.1.1"},
    )


# Global shared client (optional, use with care in FastAPI)
# _client = httpx.AsyncClient(timeout=DEFAULT_TIMEOUT, limits=DEFAULT_LIMITS)
# async def get_shared_client():
#     return _client
