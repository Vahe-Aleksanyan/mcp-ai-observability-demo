"""Main FastAPI application."""
from fastapi import FastAPI

import incident_processor
import routes

app = FastAPI(title="Incident Agent — heuristic incident candidates")


@app.on_event("startup")
async def startup():
    """Start the SSE consumer on app startup."""
    await incident_processor.ensure_sse_running()


# Register routes
app.get("/health")(routes.health)
app.get("/incidents")(routes.get_incidents)
app.post("/incidents/{signature}/rca")(routes.incident_rca)
app.post("/incidents/{signature}/rca_eval")(routes.rca_eval)
app.get("/eval/rca")(routes.list_rca_evals)
app.get("/incidents/live")(routes.incidents_live)
