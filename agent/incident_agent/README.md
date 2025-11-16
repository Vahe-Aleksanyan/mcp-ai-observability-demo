# Incident Agent Service

## What is the Incident Agent?

The Incident Agent is an intelligent monitoring service that automatically detects, analyzes, and helps you understand errors happening in your microservices system. It:

- **Detects incidents** by monitoring error logs in real-time
- **Analyzes root causes** using AI (LLM) to explain what's going wrong
- **Tracks severity** based on error frequency and type
- **Provides actionable insights** with suggested checks and remediation steps
- **Lets you evaluate** how helpful the analysis is for continuous improvement

## How It Works

1. **Streams error logs** from your services via the MCP Tool
2. **Groups errors** by signature (service + route + error pattern)
3. **Calculates severity** based on error frequency (low → medium → high → critical)
4. **Generates RCA** (Root Cause Analysis) when requested, using:
   - Related error logs from the time window
   - AI-powered analysis (if OpenAI API key is configured)
   - Fallback to heuristic analysis if AI is unavailable

## Quick Start

### Check Service Health

```bash
curl http://localhost:8090/health
```

Expected response:
```json
{
  "ok": true,
  "mcp_stream": "http://mcp_tool:8080/stream/errors"
}
```

### View All Detected Incidents

```bash
# Get all incidents (low severity and above)
curl http://localhost:8090/incidents

# Get only high/critical incidents
curl "http://localhost:8090/incidents?min_severity=high"
```

Example response:
```json
{
  "count": 3,
  "incidents": [
    {
      "signature": "auth:login",
      "service": "auth",
      "severity": "critical",
      "count_5m": 52,
      "last_msg": "login failed",
      "first_seen": 1763280232.40986,
      "last_seen": 1763280267.462427
    }
  ]
}
```

### Get Root Cause Analysis (RCA)

Request an AI-powered analysis of what's causing an incident:

```bash
# Replace "auth:login" with an actual signature from your incidents
curl -X POST "http://localhost:8090/incidents/auth:login/rca" | jq
```

Example response:
```json
{
  "incident": {
    "signature": "auth:login",
    "service": "auth",
    "severity": "critical",
    "count_5m": 52
  },
  "num_logs_used": 12,
  "rca": {
    "root_cause": "Increased error rate in the authentication service...",
    "impact": "Users are unable to log in...",
    "suggested_checks": [
      "Review recent deployment logs...",
      "Check configuration settings..."
    ],
    "remediation_steps": [
      "Rollback to previous stable version...",
      "Fix configuration issues..."
    ],
    "confidence": 0.85
  }
}
```

### Submit Feedback on RCA Quality

Help improve the system by rating how helpful the RCA was:

```bash
curl -X POST "http://localhost:8090/incidents/auth:login/rca_eval" \
  -H "Content-Type: application/json" \
  -d '{
    "signature": "auth:login",
    "helpfulness": 4,
    "correctness": 5,
    "notes": "Very helpful analysis, identified the exact issue"
  }'
```

**Rating scale:** 1-5 for both `helpfulness` and `correctness`

### View All Evaluations

See how well the RCA system is performing:

```bash
curl http://localhost:8090/eval/rca | jq
```

Example response:
```json
{
  "count": 5,
  "avg_helpfulness": 4.2,
  "avg_correctness": 4.6,
  "items": [...]
}
```

### Stream Live Incident Updates

Get real-time updates when new incidents are detected:

```bash
curl http://localhost:8090/incidents/live
```

This returns a Server-Sent Events (SSE) stream that continuously sends incident updates as they happen.

## Common Use Cases

### 1. Check What's Broken Right Now

```bash
# Get critical incidents
curl "http://localhost:8090/incidents?min_severity=critical" | jq '.incidents[] | {
  service: .service,
  severity: .severity,
  errors: .count_5m,
  message: .last_msg
}'
```

### 2. Get Detailed Analysis of a Specific Issue

```bash
# 1. Get incident signature
SIG=$(curl -s http://localhost:8090/incidents | jq -r '.incidents[0].signature')

# 2. Get RCA
curl -s -X POST "http://localhost:8090/incidents/$SIG/rca" | jq '{
  root_cause: .rca.root_cause,
  impact: .rca.impact,
  confidence: .rca.confidence
}'
```

### 3. Monitor System Health Over Time

```bash
# Watch for new incidents (in a loop)
while true; do
  echo "=== $(date) ==="
  curl -s http://localhost:8090/incidents | jq '.count'
  sleep 30
done
```

## API Endpoints Summary

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/health` | Service health check |
| `GET` | `/incidents` | List all incidents (optional `?min_severity=high`) |
| `POST` | `/incidents/{signature}/rca` | Get root cause analysis for an incident |
| `POST` | `/incidents/{signature}/rca_eval` | Submit feedback on RCA quality |
| `GET` | `/eval/rca` | View all RCA evaluations and stats |
| `GET` | `/incidents/live` | SSE stream of live incident updates |

## Configuration

The service can be configured via environment variables:

- `MCP_STREAM_URL` - URL of the MCP Tool SSE stream (default: `http://mcp_tool:8080/stream/errors`)
- `MCP_QUERY_URL` - URL of the MCP Tool query endpoint (default: `http://mcp_tool:8080/query`)
- `OPENAI_API_KEY` - OpenAI API key for LLM-powered RCA (optional)
- `LLM_MODEL` - LLM model to use (default: `gpt-4o-mini`)
- `RCA_EVAL_FILE` - Path to store evaluation records (default: `/data/rca_evals.jsonl`)

## How Severity is Calculated

The service automatically assigns severity levels based on error frequency:

- **none** - No errors or below threshold
- **low** - 1+ errors in last 5 minutes
- **medium** - 5+ errors in last 5 minutes
- **high** - 15+ errors in last 5 minutes
- **critical** - 40+ errors in last 5 minutes

ERROR level logs get a 1.5x multiplier, WARN logs get 1.2x.

## Tips

- **Wait 1-2 minutes** after starting services for incidents to be detected
- **Use `jq`** for pretty-printing JSON responses: `curl ... | jq`
- **Check logs** if something doesn't work: `docker-compose logs incident_agent`
- **RCA quality improves** with more evaluations - submit feedback regularly!

## Example Workflow

```bash
# 1. Check if service is running
curl http://localhost:8090/health

# 2. Wait a bit, then check for incidents
sleep 60
curl http://localhost:8090/incidents | jq '.count'

# 3. Get detailed analysis of first incident
SIG=$(curl -s http://localhost:8090/incidents | jq -r '.incidents[0].signature')
curl -s -X POST "http://localhost:8090/incidents/$SIG/rca" | jq '.rca.root_cause'

# 4. Submit feedback
curl -s -X POST "http://localhost:8090/incidents/$SIG/rca_eval" \
  -H "Content-Type: application/json" \
  -d "{\"signature\": \"$SIG\", \"helpfulness\": 5, \"correctness\": 5}"

# 5. Check evaluation stats
curl http://localhost:8090/eval/rca | jq '{count, avg_helpfulness, avg_correctness}'
```

---

**Note:** This service requires the MCP Tool service to be running and connected to Loki for log streaming.

