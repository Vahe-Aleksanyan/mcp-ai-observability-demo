import os
import random
import time
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from prometheus_client import Counter

from services.common.logging_setup import logger, bind_request
from services.common.metrics import REQUESTS, LATENCY, metrics_endpoint, Timer
from services.common.otel_setup import init_otel_logging, emit_log  # <-- NEW

SERVICE = os.getenv("SERVICE_NAME", "billing")
PORT = int(os.getenv("SERVICE_PORT", 8002))
ENV = os.getenv("APP_ENV", "dev")                   # <-- NEW
VERSION = os.getenv("SERVICE_VERSION", "v0.1.0")   # <-- NEW

# Initialize OpenTelemetry log exporter (to OTEL Collector -> Loki)  <-- NEW
init_otel_logging(service_name=SERVICE, service_version=VERSION, environment=ENV)

app = FastAPI(title=f"{SERVICE} service")

PAYMENT_ERRORS = Counter(
    "billing_payment_errors_total",
    "Payment errors",
    labelnames=("provider",),
)

@app.get("/health")
async def health():
    return {"ok": True, "service": SERVICE}

@app.get("/metrics")
async def metrics():
    return metrics_endpoint()

@app.post("/charge")
async def charge(request: Request):
    # capture trace id from incoming header so logs correlate across services
    trace_id = request.headers.get("X-Trace-Id")            # <-- NEW
    bound = bind_request(
        logger,
        route="/charge",
        trace_id=trace_id,
    )

    delay = random.uniform(0.02, 0.5)
    provider = random.choice(["stripe", "adyen", "paypal"])  # vary some labels

    with Timer(LATENCY.labels(service=SERVICE, route="/charge")):
        time.sleep(delay)

    p = random.random()
    if p < 0.08:
        PAYMENT_ERRORS.labels(provider=provider).inc()
        REQUESTS.labels(service=SERVICE, route="/charge", code="502").inc()
        payload = {                                         # <-- NEW
            "latency_ms": int(delay * 1000),
            "provider": provider,
            "route": "/charge",
            "trace_id": trace_id,
        }
        bound.error("payment gateway error", attrs=payload)
        emit_log("ERROR", "payment gateway error", attributes=payload)   # <-- NEW
        return JSONResponse(
            status_code=502,
            content={"ok": False, "provider": provider},
        )

    elif p < 0.16:
        REQUESTS.labels(service=SERVICE, route="/charge", code="408").inc()
        payload = {                                         # <-- NEW
            "latency_ms": int(delay * 1000),
            "provider": provider,
            "route": "/charge",
            "trace_id": trace_id,
        }
        bound.warning("payment timeout", attrs=payload)
        emit_log("WARN", "payment timeout", attributes=payload)          # <-- NEW
        return JSONResponse(
            status_code=408,
            content={"ok": False, "timeout": True},
        )

    REQUESTS.labels(service=SERVICE, route="/charge", code="200").inc()
    payload = {                                             # <-- NEW
        "latency_ms": int(delay * 1000),
        "provider": provider,
        "route": "/charge",
        "trace_id": trace_id,
    }
    bound.info("charge ok", attrs=payload)
    emit_log("INFO", "charge ok", attributes=payload)                      # <-- NEW
    return {"ok": True, "provider": provider}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=PORT)
