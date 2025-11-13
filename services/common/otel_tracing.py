import os
from typing import Optional

from opentelemetry import trace
from opentelemetry.trace import get_current_span
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.asgi import OpenTelemetryMiddleware
from opentelemetry.instrumentation.requests import RequestsInstrumentor


_TRACER_INITIALIZED = False


def _otlp_endpoint() -> str:
    # Prefer explicit traces endpoint if someone set it, else generic
    ep = os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT") or os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    if not ep:
        # Using collector gRPC inside docker network
        ep = "http://otel-collector:4317"
    return ep


def init_tracer(service_name: str, service_version: str, environment: str):
    global _TRACER_INITIALIZED
    if _TRACER_INITIALIZED:
        return

    resource = Resource.create({
        "service.name": service_name,
        "service.version": service_version,
        "deployment.environment": environment,
    })

    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=_otlp_endpoint(), insecure=True)
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)

    # Outbound HTTP
    RequestsInstrumentor().instrument()
    _TRACER_INITIALIZED = True


def instrument_fastapi(app):
    """Attach ASGI middleware and FastAPI auto-instrumentation."""
    # ASGI middleware provides context propagation for FastAPI
    app.add_middleware(OpenTelemetryMiddleware)
    FastAPIInstrumentor().instrument_app(app)


def current_trace_id_hex() -> Optional[str]:
    span = get_current_span()
    ctx = span.get_span_context()
    if ctx and ctx.is_valid:
        # format 32-hex, matching Tempo/Grafana view
        return f"{ctx.trace_id:032x}"
    return None
