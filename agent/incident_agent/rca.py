"""RCA (Root Cause Analysis) related functions."""
import json
from typing import Dict, List, Optional, Any

import httpx

import config
from models import IncidentStats, RCAResult
import utils


async def fetch_related_logs(incident: IncidentStats, max_records: int = 30) -> List[Dict[str, Any]]:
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
                r = await client.get(config.MCP_QUERY_URL, params=params)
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
    """Call OpenAI API for chat completion."""
    if not config.OPENAI_API_KEY:
        return None

    try:
        async with httpx.AsyncClient(timeout=40.0) as client:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {config.OPENAI_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": config.LLM_MODEL,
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


async def build_rca_result(incident: IncidentStats, logs: List[Dict[str, Any]]) -> RCAResult:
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

