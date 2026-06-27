from logging import getLogger

from app.core.observability.log_config import (
    JsonFormatter,
    TraceIdFilter,
    get_trace_id,
    log_request_middleware,
    request_trace_id,
    setup_logging,
)
from app.core.observability.metrics import (
    MetricsMiddleware,
    api_exceptions_total,
    get_meter,
    http_request_duration_seconds,
    http_requests_in_progress,
    http_requests_total,
    record_ws_connect,
    record_ws_disconnect,
    record_ws_error,
    record_ws_message,
    requests_by_role_total,
    set_active_websockets,
    trust_score_current,
    trust_validation_duration,
    update_system_stats,
)
from app.core.observability.tracing import get_meter as get_tracing_meter
from app.core.observability.tracing import get_tracer, shutdown_observability

logger = getLogger(__name__)


def setup_observability(app, service_name: str = "intelliattend-api", endpoint: str | None = None):
    from app.core.observability.error_tracking import init_error_tracking
    from app.core.observability.tracing import setup_observability as setup_tracing

    setup_tracing(app, service_name, endpoint)
    init_error_tracking()
    logger.info("Observability stack initialized")
