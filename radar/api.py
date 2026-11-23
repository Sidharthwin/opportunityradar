import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field, ValidationError

from .models import Command
from .service import Radar
from .store import Store


@lru_cache
def get_radar():
    root = Path(__file__).resolve().parent.parent
    return Radar(Store(os.environ.get("RADAR_DB", str(root / ".local/radar.sqlite3"))),
                 os.environ.get("RADAR_CONFIG", str(root / "config")))


def authenticate(x_radar_key: Optional[str] = Header(default=None)):
    expected = os.environ.get("RADAR_API_KEY", "")
    if not expected:
        raise HTTPException(503, "RADAR_API_KEY is not configured")
    if not x_radar_key or not secrets.compare_digest(expected, x_radar_key):
        raise HTTPException(401, "Invalid X-Radar-Key")


app = FastAPI(title="OpportunityRadar", version="1.0.0", description="Single-user opportunity agent. Authenticate with X-Radar-Key. The demo profile and opportunities are fictional.")
auth = [Depends(authenticate)]


class StartRequest(BaseModel):
    request_key: Optional[str] = Field(default=None, max_length=200)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/runs", dependencies=auth)
def start(body: StartRequest):
    return get_radar().start(body.request_key)


@app.post("/runs/{run_id}/discover", dependencies=auth)
def discover(run_id: str):
    result = get_radar().discover(run_id)
    if result["stage"] == "source_failed":
        raise HTTPException(502, result)
    return result


@app.post("/runs/{run_id}/evaluate", dependencies=auth)
def evaluate(run_id: str):
    return get_radar().evaluate_run(run_id)


@app.post("/runs/{run_id}/prepare", dependencies=auth)
def prepare(run_id: str):
    return get_radar().prepare_run(run_id)


@app.get("/runs/{run_id}", dependencies=auth)
def summary(run_id: str):
    return get_radar().summary(run_id)


@app.post("/reminders/dispatch", dependencies=auth)
def reminders():
    return get_radar().dispatch()


@app.post("/commands", dependencies=auth)
def commands(body: Command):
    try:
        return get_radar().command(body)
    except ValidationError as exc:
        # Nested profile validation is explicit to preserve readable 422s through the n8n gateway.
        raise HTTPException(422, str(exc)) from exc


@app.post("/events/n8n-error", dependencies=auth)
def n8n_error(body: dict):
    radar = get_radar()
    # Save useful diagnostics without forwarding credential-bearing execution data.
    execution = body.get("execution", {})
    error = execution.get("error", {})
    details = {"execution_id": str(execution.get("id", "unknown")),
               "workflow": body.get("workflow", {}).get("name", "unknown"),
               "last_node": execution.get("lastNodeExecuted", "unknown"),
               "message": str(error.get("message", "Workflow failed"))[:500]}
    with radar.store.connection() as db:
        radar.log(db, "n8n.execution_failed", details)
        radar.notify(db, "n8n-error:" + details["execution_id"], "n8n workflow failed", details)
    return {"recorded": True}


from .ui import register_ui

register_ui(app, get_radar)
