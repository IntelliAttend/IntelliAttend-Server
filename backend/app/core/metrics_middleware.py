import logging
import time

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware

from app.core import metrics

# from app.core.auth import get_user_id_from_token

logger = logging.getLogger(__name__)


class MetricsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        # 1. Track in-progress requests
        metrics.http_requests_in_progress.add(1)

        start_time = time.time()
        method = request.method
        route = self._get_route_template(request)
        status_code = 500  # Default to 500 if something crashes before response

        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        except Exception as e:
            metrics.api_exceptions_total.add(1, {"type": type(e).__name__})
            raise e
        finally:
            duration = time.time() - start_time
            metrics.http_requests_in_progress.add(-1)

            # 2. Record Latency & Total Requests
            labels = {"method": method, "route": route, "status_code": str(status_code)}
            metrics.http_request_duration_seconds.record(duration, labels)
            metrics.http_requests_total.add(1, labels)

            # 3. Track Per-Role Requests (if authenticated)
            role = self._extract_role(request)
            metrics.requests_by_role_total.add(1, {"role": role or "anonymous"})

    def _get_route_template(self, request: Request) -> str:
        """Simplified route templating to avoid high cardinality in Prometheus"""
        path = request.url.path
        # Basic normalization for common patterns
        if path.startswith("/api/v1/attendance/"):
            return "/api/v1/attendance/{id}"
        if path.startswith("/api/v1/student/"):
            return "/api/v1/student/{id}"
        if path.startswith("/api/v1/session/"):
            return "/api/v1/session/{id}"
        if path.startswith("/api/v1/health/"):
            return "/api/v1/health"
        if path.startswith("/api/v1/infra/"):
            return "/api/v1/infra/{id}"
        return path

    def _extract_role(self, request: Request) -> str | None:
        """Extract user role from JWT token efficiently"""
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header.split(" ")[1]
            try:
                # Fast decode without heavy verification just for metrics
                # In production, another middleware should have already verified this
                from jose import jwt

                from app.core.config import settings

                payload = jwt.decode(
                    token,
                    settings.JWT_SECRET,
                    algorithms=[settings.JWT_ALGORITHM],
                    options={"verify_exp": False},
                )
                return payload.get("role")
            except Exception:
                return None
        return None
