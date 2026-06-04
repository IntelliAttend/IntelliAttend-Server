import logging
import os

from fastapi import FastAPI
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.exporter.prometheus import PrometheusMetricReader
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter, SimpleSpanProcessor

from app.core.config import settings

logger = logging.getLogger(__name__)


def setup_observability(app: FastAPI, service_name: str, endpoint: str | None = None):
    """
    Sets up OpenTelemetry tracing and instrumentation for the FastAPI application.

    :param app: The FastAPI app instance.
    :param service_name: The name of the service (e.g., 'intelliattend-gateway').
    :param endpoint: The OTLP collector endpoint (optional).
    """
    try:
        # Define Resource
        resource = Resource(
            attributes={
                SERVICE_NAME: service_name,
                "environment": os.getenv("ENVIRONMENT", "development"),
            }
        )

        # Set up TracerProvider
        provider = TracerProvider(resource=resource)

        # Add Exporters
        if endpoint:
            # OTLP Exporter for Jaeger/Grafana/Collector
            otlp_exporter = OTLPSpanExporter(endpoint=endpoint, insecure=True)
            provider.add_span_processor(BatchSpanProcessor(otlp_exporter))
            logger.info("Observability: OTLP Span Exporter initialized for %s", endpoint)
        if settings.ENVIRONMENT == "production" or settings.DEBUG_TELEMETRY_STREAM:
            console_exporter = ConsoleSpanExporter()
            provider.add_span_processor(SimpleSpanProcessor(console_exporter))
            logger.info("Observability: Console Span Exporter initialized")

        # Set global tracer provider
        trace.set_tracer_provider(provider)

        # Set up Metrics
        metric_reader = PrometheusMetricReader()
        meter_provider = MeterProvider(resource=resource, metric_readers=[metric_reader])
        metrics.set_meter_provider(meter_provider)

        # Define Core Application Meter (global)
        # Note: Actual metrics are defined in app.core.metrics

        # Instrument FastAPI
        try:
            FastAPIInstrumentor.instrument_app(app)
        except Exception as e:
            logger.warning("Observability: FastAPI instrumentation skipped (%s)", e)

        # Instrument Logging (Log ↔ Trace bridge)
        try:
            from opentelemetry.instrumentation.logging import LoggingInstrumentor

            LoggingInstrumentor().instrument(set_logging_format=True)
        except ImportError:
            logger.debug("Observability: Logging instrumentation skipped (dependency missing)")
        except Exception as e:
            logger.warning("Observability: Logging instrumentation skipped (%s)", e)

        logger.info("✅ OpenTelemetry context initialized for '%s'", service_name)

    except Exception as e:
        logger.error("Failed to initialize observability: %s", str(e))


def get_meter(name: str):
    """Utility to get a meter for a specific module"""
    from opentelemetry import metrics

    return metrics.get_meter(name)


def get_tracer(name: str):
    """Utility to get a tracer for a specific module"""
    return trace.get_tracer(name)


def shutdown_observability():
    """Gracefully shutdown OpenTelemetry providers to flush remaining spans/metrics"""
    try:
        tracer_provider = trace.get_tracer_provider()
        if hasattr(tracer_provider, "shutdown"):
            tracer_provider.shutdown()
            logger.info("Observability: Tracer provider shut down")

        meter_provider = metrics.get_meter_provider()
        if hasattr(meter_provider, "shutdown"):
            meter_provider.shutdown()
            logger.info("Observability: Meter provider shut down")
    except Exception as e:
        logger.error("Error shutting down observability: %s", str(e))
