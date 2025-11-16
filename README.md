# MCP Agent Demo: AI-Powered Incident Analysis

## Purpose

This project demonstrates how to build an **AI-powered incident analysis system** using the **Model Context Protocol (MCP)** to automatically detect, analyze, and explain errors in microservices systems.

## The Problem

When errors occur in production:
- **Manual analysis is slow** - Engineers spend hours digging through logs
- **Context is scattered** - Logs, traces, and metrics are in different tools
- **Root cause is unclear** - Hard to correlate errors across services
- **Response time matters** - Every minute of downtime costs money

## The Solution

This demo shows how **MCP (Model Context Protocol)** enables AI agents to:
1. **Automatically detect incidents** by monitoring error logs in real-time
2. **Fetch relevant context** by querying logs, traces, and metrics
3. **Generate intelligent RCA** (Root Cause Analysis) using LLMs
4. **Provide actionable insights** with suggested checks and remediation steps

## Why MCP Matters

**Model Context Protocol (MCP)** provides a standardized way for AI agents to access and interact with observability data:

- **Unified Interface** - MCP Tool abstracts away the complexity of querying Loki, Prometheus, Tempo
- **Real-time Streaming** - SSE streams for live error monitoring
- **Structured Data** - Normalized log records that AI can easily understand
- **Agent-Friendly** - Simple HTTP endpoints instead of complex observability APIs

Without MCP, AI agents would need to:
- Understand different query languages (LogQL, PromQL, etc.)
- Handle different data formats from each observability tool
- Manage connections and streaming protocols

**MCP makes observability data accessible to AI agents**, enabling intelligent automation.

## Architecture

```
Microservices (auth, billing, inventory)
    ↓
OpenTelemetry Collector
    ↓
    ├─→ Loki (logs)
    ├─→ Tempo (traces)
    └─→ Prometheus (metrics)
    
MCP Tool (MCP Protocol Layer)
    ├─→ Queries Loki for logs
    └─→ Normalizes data for AI consumption
    
Incident Agent (AI Agent)
    ├─→ Streams errors via MCP
    ├─→ Detects incidents automatically
    ├─→ Fetches context via MCP queries
    └─→ Generates RCA using LLM
```

## Quick Start

### Prerequisites

- Docker and Docker Compose
- (Optional) OpenAI API key for LLM-powered RCA

### Run the System

```bash
# Start all services
docker-compose up -d

# Wait for services to initialize (30-60 seconds)
# Then check incident agent
curl http://localhost:8090/health

# View detected incidents
curl http://localhost:8090/incidents

# Get AI-powered RCA for an incident
curl -X POST "http://localhost:8090/incidents/{signature}/rca"
```

### Access Dashboards

- **Grafana:** http://localhost:3000 (admin/admin)
- **Prometheus:** http://localhost:9090
- **Incident Agent API:** http://localhost:8090

### With LLM (Optional)

To enable AI-powered RCA analysis:

```bash
export OPENAI_API_KEY="your-api-key"
export LLM_MODEL="gpt-4o-mini"  # optional, defaults to gpt-4o-mini

docker-compose up -d
```

## Project Structure

- **`services/`** - Demo microservices (auth, billing, inventory)
- **`observability/`** - Observability stack config (Loki, Prometheus, Tempo, Grafana)
- **`agent/mcp_tool/`** - MCP protocol layer (queries observability data)
- **`agent/incident_agent/`** - AI agent (detects incidents, generates RCA)
- **`tools/traffic_gen/`** - Traffic generator for testing

## Learn More

- **Incident Agent:** See `agent/incident_agent/README.md` for detailed API docs
- **Observability Stack:** See `observability/README.md` for stack details
- **Services:** See `services/README.md` for service documentation

---

**This is a demo project** showcasing MCP's power in building AI-powered observability tools.

