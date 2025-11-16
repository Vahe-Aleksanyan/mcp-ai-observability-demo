"""Incident processing logic and SSE consumer."""
import asyncio
import json
from collections import deque
from typing import Dict, List, Optional, Any

import httpx

import config
from models import IncidentStats
import state
import utils


async def update_incident(rec: Dict[str, Any]) -> Optional[IncidentStats]:
    """
    Update state for one normalized record from MCP Tool.
    rec is the output of normalize_record(...) from the MCP stream.
    """
    now = utils.now()
    sig = rec.get("error_signature") or "<unknown>"
    service = rec.get("service") or rec.get("service_label") or ""
    route = rec.get("route") or ""
    level = rec.get("level") or ""
    msg = rec.get("msg") or rec.get("raw") or ""
    trace_id = rec.get("trace_id") or ""
    env = rec.get("env") or ""
    version = rec.get("version") or ""

    incidents = state.get_incidents()
    async with state.get_state_lock():
        stats = incidents.get(sig)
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
            incidents[sig] = stats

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
        cutoff = now - config.WINDOW_5M_SEC
        while stats.events and stats.events[0] < cutoff:
            stats.events.popleft()

        # Count events in windows
        stats.count_5m = len(stats.events)
        cutoff_1m = now - config.WINDOW_1M_SEC
        stats.count_1m = sum(1 for ts in stats.events if ts >= cutoff_1m)

        # Compute severity
        severity, score = utils.compute_severity(stats.level, stats.count_1m, stats.count_5m)
        stats.severity = severity
        stats.score = score

        return stats


async def sse_consumer_loop():
    """
    Connect to MCP Tool SSE stream and process normalized records.
    """
    while True:
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                async with client.stream("GET", config.MCP_STREAM_URL) as response:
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
                                updated = await update_incident(rec)
                                if updated and updated.severity != "none":
                                    # Fan out to live subscribers
                                    async with state.get_live_lock():
                                        dead = []
                                        subscribers = state.get_live_subscribers()
                                        for q in list(subscribers):
                                            try:
                                                q.put_nowait(updated.to_dict())
                                            except asyncio.QueueFull:
                                                pass
                                            except Exception:
                                                dead.append(q)
                                        for q in dead:
                                            subscribers.discard(q)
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
    async with state.get_live_lock():
        task = state.get_sse_task()
        if task is None or task.done():
            state.set_sse_task(asyncio.create_task(sse_consumer_loop()))

