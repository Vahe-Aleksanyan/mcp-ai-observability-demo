import os
import random
import time
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from services.common.logging_setup import logger, bind_request
from services.common.metrics import REQUESTS, LATENCY, metrics_endpoint, Timer


SERVICE = os.getenv("SERVICE_NAME", "inventory")
PORT = int(os.getenv("SERVICE_PORT", 8003))

app = FastAPI(title=f"{SERVICE} service")

STOCK = {"widget": 1000, "gadget": 500, "sprocket": 1200}


@app.get("/health")
async def health():
    return {"ok": True, "service": SERVICE}


@app.get("/metrics")
async def metrics():
    return metrics_endpoint()


@app.get("/stock")
async def stock(request: Request, item: str = "widget"):
    bound = bind_request(
        logger,
        route="/stock",
        trace_id=request.headers.get("X-Trace-Id"),
    )

    delay = random.uniform(0.005, 0.08)
    with Timer(LATENCY.labels(service=SERVICE, route="/stock")):
        time.sleep(delay)

    if random.random() < 0.05:
        REQUESTS.labels(service=SERVICE, route="/stock", code="500").inc()
        bound.error(
            "db read failure",
            attrs={"latency_ms": int(delay * 1000), "item": item},
        )
        return JSONResponse(status_code=500, content={"ok": False})

    qty = STOCK.get(item, 0)
    REQUESTS.labels(service=SERVICE, route="/stock", code="200").inc()
    bound.info(
        "stock ok",
        attrs={"latency_ms": int(delay * 1000), "item": item, "qty": qty},
    )
    return {"ok": True, "item": item, "qty": qty}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=PORT)
