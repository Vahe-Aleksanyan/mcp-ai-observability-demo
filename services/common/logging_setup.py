import os
import sys
import time
import uuid
from typing import Optional

try:
    import structlog
except ImportError:
    # Fallback to stdlib logging with JSON-like formatting
    import json
    import logging

    logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(message)s")
    logger = logging.getLogger("fallback")

    def get_logger():
        class _L:
            def bind(self, **kw):
                self._ctx = kw
                return self

            def _emit(self, level, msg, **kw):
                data = {
                    "ts": time.strftime('%Y-%m-%dT%H:%M:%S%z'),
                    "level": level,
                    "msg": msg,
                }
                data.update(getattr(self, "_ctx", {}))
                data.update(kw)
                logging.info(json.dumps(data, ensure_ascii=False))

            def info(self, msg, **kw):
                self._emit("INFO", msg, **kw)

            def warning(self, msg, **kw):
                self._emit("WARN", msg, **kw)

            def error(self, msg, **kw):
                self._emit("ERROR", msg, **kw)

        return _L()

    def configure_logger():
        return get_logger()

else:
    def configure_logger():
        timestamper = structlog.processors.TimeStamper(fmt="iso")
        structlog.configure(
            processors=[
                structlog.contextvars.merge_contextvars,
                timestamper,
                structlog.processors.add_log_level,
                structlog.processors.StackInfoRenderer(),
                structlog.processors.format_exc_info,
                structlog.processors.JSONRenderer(),
            ],
            wrapper_class=structlog.make_filtering_bound_logger(20),
            cache_logger_on_first_use=True,
        )
        return structlog.get_logger()

    def get_logger():
        return structlog.get_logger()


SERVICE_NAME = os.getenv("SERVICE_NAME", "unknown")
SERVICE_VERSION = os.getenv("SERVICE_VERSION", "v0")
APP_ENV = os.getenv("APP_ENV", "dev")

logger = configure_logger()

def trace_context(trace_id: Optional[str]) -> str:
    if not trace_id:
        trace_id = str(uuid.uuid4())
    return f"[trace_id={trace_id}]"


def bind_request(logger, route: str, trace_id: Optional[str]):
    return logger.bind(
        service=SERVICE_NAME,
        version=SERVICE_VERSION,
        env=APP_ENV,
        route=route,
        trace_id=trace_context(trace_id),
    )

