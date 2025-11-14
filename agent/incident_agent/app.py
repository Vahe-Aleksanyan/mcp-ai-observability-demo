import asyncio
import json
import os
import time
from collections import deque
from dataclasses import dataclass
from typing import Deque, Dict, List, Optional, AsyncIterator, Set, Any, Tuple

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

# URL of MCP Tool SSE stream
MCP_STREAM_URL = os.getenv(
    "MCP_STREAM_URL",
    "http://mcp_tool:8080/stream/errors"
)

# Incident thresholds (very simple heuristic)
WINDOW_1M_SEC = 60
WINDOW_5M_SEC = 300

THRESH_LOW = 1       # at least once in last 5m
THRESH_MEDIUM = 5    # >= 5 in last 5m
THRESH_HIGH = 15     # >= 15 in last 5m
THRESH_CRITICAL = 40 # >= 40 in last 5m

app = FastAPI(title="Incident Agent — heuristic incident candidates")

@dataclass
class IncidentStats:
    signature: str
    service: str
    route: str
    level: str

    # sliding window of timestamps (seconds) for this error signature
    events: Deque[float]
    # last known metadata / example
    last_msg: str
    last_trace_id: str
    env: str
    version: str

    # derived fields
    count_1m: int = 0
    count_5m: int = 0
    severity: str = "none"
    score: float = 0.0
    first_seen: float = 0.0
    last_seen: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict, handling Deque serialization."""
        d = {
            "signature": self.signature,
            "service": self.service,
            "route": self.route,
            "level": self.level,
            "last_msg": self.last_msg,
            "last_trace_id": self.last_trace_id,
            "env": self.env,
            "version": self.version,
            "count_1m": self.count_1m,
            "count_5m": self.count_5m,
            "severity": self.severity,
            "score": self.score,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "event_count": len(self.events),
        }
        return d


# Global in-memory state
_incidents: Dict[str, IncidentStats] = {}
_state_lock: Optional[asyncio.Lock] = None

# Subscribers for /incidents/live
_live_subscribers: Set[asyncio.Queue] = set()
_live_lock: Optional[asyncio.Lock] = None
_sse_task: Optional[asyncio.Task] = None

def _get_state_lock():
    """Lazy initialization of lock."""
    global _state_lock
    if _state_lock is None:
        _state_lock = asyncio.Lock()
    return _state_lock

def _get_live_lock():
    """Lazy initialization of lock."""
    global _live_lock
    if _live_lock is None:
        _live_lock = asyncio.Lock()
    return _live_lock


def _now() -> float:
    return time.time()


def _compute_severity(level: str, count_1m: int, count_5m: int) -> Tuple[str, float]:
    """
    Very simple scoring:
      - base on counts over 1m and 5m
      - boost if level is ERROR
    """
    base = count_5m

    if level.upper() == "ERROR":
        base *= 1.5
    elif level.upper() == "WARN":
        base *= 1.2

    if count_5m >= THRESH_CRITICAL or base >= THRESH_CRITICAL:
        return "critical", base
    if count_5m >= THRESH_HIGH or base >= THRESH_HIGH:
        return "high", base
    if count_5m >= THRESH_MEDIUM or base >= THRESH_MEDIUM:
        return "medium", base
    if count_5m >= THRESH_LOW:
        return "low", base
    return "none", base


async def _update_incident(rec: Dict[str, Any]) -> Optional[IncidentStats]:
    """
    Update state for one normalized record from MCP Tool.
    rec is the output of normalize_record(...) from the MCP stream.
    """
    now = _now()
    sig = rec.get("error_signature") or "<unknown>"
    service = rec.get("service") or rec.get("service_label") or ""
    route = rec.get("route") or ""
    level = rec.get("level") or ""
    msg = rec.get("msg") or rec.get("raw") or ""
    trace_id = rec.get("trace_id") or ""
    env = rec.get("env") or ""
    version = rec.get("version") or ""

    async with _get_state_lock():
        stats = _incidents.get(sig)
        if stats is None:
            stats = IncidentStats(
                signature=sig,
                service=service,
                route=route,
                level=level,
                events=deque(),
                last_msg=msg,
                last_trace_id=trace_id,
                env=env,
                version=version,
                first_seen=now,
                last_seen=now,
            )
            _incidents[sig] = stats

        # push event time
        stats.events.append(now)
        stats.last_msg = msg
        stats.last_trace_id = trace_id
        stats.service = service or stats.service
        stats.route = route or stats.route
        stats.level = level or stats.level
        stats.env = env or stats.env
        stats.version = version or stats.version
        stats.last_seen = now

        # Prune old events (outside 5m window)
        cutoff = now - WINDOW_5M_SEC
        while stats.events and stats.events[0] < cutoff:
            stats.events.popleft()

        # Count events in windows
        stats.count_5m = len(stats.events)
        cutoff_1m = now - WINDOW_1M_SEC
        stats.count_1m = sum(1 for ts in stats.events if ts >= cutoff_1m)

        # Compute severity
        severity, score = _compute_severity(stats.level, stats.count_1m, stats.count_5m)
        stats.severity = severity
        stats.score = score

        return stats


async def _sse_consumer_loop():
    """
    Connect to MCP Tool SSE stream and process normalized records.
    """
    while True:
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                async with client.stream("GET", MCP_STREAM_URL) as response:
                    if response.status_code != 200:
                        print(f"MCP stream returned {response.status_code}, retrying...")
                        await asyncio.sleep(5.0)
                        continue

                    async for line in response.aiter_lines():
                        if not line or line.startswith(":"):
                            continue  # skip comments/pings
                        if line.startswith("data: "):
                            data_str = line[6:]  # strip "data: "
                            try:
                                rec = json.loads(data_str)
                                updated = await _update_incident(rec)
                                if updated and updated.severity != "none":
                                    # Fan out to live subscribers
                                    async with _get_live_lock():
                                        dead = []
                                        for q in list(_live_subscribers):
                                            try:
                                                q.put_nowait(updated.to_dict())
                                            except asyncio.QueueFull:
                                                pass
                                            except Exception:
                                                dead.append(q)
                                        for q in dead:
                                            _live_subscribers.discard(q)
                            except json.JSONDecodeError:
                                continue
                            except Exception as e:
                                print(f"Error processing record: {e}")
                                continue
        except Exception as e:
            print(f"SSE consumer error: {e}, retrying in 5s...")
            await asyncio.sleep(5.0)


async def ensure_sse_running():
    """Ensure the SSE consumer task is running."""
    global _sse_task
    async with _get_live_lock():
        if _sse_task is None or _sse_task.done():
            _sse_task = asyncio.create_task(_sse_consumer_loop())


# ---------- API ----------
@app.on_event("startup")
async def startup():
    """Start the SSE consumer on app startup."""
    await ensure_sse_running()


@app.get("/health")
async def health():
    return {"ok": True, "mcp_stream": MCP_STREAM_URL}


@app.get("/incidents")
async def get_incidents(min_severity: str = "low"):
    """
    Get all incidents above a minimum severity.
    """
    severity_order = {"none": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
    min_level = severity_order.get(min_severity.lower(), 1)

    async with _get_state_lock():
        results = []
        for stats in _incidents.values():
            if severity_order.get(stats.severity, 0) >= min_level:
                results.append(stats.to_dict())
        return JSONResponse(content={"count": len(results), "incidents": results})


@app.get("/incidents/live")
async def incidents_live(request: Request):
    """
    Server-Sent Events stream of incident updates (severity != "none").
    """
    await ensure_sse_running()

    queue: asyncio.Queue = asyncio.Queue(maxsize=100)
    async with _get_live_lock():
        _live_subscribers.add(queue)

    async def gen() -> AsyncIterator[bytes]:
        try:
            yield b": connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    incident = await asyncio.wait_for(queue.get(), timeout=5.0)
                    data = json.dumps(incident, ensure_ascii=False)
                    yield f"data: {data}\n\n".encode()
                except asyncio.TimeoutError:
                    yield b": ping\n\n"
                    continue
        finally:
            async with _get_live_lock():
                _live_subscribers.discard(queue)

    return StreamingResponse(gen(), media_type="text/event-stream")
