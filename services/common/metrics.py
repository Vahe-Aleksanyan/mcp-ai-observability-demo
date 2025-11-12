import time
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
from fastapi import Response


# ---- Metrics Definitions ----
REQUESTS = Counter(
    "http_requests_total",
    "Total HTTP requests",
    labelnames=("service", "route", "code"),
)

LATENCY = Histogram(
    "http_request_duration_seconds",
    "Request latency (seconds)",
    labelnames=("service", "route"),
    buckets=(0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5),
)


# ---- FastAPI Metrics Endpoint ----
def metrics_endpoint():
    """Expose Prometheus metrics in text format."""
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


# ---- Latency Timer Helper ----
class Timer:
    """Context manager for measuring request latency and recording it in a Histogram."""

    def __init__(self, hist: Histogram):
        self.hist = hist
        self.t0 = None

    def __enter__(self):
        self.t0 = time.perf_counter()
        return self

    def __exit__(self, exc_type, exc, tb):
        duration = max(time.perf_counter() - self.t0, 0.0)
        self.hist.observe(duration)
