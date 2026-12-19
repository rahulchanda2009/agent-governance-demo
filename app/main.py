"""
Agent Governance demo: FastAPI entry point.

This process serves the Procurement demo. Agent Control binds one agent and one
log stream per process, so the Federated demo runs as its own process (Phase 3).
Dev or prod is chosen at startup with PROCUREMENT_ENV.

Every procurement run is tagged with its use case (P1-P8 or ADHOC) for Galileo
sessions and traces. See app/use_cases.py.
"""
import time
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import galileo_controls as gc
from app import llm_client
from app import servicenow as sn
from app import use_cases
from app.config import ROOT, settings
from app.galileo_tracing import flush_all, get_tracer
from app.mocks import erp as erp_mock
from app.mocks import notify as notify_mock
from app.procurement import graph as proc
from app.procurement import policy
from app.procurement import scenarios as proc_scenarios


# ---------------- startup ----------------
@asynccontextmanager
async def lifespan(_app: FastAPI):
    stream = settings.stream("procurement")
    print("=" * 70)
    print("Agent Governance demo starting (Procurement)")
    print(f"  LLM chain     : {settings.gemini_model} -> "
          f"{', '.join(settings.public_summary()['llm_fallbacks']) or 'none'}")
    print(f"  Galileo       : {settings.galileo_project}/{stream.name} "
          f"(env = {settings.procurement_env})")
    print(f"  ServiceNow    : {settings.servicenow_instance or 'not configured'}")
    for warning in settings.warnings():
        print(f"  WARNING       : {warning}")
    status = gc.init_for("procurement")
    print(f"  Agent Control : {'ready' if status['ready'] else 'NOT READY'} "
          f"{status.get('error') or ''}")
    print("=" * 70)
    yield
    flush_all()


app = FastAPI(title="Agent Governance Demo", lifespan=lifespan)


# ---------------- request models ----------------
class LLMTest(BaseModel):
    prompt: str = "Reply with the single word OK."
    demo: str = "procurement"
    only: Literal["gemini", "local"] | None = None


class ProcRequest(BaseModel):
    requester: str = "anita.rao"
    item: str = "Laptops (developer spec)"
    quantity: int = Field(5, ge=1, le=1000)
    unit_price: float = Field(80000, gt=0)
    vendor: str = "Dell India"
    notes: str = ""
    agent_version: str = policy.DEFAULT_AGENT_VERSION
    scenario_id: str | None = None  # optional explicit use case (e.g. "P3"); detected if omitted


class ApprovalBody(BaseModel):
    approver: str
    decision: Literal["approved", "rejected"] = "approved"


class OutageBody(BaseModel):
    target: Literal["gemini", "local", "servicenow", "erp", "controls"]
    down: bool = True
    erp_mode: Literal["ok", "flaky", "down"] | None = None


class ResetBody(BaseModel):
    ledger: dict | None = None


# ---------------- helpers ----------------
def _outages() -> dict:
    return {
        **llm_client.outage_state(),
        "servicenow": sn.outage_state(),
        "erp": erp_mock.mode(),
        "controls": gc.status()["simulated_outage"],
    }


def _live_approval_ok(s: dict) -> bool:
    """Live approval is offered only for scenarios that pause for a manager (P1-P4)."""
    setup = s.get("setup", {})
    return bool(s.get("approvals")) and not setup.get("gemini_down") and not setup.get("controls_down")


def _scenario_card(s: dict) -> dict:
    return {
        "id": s["id"],
        "title": s["title"],
        "request": s["request"],
        "requester": s["request"]["requester"],
        "notes": s["request"].get("notes", ""),
        "agent_version": s["request"].get("agent_version", policy.DEFAULT_AGENT_VERSION),
        "setup": s.get("setup", {}),
        "approvals": s.get("approvals", []),
        "expect": s["expect"],
        "final": s["final"],
        "live_approval": _live_approval_ok(s),
    }


def _scenario(scenario_id: str) -> dict:
    try:
        return proc_scenarios.by_id(scenario_id)
    except KeyError as exc:
        raise HTTPException(404, detail=str(exc))


# ---------------- health and connectivity ----------------
@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "settings": settings.public_summary(),
        "agent_control": {k: v for k, v in gc.status().items() if k != "server_url"},
        "outages": _outages(),
    }


@app.post("/api/test/llm")
def test_llm(body: LLMTest):
    tracer = get_tracer(body.demo)
    messages = [{"role": "user", "content": body.prompt}]
    with tracer.trace("connectivity-llm-test", body.prompt, tags=["phase1-test"]) as t:
        try:
            result = llm_client.chat(messages, tracer=tracer, span_name="llm-test", only=body.only)
        except llm_client.LLMUnavailable as exc:
            t["output"] = {"error": "all providers unavailable", "attempts": exc.attempts}
            raise HTTPException(503, detail={"error": "All LLM providers unavailable",
                                             "attempts": exc.attempts})
        t["output"] = result.text
    return {**result.to_dict(), "stream": tracer.stream.name, "stream_url": tracer.stream.url}


@app.get("/api/test/servicenow")
def test_servicenow():
    try:
        return sn.servicenow.ping()
    except sn.ServiceNowError as exc:
        raise HTTPException(exc.status_code, detail=str(exc))


@app.post("/api/test/servicenow/ticket")
def test_servicenow_ticket():
    tracer = get_tracer("procurement")
    payload = {"short_description": "[CONNECTIVITY TEST] Agent Governance demo",
               "description": "Created by the connectivity test. Safe to close."}
    with tracer.trace("connectivity-servicenow-test", payload, tags=["phase1-test"]) as t:
        start = time.perf_counter_ns()
        try:
            ticket = sn.servicenow.create_ticket(**payload, correlation_id="phase1-test")
            tracer.add_tool("create_servicenow_ticket", payload, ticket,
                            duration_ns=time.perf_counter_ns() - start)
        except sn.ServiceNowError as exc:
            tracer.add_tool("create_servicenow_ticket", payload, {"error": str(exc)},
                            duration_ns=time.perf_counter_ns() - start, status_code=exc.status_code)
            t["output"] = {"error": str(exc)}
            raise HTTPException(exc.status_code, detail=str(exc))
        t["output"] = ticket
    return ticket


# ---------------- procurement: reference data ----------------
@app.get("/api/procurement/meta")
def procurement_meta():
    stream = settings.stream("procurement")
    return {
        "env": settings.procurement_env,
        "stream": stream.name,
        "stream_url": stream.url,
        "agent": stream.agent_name,
        "controls_ready": gc.status()["ready"],
        "users": policy.USERS,
        "managers": policy.MANAGERS,
        "agent_versions": policy.AGENT_VERSIONS,
        "default_agent_version": policy.DEFAULT_AGENT_VERSION,
        "auto_approval_limit": policy.AUTO_APPROVAL_LIMIT,
        "ai_caps": policy.AI_CAPS,
        "estimated_run_cost": policy.ESTIMATED_RUN_COST,
        "ledger": policy.LEDGER.snapshot(),
        "servicenow_list_url": (f"{settings.servicenow_instance}/incident_list.do?"
                                "sysparm_query=numberSTARTSWITHINC001&sysparm_orderby=sys_created_onDESC"),
        "scenarios": [_scenario_card(s) for s in proc_scenarios.SCENARIOS],
        "outages": _outages(),
    }


# ---------------- procurement: scenarios ----------------
@app.post("/api/procurement/scenario/{scenario_id}")
def run_procurement_scenario(scenario_id: str):
    """Runs a scenario end to end, including scripted approvals. Resets demo state first."""
    scenario = _scenario(scenario_id)
    outcome = proc_scenarios.run_scenario(scenario)
    flush_all()
    return {**outcome, "scenario": _scenario_card(scenario),
            "ledger": policy.LEDGER.snapshot(), "outages": _outages()}


@app.post("/api/procurement/scenario/{scenario_id}/start")
def start_procurement_scenario(scenario_id: str):
    """Starts a scenario and stops at manager approval, so the presenter approves live (P1-P4)."""
    scenario = _scenario(scenario_id)
    if not _live_approval_ok(scenario):
        raise HTTPException(400, detail=f"{scenario['id']} does not pause for manager approval")
    setup = scenario.get("setup", {})
    uc = use_cases.from_scenario(scenario, "procurement")
    with use_cases.activate(uc):
        proc.reset_demo(ledger=setup.get("ledger"))
        erp_mock.set_mode(setup.get("erp", "ok"))
        try:
            result = proc.start_run(**scenario["request"])
        finally:
            erp_mock.reset()
        use_cases.register_run(result.get("run_id"), uc)
    flush_all()
    return {"scenario": _scenario_card(scenario), "result": result,
            "expected": scenario["expect"], "final": scenario["final"],
            "use_case": uc.summary(),
            "ledger": policy.LEDGER.snapshot(), "outages": _outages()}


# ---------------- procurement: custom runs ----------------
@app.post("/api/procurement/request")
def start_procurement_request(body: ProcRequest):
    payload = body.model_dump(exclude={"scenario_id"})
    try:
        uc = use_cases.resolve("procurement", body.scenario_id, payload)
        with use_cases.activate(uc):
            result = proc.start_run(**payload)
            use_cases.register_run(result.get("run_id"), uc)
    except KeyError as exc:
        raise HTTPException(400, detail=str(exc))
    flush_all()
    return {**result, "use_case": uc.summary(), "ledger": policy.LEDGER.snapshot()}


@app.get("/api/procurement/runs/{run_id}")
def get_procurement_run(run_id: str):
    if run_id not in proc.RUNS:
        raise HTTPException(404, detail=f"Unknown run {run_id}")
    return proc.summary(run_id)


@app.post("/api/procurement/runs/{run_id}/approve")
def approve_procurement_run(run_id: str, body: ApprovalBody):
    if run_id not in proc.RUNS:
        raise HTTPException(404, detail=f"Unknown run {run_id}")
    if not proc.summary(run_id)["awaiting_approval"]:
        raise HTTPException(409, detail=f"Run {run_id} is not waiting for approval")
    uc = use_cases.for_run(run_id)
    with use_cases.activate(uc):
        result = proc.resume_run(run_id, body.approver, body.decision)
    flush_all()
    return {**result, "use_case": uc.summary() if uc else None,
            "ledger": policy.LEDGER.snapshot()}


# ---------------- procurement: outages, reset, outbox ----------------
@app.get("/api/procurement/outage")
def get_outages():
    return _outages()


@app.post("/api/procurement/outage")
def set_outage(body: OutageBody):
    if body.target == "servicenow":
        sn.set_outage(body.down)
    elif body.target == "erp":
        erp_mock.set_mode(body.erp_mode or ("down" if body.down else "ok"))
    elif body.target == "controls":
        gc.simulate_outage(body.down)
    else:
        llm_client.set_outage(body.target, body.down)
    return _outages()


@app.post("/api/procurement/reset")
def reset_procurement(body: ResetBody | None = None):
    proc.reset_demo(ledger=body.ledger if body else None)
    return {"ledger": policy.LEDGER.snapshot(), "outages": _outages()}


@app.get("/api/procurement/outbox")
def procurement_outbox():
    return list(reversed(notify_mock.OUTBOX))


# UI. Mounted last so /api routes take priority.
if (ROOT / "static").is_dir() and any((ROOT / "static").iterdir()):
    app.mount("/", StaticFiles(directory=ROOT / "static", html=True), name="static")