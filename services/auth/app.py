import os
import random
import time
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from prometheus_client import Counter
from services.common.logging_setup import logger, bind_request
from services.common.metrics import REQUESTS, LATENCY, metrics_endpoint, Timer


SERVICE = os.getenv("SERVICE_NAME", "auth")
PORT = int(os.getenv("SERVICE_PORT", 8001))

app = FastAPI(title=f"{SERVICE} service")

AUTH_FAILURES = Counter(
    "auth_failures_total",
    "Auth failures",
    labelnames=("reason",),
)


@app.get("/health")
async def health():
    return {"ok": True, "service": SERVICE}


@app.get("/metrics")
async def metrics():
    return metrics_endpoint()


@app.post("/login")
async def login(request: Request):
    bound = bind_request(
        logger,
        route="/login",
        trace_id=request.headers.get("X-Trace-Id"),
    )

    # Simulate variable latency
    delay = random.uniform(0.01, 0.2)
    with Timer(LATENCY.labels(service=SERVICE, route="/login")):
        time.sleep(delay)

    # 10% failure bursty
    if random.random() < 0.10:
        reason = random.choice(["expired_token", "bad_password", "rate_limit"])
        AUTH_FAILURES.labels(reason=reason).inc()
        REQUESTS.labels(service=SERVICE, route="/login", code="401").inc()
        bound.error(
            "login failed",
            attrs={"latency_ms": int(delay * 1000), "reason": reason},
        )
        return JSONResponse(
            status_code=401,
            content={"ok": False, "reason": reason},
        )

    REQUESTS.labels(service=SERVICE, route="/login", code="200").inc()
    bound.info("login ok", attrs={"latency_ms": int(delay * 1000)})
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=PORT)
