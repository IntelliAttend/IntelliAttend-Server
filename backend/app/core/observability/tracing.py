import logging
import os

from fastapi import FastAPI
from opentelemetry import metrics, trace
from opentelemetry.exporter.prometheus import PrometheusMetricReader
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

logger = logging.getLogger(__name__)


def setup_observability(app: FastAPI, service_name: str, endpoint: str | None = None):
    try:
        resource = Resource(
            attributes={
                SERVICE_NAME: service_name,
                "environment": os.getenv("ENVIRONMENT", "development"),
            }
        )

        provider = TracerProvider(resource=resource)

        if endpoint:
            try:
                from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

                otlp_exporter = OTLPSpanExporter(endpoint=endpoint, insecure=True)
                provider.add_span_processor(BatchSpanProcessor(otlp_exporter))
                logger.info("Observability: OTLP Span Exporter initialized for %s", endpoint)
            except ImportError:
                logger.warning("Observability: OTLP exporter not installed — skipping")
            except Exception as e:
                logger.warning("Observability: OTLP exporter failed: %s", e)
        elif os.getenv("ENVIRONMENT") != "production":
            console_exporter = ConsoleSpanExporter()
            provider.add_span_processor(BatchSpanProcessor(console_exporter))
            logger.info("Observability: Console Span Exporter initialized (Local Debugging)")

        trace.set_tracer_provider(provider)

        metric_reader = PrometheusMetricReader()
        meter_provider = MeterProvider(resource=resource, metric_readers=[metric_reader])
        metrics.set_meter_provider(meter_provider)

        try:
            FastAPIInstrumentor.instrument_app(app)
        except Exception as e:
            logger.warning("Observability: FastAPI instrumentation skipped (%s)", e)

        try:
            from opentelemetry.instrumentation.logging import LoggingInstrumentor

            LoggingInstrumentor().instrument(set_logging_format=True)
        except ImportError:
            logger.debug("Observability: Logging instrumentation skipped (dependency missing)")
        except Exception as e:
            logger.warning("Observability: Logging instrumentation skipped (%s)", e)

        logger.info("OpenTelemetry context initialized for '%s'", service_name)

    except Exception as e:
        logger.error("Failed to initialize observability: %s", str(e))


def get_meter(name: str):
    from opentelemetry import metrics

    return metrics.get_meter(name)


def get_tracer(name: str):
    return trace.get_tracer(name)


def shutdown_observability():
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
