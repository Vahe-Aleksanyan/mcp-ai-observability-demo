import os, random, time
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from prometheus_client import Counter

from services.common.logging_setup import logger, bind_request
from services.common.metrics import REQUESTS, LATENCY, metrics_endpoint, Timer
from services.common.otel_setup import init_otel_logging, emit_log
from services.common.otel_tracing import init_tracer, instrument_fastapi, current_trace_id_hex

SERVICE = os.getenv("SERVICE_NAME", "auth")
PORT = int(os.getenv("SERVICE_PORT", 8001))
ENV = os.getenv("APP_ENV", "dev")
VERSION = os.getenv("SERVICE_VERSION", "v0.1.0")

# --- OTel logs to collector -> Loki
init_otel_logging(service_name=SERVICE, service_version=VERSION, environment=ENV)

# --- OTel tracing to collector -> Tempo
init_tracer(service_name=SERVICE, service_version=VERSION, environment=ENV)

app = FastAPI(title=f"{SERVICE} service")

# --- Instrument FastAPI for automatic tracing
instrument_fastapi(app)

AUTH_FAILURES = Counter("auth_failures_total", "Auth failures", labelnames=("reason",))

@app.get("/health")
async def health():
    return {"ok": True, "service": SERVICE}

@app.get("/metrics")
async def metrics():
    return metrics_endpoint()

@app.post("/login")
async def login(request: Request):
    # Get trace ID from OpenTelemetry context
    trace_id = current_trace_id_hex()
    bound = bind_request(logger, route="/login", trace_id=trace_id)

    delay = random.uniform(0.01, 0.2)
    with Timer(LATENCY.labels(service=SERVICE, route="/login")):
        time.sleep(delay)
        if random.random() < 0.10:
            reason = random.choice(["expired_token", "bad_password", "rate_limit"])
            AUTH_FAILURES.labels(reason=reason).inc()
            REQUESTS.labels(service=SERVICE, route="/login", code="401").inc()
            payload = {"latency_ms": int(delay*1000), "reason": reason, "route": "/login", "trace_id": trace_id}
            bound.error("login failed", attrs=payload)
            emit_log("ERROR", "login failed", attributes=payload)
            return JSONResponse(status_code=401, content={"ok": False, "reason": reason})

        REQUESTS.labels(service=SERVICE, route="/login", code="200").inc()
        payload = {"latency_ms": int(delay*1000), "route": "/login", "trace_id": trace_id}
        bound.info("login ok", attrs=payload)
        emit_log("INFO", "login ok", attributes=payload)
        return {"ok": True}
