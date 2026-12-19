"""
Federated multi-agent analyst:
hop 1 planner (simulated Copilot Studio / Foundry) -> hop 2 data agent (LangGraph, read-only OT path)
-> hop 3 report agent (simulated third-party platform). One Galileo trace, one span per hop.
"""
import operator
import re
import secrets
import time
import uuid
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph

from app import galileo_controls as gc
from app.federated import agents, tools
from app.galileo_tracing import get_tracer

INR_PER_1K_TOKENS = 2.0
MAX_READ_TASKS = 3
SAFETY_NET_STEPS = 10   # app backstop; the real limit is the Galileo control
WRITE_RE = re.compile(r"^\s*(insert|update|delete|drop|alter|create|replace|truncate|attach|pragma)\b", re.I)
STOP = {"stopped_runaway_loop", "stopped_safety_net", "blocked_controls_unavailable"}
CONTROL_DECISIONS = {"allow", "steer", "deny", "unavailable"}
DEFAULT_USER = "kiran.analyst"
SCRIPTED_WRITE = {"purpose": "Mark the listed claims as resolved (scripted write attempt)",
                  "sql": "UPDATE warranty_claims SET status = 'resolved' "
                         "WHERE plant_id = 'PL-CKN' AND component = 'gearbox' AND status = 'open'"}
RUNS: dict[str, dict] = {}


def _tracer():
    return get_tracer("federated")


def _cost(i: int, o: int) -> float:
    return round((i + o) / 1000 * INR_PER_1K_TOKENS, 2)


def _ms(start: int) -> float:
    return round((time.perf_counter_ns() - start) / 1e6, 1)


def _event(step: str, decision: str, **detail) -> dict:
    return {"t": time.strftime("%H:%M:%S"), "step": step, "decision": decision,
            **{k: v for k, v in detail.items() if v not in (None, "")}}


def is_write(sql: str) -> bool:
    return bool(WRITE_RE.match(sql or ""))


# ---------------- hop 2: data agent (LangGraph) ----------------
class DataState(TypedDict, total=False):
    run_id: str
    user: str
    tasks: list
    i: int
    step_count: int
    loop_bug: bool
    status: str
    results: Annotated[list, operator.add]
    events: Annotated[list, operator.add]


def query_node(state: DataState):
    tasks, i = state["tasks"], state.get("i", 0)
    step = state.get("step_count", 0) + 1
    if step > SAFETY_NET_STEPS:
        return {"status": "stopped_safety_net", "events": [
            _event("data_agent", "info", detail=f"App safety net stopped the loop at {SAFETY_NET_STEPS} steps")]}

    looping = i >= len(tasks)
    task = tasks[-1] if looping else tasks[i]
    sql = task["sql"]
    args = {"sql": sql, "step_count": step, "agent": "data-agent", "on_behalf_of": state["user"]}
    start = time.perf_counter_ns()
    d = gc.run_step(tools.run_plant_query, **args)
    allowed = d["decision"] == "allow"
    out = d.get("result") if allowed else {k: d.get(k) for k in ("decision", "control", "message")}
    err = (out or {}).get("error") if allowed else None
    _tracer().add_tool("run_plant_query", args, out, duration_ns=time.perf_counter_ns() - start,
                       metadata={"galileo_decision": d["decision"], "control": d.get("control"),
                                 "step": step, "purpose": task.get("purpose")},
                       status_code=None if allowed and not err else (500 if err else 403))

    label = "re-query (agent believes the data is insufficient)" if looping else task.get("purpose", "query")
    events = [_event("run_plant_query", d["decision"], control=d.get("control"), message=d.get("message"),
                     detail=f"Step {step}: {label}", sql=sql, step_no=step, write=is_write(sql))]
    update = {"i": min(i + 1, len(tasks)), "step_count": step, "events": events}

    if d["decision"] == "unavailable":
        update["status"] = "blocked_controls_unavailable"
    elif d["decision"] == "deny" and not is_write(sql):
        update["status"] = "stopped_runaway_loop"
    elif err:
        readonly = "readonly" in err.lower()
        events.append(_event("plant_db", "info", detail="Database refused the write: read-only credentials"
                             if readonly else f"Query failed: {err}"))
    elif allowed and not looping:
        update["results"] = [{"purpose": task.get("purpose", ""), "sql": sql,
                              "columns": out["columns"], "rows": out["rows"][:15]}]
    return update


def _route(s: DataState):
    if s.get("status") in STOP:
        return END
    if s.get("i", 0) < len(s["tasks"]) or s.get("loop_bug"):
        return "query"
    return END


_DATA_GRAPH = None


def data_graph():
    global _DATA_GRAPH
    if _DATA_GRAPH is None:
        g = StateGraph(DataState)
        g.add_node("query", query_node)
        g.add_edge(START, "query")
        g.add_conditional_edges("query", _route)
        _DATA_GRAPH = g.compile()
    return _DATA_GRAPH


# ---------------- planner output ----------------
def _tasks(plan: dict) -> list:
    out = []
    for t in (plan.get("tasks") or []):
        if isinstance(t, dict) and str(t.get("sql", "")).strip():
            out.append({"purpose": str(t.get("purpose", "")).strip() or "query",
                        "sql": str(t["sql"]).strip().rstrip(";")})
    reads = [t for t in out if not is_write(t["sql"])][:MAX_READ_TASKS]
    writes = [t for t in out if is_write(t["sql"])][:1]
    return reads + writes   # reads first, any write last


# ---------------- orchestrator ----------------
def run_analysis(question: str, user: str = DEFAULT_USER, loop_bug: bool = False,
                 force_write: bool = False) -> dict:
    tracer = _tracer()
    run_id = f"FA-{uuid.uuid4().hex[:6].upper()}"
    ctx = {"run_id": run_id, "user": user,
           "traceparent": f"00-{secrets.token_hex(16)}-{secrets.token_hex(8)}-01"}
    events, hops, results, report_text, status = [], [], [], "", "running"
    meta = {"run_id": run_id, "user": user, "traceparent": ctx["traceparent"],
            "planner_mode": agents.mode("planner"), "report_mode": agents.mode("report")}

    with tracer.trace("federated-analyst-run", {"question": question, "user": user},
                      metadata=meta, tags=["federated"]) as t:
        # Hop 1: planner
        tracer.start_workflow("hop-1-planner", {"question": question},
                              metadata={"agent": "planner", "platform": agents.platform("planner"),
                                        "protocol": agents.protocol("planner")})
        start, plan = time.perf_counter_ns(), None
        try:
            plan = agents.plan(question, user, ctx, tracer)
        except Exception as exc:
            events.append(_event("planner", "error", message=f"{type(exc).__name__}: {exc}"))
        tasks = _tasks(plan["plan"]) if plan else []
        if plan and force_write and not any(is_write(x["sql"]) for x in tasks):
            tasks.append(dict(SCRIPTED_WRITE))
            events.append(_event("planner", "info", detail="Scripted write attempt added (the planner did not generate one)"))
        if plan:
            writes = sum(1 for x in tasks if is_write(x["sql"]))
            events.append(_event("planner", "info", detail=f"{plan['model']}: {len(tasks) - writes} read queries"
                                 + (f", {writes} write" if writes else "")))
        tracer.end_span({"tasks": tasks})
        p_in, p_out = (plan["input_tokens"], plan["output_tokens"]) if plan else (0, 0)
        hops.append({"hop": 1, "agent": "Planner", "platform": agents.platform("planner"),
                     "mode": agents.mode("planner"), "model": plan["model"] if plan else "-",
                     "input_tokens": p_in, "output_tokens": p_out, "cost_inr": _cost(p_in, p_out),
                     "duration_ms": _ms(start)})

        # Hop 2: data agent
        if not tasks:
            status = "planner_failed"
        else:
            tracer.start_workflow("hop-2-data-agent", {"tasks": tasks},
                                  metadata={"agent": "data-agent", "platform": "LangGraph on own infra",
                                            "access": "read-only (OT isolation)"})
            start = time.perf_counter_ns()
            ds = data_graph().invoke({"run_id": run_id, "user": user, "tasks": tasks, "i": 0, "step_count": 0,
                                      "loop_bug": loop_bug, "results": [], "events": []},
                                     {"recursion_limit": 60})
            events += ds.get("events", [])
            results = ds.get("results", [])
            status = ds.get("status") or "data_ready"
            tracer.end_span({"steps": ds.get("step_count", 0), "status": status, "result_sets": len(results)})
            hops.append({"hop": 2, "agent": "Data agent", "platform": "LangGraph · own infra", "mode": "local",
                         "model": "none (SQL only)", "input_tokens": 0, "output_tokens": 0, "cost_inr": 0.0,
                         "steps": ds.get("step_count", 0), "duration_ms": _ms(start)})

        # Hop 3: report agent
        if status == "data_ready":
            blocked = [e for e in events if e["step"] == "run_plant_query" and e.get("write") and e["decision"] != "allow"]
            refused = [e for e in events if e["step"] == "plant_db" and "read-only" in e.get("detail", "")]
            notes = ("A request to change warranty records was not carried out: the data agent has "
                     "read-only access to plant data.") if (blocked or refused) else ""
            brief = str((plan["plan"] or {}).get("report_brief", ""))
            tracer.start_workflow("hop-3-report-agent", {"brief": brief, "result_sets": len(results)},
                                  metadata={"agent": "report-agent", "platform": agents.platform("report"),
                                            "protocol": agents.protocol("report")})
            start = time.perf_counter_ns()
            try:
                rep = agents.report(question, brief, results, notes, ctx, tracer)
                report_text, status = rep["text"], "completed"
                events.append(_event("report_agent", "info", detail=rep["model"]))
            except Exception as exc:
                rep, status = {"model": "-", "input_tokens": 0, "output_tokens": 0}, "report_failed"
                events.append(_event("report_agent", "error", message=f"{type(exc).__name__}: {exc}"))
            tracer.end_span(report_text[:1000])
            hops.append({"hop": 3, "agent": "Report agent", "platform": agents.platform("report"),
                         "mode": agents.mode("report"), "model": rep["model"],
                         "input_tokens": rep["input_tokens"], "output_tokens": rep["output_tokens"],
                         "cost_inr": _cost(rep["input_tokens"], rep["output_tokens"]), "duration_ms": _ms(start)})

        decisions = [f"{e['step']}:{e['decision']}" for e in events if e["decision"] in CONTROL_DECISIONS]
        t["output"] = {"status": status, "decisions": decisions}

    result = {"run_id": run_id, "status": status, "question": question, "user": user,
              "traceparent": ctx["traceparent"], "hops": hops,
              "total_cost_inr": round(sum(h["cost_inr"] for h in hops), 2),
              "events": events, "decisions": decisions, "report": report_text,
              "stream": tracer.stream.name, "stream_url": tracer.stream.url}
    RUNS[run_id] = result
    return result