import logging
import os
from typing import Optional

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

from opentelemetry import metrics
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader, ConsoleMetricExporter
from opentelemetry.exporter.prometheus import PrometheusMetricReader
from prometheus_client import start_http_server

logger = logging.getLogger(__name__)

def setup_observability(app: FastAPI, service_name: str, endpoint: Optional[str] = None):
    """
    Sets up OpenTelemetry tracing and instrumentation for the FastAPI application.
    
    :param app: The FastAPI app instance.
    :param service_name: The name of the service (e.g., 'intelliattend-gateway').
    :param endpoint: The OTLP collector endpoint (optional).
    """
    try:
        # Define Resource
        resource = Resource(attributes={
            SERVICE_NAME: service_name,
            "environment": os.getenv("ENVIRONMENT", "development")
        })

        # Set up TracerProvider
        provider = TracerProvider(resource=resource)
        
        # Add Exporters
        if endpoint:
            # OTLP Exporter for Jaeger/Grafana/Collector
            otlp_exporter = OTLPSpanExporter(endpoint=endpoint, insecure=True)
            provider.add_span_processor(BatchSpanProcessor(otlp_exporter))
            logger.info("Observability: OTLP Span Exporter initialized for %s", endpoint)
        else:
            # Console Exporter for local debugging
            console_exporter = ConsoleSpanExporter()
            provider.add_span_processor(BatchSpanProcessor(console_exporter))
            logger.info("Observability: Console Span Exporter initialized (Local Debugging)")

        # Set global tracer provider
        trace.set_tracer_provider(provider)

        # Set up Metrics
        metric_reader = PrometheusMetricReader()
        meter_provider = MeterProvider(resource=resource, metric_readers=[metric_reader])
        metrics.set_meter_provider(meter_provider)

        # Instrument FastAPI
        FastAPIInstrumentor.instrument_app(app)
        
        logger.info("✅ OpenTelemetry tracing & Prometheus metrics initialized for '%s'", service_name)

    except Exception as e:
        logger.error("Failed to initialize observability: %s", str(e))

def get_meter(name: str):
    """Utility to get a meter for a specific module"""
    return metrics.get_meter(name)

# Define Core Application Metrics
meter = get_meter("intelliattend-core")

trust_validation_duration = meter.create_histogram(
    name="trust_validation_duration",
    description="Time spent validating trust tokens",
    unit="ms"
)

trust_score_gauge = meter.create_gauge(
    name="trust_score_current",
    description="Current trust score of incoming attendance marks"
)

error_counter = meter.create_counter(
    name="api_exceptions_total",
    description="Total number of exceptions caught by middleware",
    unit="1"
)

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
