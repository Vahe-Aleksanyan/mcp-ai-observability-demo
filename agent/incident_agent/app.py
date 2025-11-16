from __future__ import annotations

import asyncio
import json
import os
import time
from collections import defaultdict, deque
from dataclasses import dataclass, asdict
from typing import Deque, Dict, List, Optional, AsyncIterator, Set, Any, Tuple

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, field_validator

# URLS
MCP_STREAM_URL = os.getenv(
    "MCP_STREAM_URL",
    "http://mcp_tool:8080/stream/errors?q={level=\"ERROR\"}"
)
MCP_QUERY_URL = os.getenv(
    "MCP_QUERY_URL",
    "http://mcp_tool:8080/query"
)

# LLM config (OpenAI via raw HTTP; optional)
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")

# Incident thresholds (very simple heuristic)
WINDOW_1M_SEC = 60
WINDOW_5M_SEC = 300

THRESH_LOW = 1       # at least once in last 5m
THRESH_MEDIUM = 5    # >= 5 in last 5m
THRESH_HIGH = 15     # >= 15 in last 5m
THRESH_CRITICAL = 40 # >= 40 in last 5m

app = FastAPI(title="Incident Agent — heuristic incident candidates")

EVAL_FILE_PATH = os.getenv("RCA_EVAL_FILE", "/data/rca_evals.jsonl")


def _append_eval_record(rec: RCAEvalRecord) -> None:
    """Append an evaluation record to the JSONL file."""
    try:
        os.makedirs(os.path.dirname(EVAL_FILE_PATH), exist_ok=True)
        with open(EVAL_FILE_PATH, "a", encoding="utf-8") as f:
            # Use json.dumps to ensure proper encoding handling
            f.write(json.dumps(rec.model_dump(), ensure_ascii=False) + "\n")
    except Exception as e:
        print(f"Error writing eval record: {e}", flush=True)
        raise


def _read_all_eval_records() -> List[RCAEvalRecord]:
    """Read all evaluation records from the JSONL file."""
    records: List[RCAEvalRecord] = []
    if not os.path.exists(EVAL_FILE_PATH):
        return records
    try:
        with open(EVAL_FILE_PATH, "r", encoding="utf-8") as f:
            for line_num, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    records.append(RCAEvalRecord(**obj))
                except json.JSONDecodeError as e:
                    print(f"Error parsing eval record at line {line_num}: {e}", flush=True)
                    continue
                except Exception as e:
                    print(f"Error processing eval record at line {line_num}: {e}", flush=True)
                    continue
    except Exception as e:
        print(f"Error reading eval records file: {e}", flush=True)
    return records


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

class RCAResult(BaseModel):
    root_cause: str
    impact: str
    suggested_checks: List[str]
    remediation_steps: List[str]
    confidence: float
    raw_explanation: str


class RCAEvalInput(BaseModel):
    signature: str
    rca_id: Optional[str] = None  # reserved for future use
    helpfulness: int  # 1–5
    correctness: int  # 1–5
    notes: Optional[str] = None
    
    @field_validator('helpfulness', 'correctness')
    @classmethod
    def validate_rating(cls, v: int) -> int:
        """Validate helpfulness and correctness are in range 1-5."""
        if v < 1 or v > 5:
            raise ValueError("Rating must be between 1 and 5")
        return v


class RCAEvalRecord(BaseModel):
    timestamp: float
    signature: str
    severity: str
    service: str
    route: str
    helpfulness: int
    correctness: int
    notes: Optional[str]
    incident_snapshot: Dict[str, Any]
    rca_snapshot: Dict[str, Any]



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


async def fetch_related_logs(incident: "IncidentStats", max_records: int = 30) -> List[Dict[str, Any]]:
    """
    Ask MCP Tool for logs around this incident's time window and service,
    then filter by error_signature.
    """
    if not incident.service:
        return []

    start_ns = int(incident.first_seen * 1e9)
    # small padding after last_seen
    end_ns = int((incident.last_seen + 5) * 1e9)

    # Try multiple query formats - Loki uses "job" label which may be "mcp-demo/{service}"
    # The normalize_record function extracts "service" from "mcp-demo/auth" -> "auth"
    # But when querying Loki, we need to use the actual job label format
    # Try exact match first since we know that works
    queries_to_try = [
        f'{{job="mcp-demo/{incident.service}", level="ERROR"}}',  # exact job label match (most reliable)
        f'{{job=~".*{incident.service}.*", level="ERROR"}}',       # job label with regex (fallback)
        f'{{service="{incident.service}", level="ERROR"}}',         # service label exact match (if it exists)
        f'{{job=~".*{incident.service}.*"}}',                      # job label without level filter
    ]

    records = []
    for query in queries_to_try:
        params = {
            "query": query,
            "start_ns": start_ns,
            "end_ns": end_ns,
            "limit": max_records * 3,  # fetch a bit more, then filter
        }

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                r = await client.get(MCP_QUERY_URL, params=params)
                r.raise_for_status()
                data = r.json()
                fetched = data.get("records") or []
                # Log the attempt (using print with flush for docker logs)
                print(f"fetch_related_logs: Query '{query}' returned {len(fetched)} records", flush=True)
                if fetched:
                    records.extend(fetched)
                    print(f"fetch_related_logs: Successfully found {len(fetched)} records with query: {query}", flush=True)
                    break  # Success, no need to try other queries
        except httpx.HTTPStatusError as e:
            print(f"HTTP error fetching logs with query '{query}': {e.response.status_code} - {e.response.text}")
            continue  # Try next query
        except httpx.RequestError as e:
            print(f"Request error fetching logs with query '{query}': {e}")
            continue  # Try next query
        except Exception as e:
            print(f"Unexpected error fetching logs with query '{query}': {e}")
            continue  # Try next query

    if not records:
        print(f"fetch_related_logs: No records found for service '{incident.service}' with any query format")
        return []

    # Filter by same error_signature and cap
    filtered = [rec for rec in records if rec.get("error_signature") == incident.signature]
    
    if not filtered:
        # If no exact signature match, return all ERROR logs from this service (less strict)
        filtered = [rec for rec in records if rec.get("level", "").upper() == "ERROR"]
        print(f"fetch_related_logs: No exact signature match, returning {len(filtered)} ERROR logs for service")
    
    return filtered[:max_records]



async def call_openai_chat(messages: List[Dict[str, str]]) -> Optional[str]:
    if not OPENAI_API_KEY:
        return None

    try:
        async with httpx.AsyncClient(timeout=40.0) as client:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {OPENAI_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": LLM_MODEL,
                    "messages": messages,
                    "temperature": 0.2,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"]
    except httpx.HTTPStatusError as e:
        print(f"OpenAI API HTTP error: {e.response.status_code} - {e.response.text}")
        return None
    except httpx.RequestError as e:
        print(f"OpenAI API request error: {e}")
        return None
    except (KeyError, IndexError) as e:
        print(f"OpenAI API response format error: {e}")
        return None
    except Exception as e:
        print(f"Unexpected error calling OpenAI: {e}")
        return None


async def build_rca_result(incident: "IncidentStats", logs: List[Dict[str, Any]]) -> RCAResult:
    """
    Use LLM if available to generate RCA JSON.
    If no API key or parsing fails, fall back to a heuristic explanation.
    """
    # Heuristic default
    def heuristic() -> RCAResult:
        return RCAResult(
            root_cause=f"Heuristic guess: recurring {incident.level} errors for {incident.service}{incident.route or ''} with signature '{incident.signature}'. Likely a bug or dependency issue in that path.",
            impact=(
                f"Affects requests hitting {incident.service}{incident.route or ''}. "
                f"About {incident.count_5m} errors in last 5 minutes."
            ),
            suggested_checks=[
                "Inspect recent deploys to this service",
                "Check dependency status (DB, cache, external APIs)",
                "Correlate with traces in Tempo using trace_id from the logs",
            ],
            remediation_steps=[
                "Roll back recent changes if applicable",
                "Add extra logging around the failing path",
                "Add temporary guardrails or retries to reduce impact",
            ],
            confidence=0.4,
            raw_explanation="Heuristic fallback; no LLM API key or LLM call failed.",
        )

    # Try LLM if key is set
    summary_incident = {
        "signature": incident.signature,
        "service": incident.service,
        "route": incident.route,
        "level": incident.level,
        "env": incident.env,
        "version": incident.version,
        "count_1m": incident.count_1m,
        "count_5m": incident.count_5m,
        "severity": incident.severity,
        "first_seen": incident.first_seen,
        "last_seen": incident.last_seen,
    }

    # Prepare a compact log slice for the prompt
    log_snippets = []
    for rec in logs[:20]:
        log_snippets.append({
            "ts_ns": rec.get("ts_ns"),
            "level": rec.get("level"),
            "service": rec.get("service"),
            "route": rec.get("route"),
            "trace_id": rec.get("trace_id"),
            "msg": rec.get("msg"),
            "attrs": rec.get("attrs"),
        })

    system_prompt = (
        "You are an SRE assistant. You are given an incident summary and related error logs from "
        "a microservices system. Your job is to propose a likely root cause, impact, checks, "
        "and remediation steps.\n"
        "Respond ONLY with a valid JSON object with keys:\n"
        '{ "root_cause": str, "impact": str, "suggested_checks": [str], "remediation_steps": [str], "confidence": float }\n'
        "Do not include any extra keys, commentary, or markdown."
    )

    user_payload = {
        "incident": summary_incident,
        "logs": log_snippets,
    }

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
    ]

    raw = await call_openai_chat(messages)
    if not raw:
        return heuristic()

    # Parse JSON - handle markdown code blocks if present
    try:
        # Strip markdown code blocks if present (```json ... ``` or ``` ... ```)
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            # Find the first newline after ```
            start_idx = cleaned.find("\n")
            if start_idx != -1:
                cleaned = cleaned[start_idx + 1:]
            # Remove trailing ```
            if cleaned.endswith("```"):
                cleaned = cleaned[:-3]
            cleaned = cleaned.strip()
        
        parsed = json.loads(cleaned)
        return RCAResult(
            root_cause=str(parsed.get("root_cause", "")),
            impact=str(parsed.get("impact", "")),
            suggested_checks=list(parsed.get("suggested_checks", [])),
            remediation_steps=list(parsed.get("remediation_steps", [])),
            confidence=float(parsed.get("confidence", 0.5)),
            raw_explanation=raw,
        )
    except json.JSONDecodeError as e:
        print(f"Failed to parse LLM JSON response: {e}")
        print(f"Raw response: {raw[:500]}...")  # Log first 500 chars for debugging
        # LLM responded but not parseable JSON
        return heuristic()
    except Exception as e:
        print(f"Unexpected error parsing LLM response: {e}")
        return heuristic()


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



@app.post("/incidents/{signature}/rca")
async def incident_rca(signature: str):
    """
    Build an RCA for a given incident signature using logs + optional LLM.
    """
    # Find incident in memory
    async with _get_state_lock():
        incident = _incidents.get(signature)

    if incident is None:
        return JSONResponse(
            status_code=404,
            content={"error": f"incident with signature '{signature}' not found"},
        )

    print(f"incident_rca: Fetching logs for incident {signature}, service={incident.service}, first_seen={incident.first_seen}, last_seen={incident.last_seen}", flush=True)
    logs = await fetch_related_logs(incident, max_records=50)
    print(f"incident_rca: Fetched {len(logs)} logs", flush=True)
    rca = await build_rca_result(incident, logs)

    return JSONResponse(
        content={
            "incident": incident.to_dict(),
            "num_logs_used": len(logs),
            "rca": rca.model_dump(),
        }
    )


@app.post("/incidents/{signature}/rca_eval")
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
    
    # 1) Find current incident
    async with _get_state_lock():
        incident = _incidents.get(signature)

    if incident is None:
        return JSONResponse(
            status_code=404,
            content={"error": f"incident with signature '{signature}' not found"},
        )

    # 2) Recompute RCA once more to snapshot what you evaluate
    logs = await fetch_related_logs(incident, max_records=50)
    rca = await build_rca_result(incident, logs)

    # 3) Build evaluation record
    now = _now()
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
        rca_snapshot=rca.model_dump(),
    )

    _append_eval_record(rec)

    return JSONResponse(
        content={
            "ok": True,
            "saved_at": now,
            "record": rec.model_dump(),
        }
    )



@app.get("/eval/rca")
async def list_rca_evals():
    """
    Return all stored RCA evaluations, plus simple aggregate stats.
    """
    records = _read_all_eval_records()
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
