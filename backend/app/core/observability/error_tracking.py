import logging

logger = logging.getLogger(__name__)


def init_error_tracking():
    dsn = None
    try:
        from app.core.config import settings

        dsn = getattr(settings, "SENTRY_DSN", None) or getattr(settings, "GLITCHTIP_DSN", None)
    except Exception as e:
        logger.warning("Failed to read error tracking DSN from settings: %s", e)

    if not dsn:
        logger.info("Error tracking: no DSN configured, skipping")
        return

    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.logging import LoggingIntegration

        sentry_sdk.init(
            dsn=dsn,
            integrations=[
                FastApiIntegration(),
                LoggingIntegration(level=logging.WARNING, event_level=logging.ERROR),
            ],
            traces_sample_rate=0.1,
            send_default_pii=False,
        )
        logger.info("Error tracking initialized with DSN: %s", dsn[:20] + "...")
    except ImportError:
        logger.info("Error tracking: sentry-sdk not installed, skipping")
    except Exception as e:
        logger.warning("Error tracking initialization failed: %s", e)
