"""API route handlers."""
import asyncio
import json
from typing import AsyncIterator

from fastapi import Request
from fastapi.responses import JSONResponse, StreamingResponse

from models import RCAEvalInput, RCAEvalRecord
import config
import eval_storage
import incident_processor
import rca
import state
import utils


async def health():
    """Health check endpoint."""
    return {"ok": True, "mcp_stream": config.MCP_STREAM_URL}


async def get_incidents(min_severity: str = "low"):
    """
    Get all incidents above a minimum severity.
    """
    severity_order = {"none": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
    min_level = severity_order.get(min_severity.lower(), 1)

    incidents = state.get_incidents()
    async with state.get_state_lock():
        results = []
        for stats in incidents.values():
            if severity_order.get(stats.severity, 0) >= min_level:
                results.append(stats.to_dict())
        return JSONResponse(content={"count": len(results), "incidents": results})


async def incident_rca(signature: str):
    """
    Build an RCA for a given incident signature using logs + optional LLM.
    """
    incidents = state.get_incidents()
    # Find incident in memory
    async with state.get_state_lock():
        incident = incidents.get(signature)

    if incident is None:
        return JSONResponse(
            status_code=404,
            content={"error": f"incident with signature '{signature}' not found"},
        )

    print(f"incident_rca: Fetching logs for incident {signature}, service={incident.service}, first_seen={incident.first_seen}, last_seen={incident.last_seen}", flush=True)
    logs = await rca.fetch_related_logs(incident, max_records=50)
    print(f"incident_rca: Fetched {len(logs)} logs", flush=True)
    rca_result = await rca.build_rca_result(incident, logs)

    return JSONResponse(
        content={
            "incident": incident.to_dict(),
            "num_logs_used": len(logs),
            "rca": rca_result.model_dump(),
        }
    )


async def rca_eval(signature: str, payload: RCAEvalInput):
    """
    Store human feedback about an RCA: helpfulness + correctness (1–5) + optional notes.
    This lets you later analyze how good your incident explanations are.
    """
    # Validate that signature in payload matches URL path
    if payload.signature != signature:
        return JSONResponse(
            status_code=400,
            content={"error": f"Signature mismatch: URL has '{signature}' but payload has '{payload.signature}'"},
        )
    
    incidents = state.get_incidents()
    # 1) Find current incident
    async with state.get_state_lock():
        incident = incidents.get(signature)

    if incident is None:
        return JSONResponse(
            status_code=404,
            content={"error": f"incident with signature '{signature}' not found"},
        )

    # 2) Recompute RCA once more to snapshot what you evaluate
    logs = await rca.fetch_related_logs(incident, max_records=50)
    rca_result = await rca.build_rca_result(incident, logs)

    # 3) Build evaluation record
    now = utils.now()
    rec = RCAEvalRecord(
        timestamp=now,
        signature=signature,
        severity=incident.severity,
        service=incident.service,
        route=incident.route,
        helpfulness=payload.helpfulness,
        correctness=payload.correctness,
        notes=payload.notes,
        incident_snapshot=incident.to_dict(),
        rca_snapshot=rca_result.model_dump(),
    )

    eval_storage.append_eval_record(rec)

    return JSONResponse(
        content={
            "ok": True,
            "saved_at": now,
            "record": rec.model_dump(),
        }
    )


async def list_rca_evals():
    """
    Return all stored RCA evaluations, plus simple aggregate stats.
    """
    records = eval_storage.read_all_eval_records()
    if not records:
        return JSONResponse(content={
            "count": 0,
            "avg_helpfulness": None,
            "avg_correctness": None,
            "items": []
        })

    avg_help = sum(r.helpfulness for r in records) / len(records)
    avg_corr = sum(r.correctness for r in records) / len(records)

    return JSONResponse(
        content={
            "count": len(records),
            "avg_helpfulness": avg_help,
            "avg_correctness": avg_corr,
            "items": [r.model_dump() for r in records],
        }
    )


async def incidents_live(request: Request):
    """
    Server-Sent Events stream of incident updates (severity != "none").
    """
    await incident_processor.ensure_sse_running()

    queue: asyncio.Queue = asyncio.Queue(maxsize=100)
    async with state.get_live_lock():
        state.get_live_subscribers().add(queue)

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
            async with state.get_live_lock():
                state.get_live_subscribers().discard(queue)

    return StreamingResponse(gen(), media_type="text/event-stream")

