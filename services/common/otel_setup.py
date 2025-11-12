# services/common/otel_setup.py
import os
import logging
from typing import Optional, Dict

# OTel core
from opentelemetry._logs import set_logger_provider
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler

# Exporter (gRPC). For HTTP exporter, switch the import below.
from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter

# -------- Processor compatibility (try different import paths) --------
_LogProcessor = None
try:
    # Try importing from the export module (newer SDKs)
    from opentelemetry.sdk._logs.export import BatchLogRecordProcessor as _LogProcessor
except ImportError:
    try:
        # Try importing from the export module (older SDKs)
        from opentelemetry.sdk._logs.export import SimpleLogRecordProcessor as _LogProcessor
    except ImportError:
        try:
            # Fallback: try direct import from _logs (some versions)
            from opentelemetry.sdk._logs import SimpleLogRecordProcessor as _LogProcessor
        except ImportError:
            try:
                # Last resort: try BatchLogRecordProcessor from _logs
                from opentelemetry.sdk._logs import BatchLogRecordProcessor as _LogProcessor
            except ImportError:
                pass

if _LogProcessor is None:
    raise ImportError("Could not import any log record processor from opentelemetry.sdk._logs or opentelemetry.sdk._logs.export")

_LOGGER_PROVIDER: Optional[LoggerProvider] = None
_LOG_HANDLER: Optional[LoggingHandler] = None
_BASE_LOGGER: Optional[logging.Logger] = None


def _resolve_otlp_logs_endpoint() -> str:
    """
    Prefer OTEL_EXPORTER_OTLP_LOGS_ENDPOINT, then OTEL_EXPORTER_OTLP_ENDPOINT.
    Normalize gRPC endpoints (no http:// scheme).
    """
    ep = os.getenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT") or os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    if not ep:
        # gRPC default port; DO NOT prefix with http:// for gRPC
        ep = "otel-collector:4317"
    # If someone passed http(s)://host:4317 for gRPC, strip scheme for safety
    if ep.startswith("http://") or ep.startswith("https://"):
        ep = ep.split("://", 1)[1]
    return ep


def init_otel_logging(service_name: str, service_version: str, environment: str):
    """
    Initialize OpenTelemetry logging pipeline and attach a stdlib LoggingHandler
    that forwards records to the OTLP gRPC exporter.
    Safe to call multiple times (idempotent).
    """
    global _LOGGER_PROVIDER, _LOG_HANDLER, _BASE_LOGGER
    if _LOGGER_PROVIDER is not None:
        return

    resource = Resource.create(
        {
            "service.name": service_name,
            "service.version": service_version,
            "deployment.environment": environment,
        }
    )

    provider = LoggerProvider(resource=resource)
    set_logger_provider(provider)

    exporter = OTLPLogExporter(
        endpoint=_resolve_otlp_logs_endpoint(),
        insecure=True,  # set to False if using TLS
    )

    # Use whichever processor is available on this SDK
    provider.add_log_record_processor(_LogProcessor(exporter))

    # ---- LoggingHandler API differences across versions ----
    # Newer versions accept logger_provider=provider (preferred).
    # Older versions accept logger=provider.get_logger(...).
    handler: LoggingHandler
    try:
        handler = LoggingHandler(level=logging.INFO, logger_provider=provider)  # new API
    except TypeError:
        otel_logger = provider.get_logger(service_name)
        handler = LoggingHandler(level=logging.INFO, logger=otel_logger)  # old API

    base = logging.getLogger("otel_bridge")
    base.setLevel(logging.INFO)
    if not any(isinstance(h, LoggingHandler) for h in base.handlers):
        base.addHandler(handler)

    _LOGGER_PROVIDER = provider
    _LOG_HANDLER = handler
    _BASE_LOGGER = base


def emit_log(level: str, message: str, attributes: Optional[Dict] = None):
    """
    Send a structured log to the OTel collector.
    Attributes are attached in a way compatible with multiple handler versions.
    """
    global _BASE_LOGGER
    if _BASE_LOGGER is None:
        return  # not initialized; no-op

    attrs = attributes or {}

    # Some handler versions read from 'attributes', others may keep custom keys.
    extra = {
        "attributes": attrs,           # preferred by most OTel handlers
        "otel.attributes": attrs,      # fallback for custom mappings
    }

    lvl = (level or "INFO").upper()
    if lvl == "ERROR":
        _BASE_LOGGER.error(message, extra=extra)
    elif lvl in ("WARN", "WARNING"):
        _BASE_LOGGER.warning(message, extra=extra)
    elif lvl == "DEBUG":
        _BASE_LOGGER.debug(message, extra=extra)
    else:
        _BASE_LOGGER.info(message, extra=extra)
