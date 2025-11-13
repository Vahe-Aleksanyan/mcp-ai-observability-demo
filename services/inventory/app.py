import os
import random
import time
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from services.common.logging_setup import logger, bind_request
from services.common.metrics import REQUESTS, LATENCY, metrics_endpoint, Timer
from services.common.otel_setup import init_otel_logging, emit_log
from services.common.otel_tracing import init_tracer, instrument_fastapi, current_trace_id_hex

SERVICE = os.getenv("SERVICE_NAME", "inventory")
PORT = int(os.getenv("SERVICE_PORT", 8003))
ENV = os.getenv("APP_ENV", "dev")
VERSION = os.getenv("SERVICE_VERSION", "v0.1.0")

# Initialize OTel (logs -> OTLP gRPC -> Collector -> Loki)
init_otel_logging(service_name=SERVICE, service_version=VERSION, environment=ENV)

# Initialize OTel (traces -> OTLP gRPC -> Collector -> Tempo)
init_tracer(service_name=SERVICE, service_version=VERSION, environment=ENV)

app = FastAPI(title=f"{SERVICE} service")

# Instrument FastAPI for automatic tracing
instrument_fastapi(app)

STOCK = {"widget": 1000, "gadget": 500, "sprocket": 1200}

@app.get("/health")
async def health():
    return {"ok": True, "service": SERVICE}

@app.get("/metrics")
async def metrics():
    return metrics_endpoint()

@app.get("/stock")
async def stock(request: Request, item: str = "widget"):
    # Get trace ID from OpenTelemetry context
    trace_id = current_trace_id_hex()
    bound = bind_request(
        logger,
        route="/stock",
        trace_id=trace_id,
    )

    delay = random.uniform(0.005, 0.08)
    with Timer(LATENCY.labels(service=SERVICE, route="/stock")):
        time.sleep(delay)

    if random.random() < 0.05:
        REQUESTS.labels(service=SERVICE, route="/stock", code="500").inc()
        payload = {
            "latency_ms": int(delay * 1000),
            "item": item,
            "route": "/stock",
            "trace_id": trace_id,
        }
        bound.error("db read failure", attrs=payload)
        emit_log("ERROR", "db read failure", attributes=payload)  # <-- OTel
        return JSONResponse(status_code=500, content={"ok": False})

    qty = STOCK.get(item, 0)
    REQUESTS.labels(service=SERVICE, route="/stock", code="200").inc()
    payload = {
        "latency_ms": int(delay * 1000),
        "item": item,
        "qty": qty,
        "route": "/stock",
        "trace_id": trace_id,
    }
    bound.info("stock ok", attrs=payload)
    emit_log("INFO", "stock ok", attributes=payload)             # <-- OTel
    return {"ok": True, "item": item, "qty": qty}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=PORT)
