import logging
from datetime import datetime, timedelta, timezone

from app.core.observability.log_config import request_trace_id

logger = logging.getLogger(__name__)
