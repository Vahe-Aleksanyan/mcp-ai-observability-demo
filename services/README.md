# Microservices

This folder contains three demo microservices that simulate a typical e-commerce system.

## Services

### 1. **Auth Service** (`auth/`)
- **Port:** `8001`
- **Purpose:** Handles user authentication
- **Endpoints:**
  - `POST /login` - User login (10% failure rate for demo)
  - `GET /health` - Health check
  - `GET /metrics` - Prometheus metrics

### 2. **Billing Service** (`billing/`)
- **Port:** `8002`
- **Purpose:** Handles payment processing
- **Endpoints:**
  - `POST /charge` - Process payment (15% failure rate for demo)
  - `GET /health` - Health check
  - `GET /metrics` - Prometheus metrics

### 3. **Inventory Service** (`inventory/`)
- **Port:** `8003`
- **Purpose:** Manages product inventory
- **Endpoints:**
  - `GET /stock` - Check stock levels (20% failure rate for demo)
  - `GET /health` - Health check
  - `GET /metrics` - Prometheus metrics

## Common Utilities (`common/`)

All services share common functionality:

- **`logging_setup.py`** - Structured logging configuration
- **`metrics.py`** - Prometheus metrics helpers
- **`otel_setup.py`** - OpenTelemetry logging setup (sends logs to Loki)
- **`otel_tracing.py`** - OpenTelemetry tracing setup (sends traces to Tempo)

## How They Work

All services:
-  Send logs to **Loki** via OpenTelemetry Collector
- Send traces to **Tempo** via OpenTelemetry Collector
-  Expose **Prometheus metrics** at `/metrics`
-  Include **trace IDs** in logs for correlation
-  Have **intentional error rates** to generate incidents for testing

## Testing the Services

```bash
# Test auth service
curl -X POST http://localhost:8001/login

# Test billing service
curl -X POST http://localhost:8002/charge

# Test inventory service
curl http://localhost:8003/stock?item=widget

# Check health
curl http://localhost:8001/health
curl http://localhost:8002/health
curl http://localhost:8003/health

# View metrics
curl http://localhost:8001/metrics
```

## Error Rates (For Demo)

These services intentionally fail sometimes to generate incidents:

- **Auth:** ~10% of login attempts fail
- **Billing:** ~15% of payment attempts fail
- **Inventory:** ~20% of stock queries fail

This allows the Incident Agent to detect and analyze real errors!

## Observability

All services automatically:
- **Log** all requests and errors (visible in Loki/Grafana)
- **Trace** request flows (visible in Tempo/Grafana)
- **Export metrics** (visible in Prometheus/Grafana)

No additional configuration needed - it's all automatic!

---

**Note:** These are demo services with simulated behavior.

