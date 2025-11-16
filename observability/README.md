# Observability Stack

This folder contains the configuration for the observability stack that monitors your microservices system.

## What's Included

The observability stack consists of four main components:

### 1. **Loki** - Log Aggregation
- **What it does:** Collects and stores logs from all services
- **Port:** `3100`
- **Config:** `loki-local-config.yaml`
- **Used by:** MCP Tool to query logs, Incident Agent for RCA analysis

### 2. **Prometheus** - Metrics Collection
- **What it does:** Collects metrics (CPU, memory, request counts, etc.) from services
- **Port:** `9090`
- **Config:** `prometheus.yml`
- **Scrapes:** `/metrics` endpoints from auth, billing, and inventory services

### 3. **Tempo** - Distributed Tracing
- **What it does:** Stores distributed traces showing how requests flow through services
- **Port:** `3200`
- **Config:** `tempo.yaml`
- **Receives:** Traces via OpenTelemetry protocol (OTLP)

### 4. **OpenTelemetry Collector** - Telemetry Router
- **What it does:** Receives logs and traces from services and routes them to Loki and Tempo
- **Ports:** `4317` (gRPC), `4318` (HTTP)
- **Config:** `otel-collector-config.yaml`
- **Receives from:** All microservices (auth, billing, inventory)

### 5. **Grafana** - Visualization Dashboard
- **What it does:** Provides web UI to view logs, metrics, and traces
- **Port:** `3000`
- **Login:** `admin` / `admin`
- **Config:** `grafana/provisioning/` (auto-configures datasources and dashboards)

## How It Works

```
Services (auth, billing, inventory)
    ↓
OpenTelemetry Collector (receives logs & traces)
    ↓
    ├─→ Loki (stores logs)
    └─→ Tempo (stores traces)
    
Prometheus (scrapes /metrics endpoints)
    ↓
    └─→ Stores metrics

Grafana (visualizes everything)
    ├─→ Queries Loki for logs
    ├─→ Queries Prometheus for metrics
    └─→ Queries Tempo for traces
```

## Quick Access

Once services are running:

- **Grafana Dashboard:** http://localhost:3000
  - Username: `admin`
  - Password: `admin`

- **Prometheus UI:** http://localhost:9090
  - Query metrics, view targets, check service health

- **Loki API:** http://localhost:3100
  - Used by MCP Tool for log queries

- **Tempo UI:** http://localhost:3200
  - View traces and search by trace ID

## Configuration Files

| File | Purpose |
|------|---------|
| `loki-local-config.yaml` | Loki log storage configuration |
| `prometheus.yml` | Prometheus scraping targets and settings |
| `tempo.yaml` | Tempo trace storage configuration |
| `otel-collector-config.yaml` | OTel collector routing (logs → Loki, traces → Tempo) |
| `grafana/provisioning/` | Auto-configured datasources and dashboards |

## What Gets Collected

### Logs (via Loki)
- All application logs from services
- Error messages, warnings, info logs
- Structured JSON logs with service labels

### Metrics (via Prometheus)
- Request counts per service
- Latency metrics
- Error rates
- Custom metrics from services

### Traces (via Tempo)
- Distributed traces showing request flow
- Service-to-service calls
- Trace IDs for correlation

## Example: Viewing Data

### In Grafana
1. Open http://localhost:3000
2. Login with `admin`/`admin`
3. Go to **Explore** to query:
   - **Loki:** Log queries like `{service="auth"}`
   - **Prometheus:** Metric queries like `rate(http_requests_total[5m])`
   - **Tempo:** Search traces by trace ID

### Via API
```bash
# Query Loki for logs
curl "http://localhost:3100/loki/api/v1/query?query={service=\"auth\"}"

# Query Prometheus metrics
curl "http://localhost:9090/api/v1/query?query=up"

# Search Tempo for traces
curl "http://localhost:3200/api/search?tags=service.name=auth"
```

## Tips

- **Logs are stored in Loki** - Use LogQL queries to search
- **Metrics update every 5 seconds** (configured in prometheus.yml)
- **Traces are searchable by trace_id** - Use the 32-character hex ID
- **Grafana dashboards** are auto-provisioned - no manual setup needed
- **All data is ephemeral** - Restarting containers clears data (for demo purposes)

---

**Note:** This is a development/demo setup. For production, you'd want persistent storage, retention policies, and proper authentication.

