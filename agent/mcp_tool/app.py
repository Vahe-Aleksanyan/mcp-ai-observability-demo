import os
import json
import re
import asyncio
import time
from typing import Dict, Any, Optional, AsyncIterator, Set
from urllib.parse import quote

import httpx
import websockets
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import StreamingResponse, JSONResponse

# ---- Config ----
LOKI_URL = os.getenv("LOKI_URL", "http://loki:3100")
# Default query: match all logs (user can override with MCP_TAIL_QUERY env var)
# Note: Loki 2.9.8 may require at least one label matcher, so try {job=~".+"} if {} fails
# If labels are configured, use: {level="ERROR"} or {service=~".+"} |= "ERROR"
TAIL_QUERY_DEFAULT = os.getenv("MCP_TAIL_QUERY", "{job=~\".+\"}")
TAIL_DELAY_ON_ERROR_SEC = float(os.getenv("MCP_TAIL_BACKOFF", "1.0"))
TAIL_ENDPOINT_HTTP = f"{LOKI_URL}/loki/api/v1/tail"
QUERY_RANGE_ENDPOINT = f"{LOKI_URL}/loki/api/v1/query_range"

app = FastAPI(title="MCP Tool — real-time Loki tail + query proxy")

# Fanout infrastructure
_subscribers: Set[asyncio.Queue] = set()
_tail_task: Optional[asyncio.Task] = None
_tail_lock: Optional[asyncio.Lock] = None

def _get_tail_lock():
    """Lazy initialization of lock to avoid issues at import time."""
    global _tail_lock
    if _tail_lock is None:
        _tail_lock = asyncio.Lock()
    return _tail_lock

HEX32 = re.compile(r"[a-fA-F0-9]{32}")

def _ns_now() -> int:
    return int(time.time() * 1e9)

# ---------- Normalization ----------
def normalize_record(ts_ns: int, labels: Dict[str, str], line: str) -> Dict[str, Any]:
    """
    Normalize a Loki log into a stable schema the agent can rely on.
    Understands both:
      - labeled streams (service/env/version/route/trace_id)
      - OTel JSON envelope (body, severity, attributes, resources{service.name,...})
    """
    # Start with label-derived values
    svc_label = labels.get("service") or labels.get("service_name") or labels.get("job") or ""
    # If the job is like "mcp-demo/auth", keep both forms
    service = svc_label
    if "/" in service:
        service = service.split("/")[-1]

    base = {
        "ts_ns": int(ts_ns),
        "service": service,
        "service_label": svc_label,  # keep the exact Loki label too
        "env": labels.get("env") or labels.get("deployment_environment") or "",
        "version": labels.get("version") or labels.get("service_version") or "",
        "level": labels.get("level") or labels.get("log_severity") or "",
        "route": labels.get("route") or "",
        "trace_id": labels.get("trace_id") or "",
        "raw": line,
        "msg": "",
        "attrs": {},
        "labels": labels,
    }

    # Try to parse the JSON line from the OTel exporter
    obj = None
    try:
        obj = json.loads(line)
    except Exception:
        obj = None

    if isinstance(obj, dict):
        # Message / severity
        base["msg"] = obj.get("msg") or obj.get("message") or obj.get("body") or base["msg"]
        base["level"] = base["level"] or obj.get("level") or obj.get("severity") or base["level"]

        # Attributes may live under "attributes" or "attrs"
        attrs = {}
        a1 = obj.get("attributes")
        if isinstance(a1, dict):
            attrs.update(a1)
        a2 = obj.get("attrs")
        if isinstance(a2, dict):
            attrs.update(a2)
        base["attrs"] = attrs or base["attrs"]

        # Route/trace in attributes or top-level variants
        base["route"] = base["route"] or obj.get("route") or attrs.get("route") or base["route"]

        # Trace id can be trace_id, traceid, traceId, or in attrs
        base["trace_id"] = (
            base["trace_id"]
            or obj.get("trace_id")
            or obj.get("traceid")
            or obj.get("traceId")
            or attrs.get("trace_id")
            or attrs.get("traceid")
            or base["trace_id"]
        )

        # Pull service/env/version from OTel "resources" if labels didn’t provide them
        res = obj.get("resources")
        if isinstance(res, dict):
            base["env"] = base["env"] or res.get("deployment.environment") or base["env"]
            base["version"] = base["version"] or res.get("service.version") or base["version"]
            svc_from_res = res.get("service.name")
            if svc_from_res and not base["service"]:
                base["service"] = svc_from_res

    # If still plain text, try to extract a trace id
    if not base["trace_id"]:
        m = HEX32.search(base["raw"])
        if m:
            base["trace_id"] = m.group(0)

    # Derive signature & latency bucket
    base["error_signature"] = derive_signature(base["service"] or svc_label, base["route"], base["msg"] or base["raw"])
    lat_ms = None
    if isinstance(base["attrs"], dict):
        v = base["attrs"].get("latency_ms")
        if isinstance(v, (int, float)):
            lat_ms = int(v)
    base["latency_bucket"] = bucket_latency(lat_ms) if lat_ms is not None else None
    return base


_SIG_PAT = re.compile(r"\b([0-9a-f]{8,}|[A-Z0-9]{6,}|id=[^ ]+|user=[^ ]+|req-[0-9a-z]{6,})", re.I)
def derive_signature(service: str, route: str, msg: str) -> str:
    """Remove high-cardinality tokens to build a stable signature."""
    s = msg.lower()
    s = _SIG_PAT.sub("", s)
    s = re.sub(r"\s+", " ", s).strip()
    key = f"{service}:{route}:{s}" if route else f"{service}:{s}"
    return key[:200]  # cap

def bucket_latency(ms: int) -> str:
    for b in (5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000):
        if ms <= b:
            return f"<={b}ms"
    return ">5s"

# ---------- Loki tail background ----------
async def _tail_loop(query: str):
    """
    Connect to Loki WebSocket tail and fan out normalized records to subscribers.
    """
    # Loki tail is WebSocket-based: ws://host:3100/loki/api/v1/tail?query=...
    ws_url = TAIL_ENDPOINT_HTTP.replace("http://", "ws://").replace("https://", "wss://")
    params = {"query": query, "limit": "1000"}  # limit batches
    qs = "&".join(f"{k}={quote(str(v))}" for k, v in params.items())
    url = f"{ws_url}?{qs}"

    while True:
        try:
            async with websockets.connect(url, ping_interval=20, ping_timeout=20) as ws:
                # Stream frames forever
                async for frame in ws:
                    # frame json looks like: {"streams":[{"stream":{...labels...},"values":[[ts_ns, line], ...]}]}
                    try:
                        payload = json.loads(frame)
                    except Exception:
                        continue

                    streams = payload.get("streams") or []
                    for st in streams:
                        labels = st.get("stream") or {}
                        values = st.get("values") or []
                        for ts_ns, line in values:
                            try:
                                rec = normalize_record(int(ts_ns), labels, line)
                            except Exception:
                                continue
                            # Fan out
                            dead = []
                            for q in list(_subscribers):
                                try:
                                    q.put_nowait(rec)
                                except asyncio.QueueFull:
                                    # drop for that subscriber
                                    pass
                                except Exception:
                                    dead.append(q)
                            for q in dead:
                                _subscribers.discard(q)
        except Exception as e:
            # Backoff and reconnect
            print(f"Tail loop error: {e}, reconnecting in {TAIL_DELAY_ON_ERROR_SEC}s...")
            await asyncio.sleep(TAIL_DELAY_ON_ERROR_SEC)

async def ensure_tail_running(query: str):
    global _tail_task
    async with _get_tail_lock():
        if _tail_task is None or _tail_task.done():
            _tail_task = asyncio.create_task(_tail_loop(query))

# ---------- API ----------
@app.get("/health")
async def health():
    return {"ok": True, "loki": LOKI_URL}

@app.get("/stream/errors")
async def stream_errors(request: Request, q: Optional[str] = None, filter_errors: bool = True):
    """
    Server-Sent Events (SSE) that streams normalized Loki tail entries.
    Query param `q` overrides the default LogQL (e.g., {service="auth", level="ERROR"}).
    Query param `filter_errors` (default: true) filters to ERROR level logs if query is catch-all.
    """
    query = q or TAIL_QUERY_DEFAULT
    await ensure_tail_running(query)

    queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
    _subscribers.add(queue)

    async def gen() -> AsyncIterator[bytes]:
        try:
            # Send an initial comment with the running query
            yield f": tailing {query}\n\n".encode()
            while True:
                # Client disconnected?
                if await request.is_disconnected():
                    break
                try:
                    rec = await asyncio.wait_for(queue.get(), timeout=5.0)
                    # If filtering errors and query is catch-all, only send ERROR level
                    if filter_errors and (query == "{}" or query == '{job=~".+"}'):
                        level = rec.get("level", "").upper()
                        msg_lower = rec.get("msg", "").lower()
                        if "ERROR" not in level and "error" not in msg_lower:
                            continue
                    data = json.dumps(rec, ensure_ascii=False)
                    yield f"data: {data}\n\n".encode()
                except asyncio.TimeoutError:
                    # keep-alive
                    yield b": ping\n\n"
                    continue
        finally:
            _subscribers.discard(queue)

    return StreamingResponse(gen(), media_type="text/event-stream")

@app.get("/query")
async def query_range(query: str, start_ns: Optional[int] = None, end_ns: Optional[int] = None, limit: int = 500):
    """
    Proxy to Loki query_range with sane defaults (last 5m if no start/end given).
    Returns normalized records for convenience.
    """
    now = _ns_now()
    if end_ns is None:
        end_ns = now
    if start_ns is None:
        start_ns = end_ns - 5 * 60 * 1_000_000_000  # last 5m

    params = {
        "query": query,
        "start": str(start_ns),
        "end": str(end_ns),
        "limit": str(limit),
        "direction": "backward",
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.get(QUERY_RANGE_ENDPOINT, params=params)
        if r.status_code != 200:
            raise HTTPException(status_code=r.status_code, detail=r.text)
        payload = r.json()

    # Normalize the result structure: Loki returns {"data":{"result":[{"stream":{labels}, "values":[[ts,line],...]}, ...]}}
    result = []
    data = (payload or {}).get("data") or {}
    for series in data.get("result") or []:
        labels = series.get("stream") or {}
        for ts_ns, line in series.get("values") or []:
            result.append(normalize_record(int(ts_ns), labels, line))
    return JSONResponse(content={"count": len(result), "records": result})
