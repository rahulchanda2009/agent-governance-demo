"""
Agent Governance demo: Federated Multi-Agent Analyst process.

Runs separately from the Procurement process, because Agent Control binds one
agent and one log stream per process. Start with ./run_federated.sh (port 8011).
"""
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import galileo_controls as gc
from app import llm_client
from app.config import ROOT, settings
from app.federated import agents
from app.federated import graph as fed
from app.federated import scenarios as fed_scenarios
from app.galileo_tracing import flush_all
from app.mocks import plant_db

STEP_LIMIT_HINT = 5   # configured in the Galileo control fed_loop_step_limit (shown in the UI only)

CONTROLS = [
    {"id": "C1", "name": "fed_loop_step_limit", "step": "run_plant_query",
     "rule": "Deny when step_count is above the limit (JSON schema maximum)"},
    {"id": "C2", "name": "fed_ot_write_block", "step": "run_plant_query",
     "rule": "Deny any SQL that does not start with SELECT (regex, NOT on)"},
]


# ---------------- startup ----------------
@asynccontextmanager
async def lifespan(_app: FastAPI):
    stream = settings.stream("federated")
    plant_db.ensure_db()
    print("=" * 70)
    print("Agent Governance demo starting (Federated Multi-Agent Analyst)")
    print(f"  LLM chain     : {settings.gemini_model} -> "
          f"{', '.join(settings.public_summary()['llm_fallbacks']) or 'none'}")
    print(f"  Galileo       : {settings.galileo_project}/{stream.name}")
    print(f"  Planner       : {agents.platform('planner')} ({agents.mode('planner')})")
    print(f"  Report agent  : {agents.platform('report')} ({agents.mode('report')})")
    print(f"  Plant DB      : {plant_db.DB_PATH} (read-only for the data agent)")
    status = gc.init_for("federated")
    print(f"  Agent Control : {'ready' if status['ready'] else 'NOT READY'} "
          f"{status.get('error') or ''}")
    print("=" * 70)
    yield
    flush_all()


app = FastAPI(title="Agent Governance Demo · Federated", lifespan=lifespan)

# The main page is served by the Procurement process; allow it to read this process's status.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[f"http://127.0.0.1:{settings.app_port}", f"http://localhost:{settings.app_port}"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------- request models ----------------
class RunBody(BaseModel):
    question: str = Field(..., min_length=5, max_length=600)
    user: str = fed.DEFAULT_USER
    loop_bug: bool = False
    force_write: bool = False


class OutageBody(BaseModel):
    target: Literal["gemini", "local", "controls"]
    down: bool = True


# ---------------- helpers ----------------
def _outages() -> dict:
    return {
        **llm_client.outage_state(),
        "controls": gc.status()["simulated_outage"],
        "quota_cooldown": llm_client.quota_state(),
    }


def _agents_info() -> list:
    def ext(agent: str) -> dict:
        remote = agents.mode(agent) == "remote"
        endpoint = settings.planner_endpoint if agent == "planner" else settings.report_endpoint
        return {"mode": agents.mode(agent), "platform": agents.platform(agent),
                "protocol": agents.protocol(agent), "endpoint": endpoint if remote else ""}

    return [
        {"hop": 1, "agent": "Planner", **ext("planner")},
        {"hop": 2, "agent": "Data agent", "mode": "local", "platform": "LangGraph · own infra",
         "protocol": "in-process", "endpoint": "", "access": "read-only (OT isolation)"},
        {"hop": 3, "agent": "Report agent", **ext("report")},
    ]


def _card(s: dict) -> dict:
    return {"id": s["id"], "title": s["title"], "question": s["question"],
            "setup": s.get("setup", {}), "expect": s["expect"], "final": s["final"]}


# ---------------- routes ----------------
@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "demo": "federated",
        "agent_control": {k: v for k, v in gc.status().items() if k != "server_url"},
        "outages": _outages(),
    }


@app.get("/api/federated/meta")
def federated_meta():
    stream = settings.stream("federated")
    return {
        "env": "FEDERATED",
        "stream": stream.name,
        "stream_url": stream.url,
        "agent": stream.agent_name,
        "controls_ready": gc.status()["ready"],
        "llm_chain": [settings.gemini_model] + settings.public_summary()["llm_fallbacks"],
        "agents": _agents_info(),
        "controls": CONTROLS,
        "step_limit_hint": STEP_LIMIT_HINT,
        "safety_net_steps": fed.SAFETY_NET_STEPS,
        "default_user": fed.DEFAULT_USER,
        "scenarios": [_card(s) for s in fed_scenarios.SCENARIOS],
        "outages": _outages(),
    }


@app.post("/api/federated/scenario/{scenario_id}")
def run_federated_scenario(scenario_id: str):
    """Runs F1-F3 end to end. Resets the simulated outages first."""
    try:
        scenario = fed_scenarios.by_id(scenario_id)
    except KeyError as exc:
        raise HTTPException(404, detail=str(exc))
    outcome = fed_scenarios.run_scenario(scenario)
    flush_all()
    return {**outcome, "scenario": _card(scenario), "outages": _outages()}


@app.post("/api/federated/run")
def run_federated_question(body: RunBody):
    """Custom analyst question. Uses the current outage switches."""
    result = fed.run_analysis(body.question, user=body.user,
                              loop_bug=body.loop_bug, force_write=body.force_write)
    flush_all()
    return result


@app.get("/api/federated/runs/{run_id}")
def get_federated_run(run_id: str):
    if run_id not in fed.RUNS:
        raise HTTPException(404, detail=f"Unknown run {run_id}")
    return fed.RUNS[run_id]


@app.post("/api/federated/outage")
def set_outage(body: OutageBody):
    if body.target == "controls":
        gc.simulate_outage(body.down)
    else:
        llm_client.set_outage(body.target, body.down)
    return _outages()


@app.post("/api/federated/reset")
def reset_federated():
    llm_client.set_outage("gemini", False)
    llm_client.set_outage("local", False)
    gc.simulate_outage(False)
    return _outages()


# UI. Mounted last so /api routes take priority.
if (ROOT / "static").is_dir() and any((ROOT / "static").iterdir()):
    app.mount("/", StaticFiles(directory=ROOT / "static", html=True), name="static")