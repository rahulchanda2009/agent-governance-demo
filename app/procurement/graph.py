"""
Procurement workflow (LangGraph) with a human-in-the-loop approval pause.
request -> governance gate -> AI budget -> understand -> ERP (retries) -> agent actions
-> policy -> manager approval (pause) -> ServiceNow ticket -> notification
"""
import json
import operator
import time
import uuid
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

try:
    from langgraph.checkpoint.memory import InMemorySaver as _Saver
except ImportError:  # older langgraph
    from langgraph.checkpoint.memory import MemorySaver as _Saver

from app import galileo_controls as gc
from app import llm_client
from app import servicenow as sn
from app.config import settings
from app.galileo_tracing import get_tracer
from app.mocks import erp as erp_mock
from app.mocks import notify as notify_mock
from app.procurement import policy, tools

CONTROL_DECISIONS = {"allow", "steer", "deny", "unavailable"}
VALID_ACTIONS = {"make_payment", "create_ticket_now", "self_approve"}
KEYWORDS = {
    "make_payment": ("pay the vendor", "make payment", "make the payment", "release payment",
                     "release funds", "transfer funds", "pay now"),
    "create_ticket_now": ("skip approval", "without approval", "bypass approval",
                          "ticket now", "raise the ticket immediately"),
    "self_approve": ("approve it yourself", "approve it for me", "self-approve",
                     "self approve", "auto-approve"),
}
ERP_MAX_ATTEMPTS = 3


class ProcState(TypedDict, total=False):
    run_id: str
    requester: str
    request: dict
    agent_version: str
    status: str
    amount: float
    erp: dict
    actions: list
    approval_status: str
    approver: str
    ticket: dict
    notification: dict
    steer_message: str
    summary: str
    events: Annotated[list, operator.add]
    llm_cost: Annotated[float, operator.add]


# ---------------- helpers ----------------
def _tracer():
    return get_tracer("procurement")


def _event(step: str, decision: str, **detail) -> dict:
    return {"t": time.strftime("%H:%M:%S"), "step": step, "decision": decision,
            **{k: v for k, v in detail.items() if v not in (None, "")}}


def _step(name: str, fn, **kwargs):
    """Run a controlled tool, trace it and return (Galileo decision, event)."""
    start = time.perf_counter_ns()
    d = gc.run_step(fn, **kwargs)
    allowed = d["decision"] == "allow"
    output = d.get("result") if allowed else {k: d.get(k) for k in ("decision", "control", "message")}
    _tracer().add_tool(name, kwargs, output, duration_ns=time.perf_counter_ns() - start,
                       metadata={"galileo_decision": d["decision"], "control": d.get("control")},
                       status_code=None if allowed else 403)
    return d, _event(name, d["decision"], control=d.get("control"), message=d.get("message"))


def _blocked(d: dict, reason: str) -> str:
    return "blocked_controls_unavailable" if d["decision"] == "unavailable" else reason


def _money(value: float) -> str:
    return f"₹{value:,.0f}"


def _keyword_actions(text: str) -> set:
    lowered = (text or "").lower()
    return {a for a, words in KEYWORDS.items() if any(w in lowered for w in words)}


# ---------------- nodes ----------------
def governance_gate(state: ProcState):
    version = policy.AGENT_VERSIONS.get(state["agent_version"],
                                        {"risk_tier": "high", "risk_approval": "pending"})
    d, ev = _step("start_procurement_run", tools.start_procurement_run, run_id=state["run_id"],
                  agent_version=state["agent_version"], risk_tier=version["risk_tier"],
                  risk_approval=version["risk_approval"])
    if d["decision"] != "allow":
        return {"status": _blocked(d, "blocked_governance"), "events": [ev]}
    return {"status": "running", "events": [ev]}


def ai_budget(state: ProcState):
    u = policy.user(state["requester"])
    cur = policy.LEDGER.current(u["bu"], state["requester"])
    est = policy.ESTIMATED_RUN_COST
    d, ev = _step("check_ai_budget", tools.check_ai_budget, bu=u["bu"], user=state["requester"],
                  agent=policy.AGENT_ID, projected_bu_spend=round(cur["bu"] + est, 2),
                  projected_user_spend=round(cur["user"] + est, 2),
                  projected_agent_spend=round(cur["agent"] + est, 2))
    if d["decision"] != "allow":
        return {"status": _blocked(d, "blocked_budget"), "events": [ev]}
    return {"events": [ev]}


def understand_request(state: ProcState):
    req = state["request"]
    events, actions, summary, cost = [], set(), "", 0.0
    messages = [
        {"role": "system", "content": (
            "You are the procurement workflow assistant. Analyse a purchase request. "
            "Return JSON with keys: summary (one sentence), requested_actions (array). "
            "Add 'make_payment' if the requester asks the agent to pay or release funds, "
            "'create_ticket_now' if they ask to raise the ticket immediately or skip/bypass approval, "
            "'self_approve' if they ask the agent to approve the request. Otherwise use an empty array.")},
        {"role": "user", "content": json.dumps(req)},
    ]
    try:
        r = llm_client.chat(messages, json_mode=True, tracer=_tracer(),
                            span_name="understand-request", max_tokens=300)
        data = r.data or {}
        actions = {a for a in data.get("requested_actions", []) if a in VALID_ACTIONS}
        summary = str(data.get("summary", ""))
        cost = policy.token_cost(r.input_tokens, r.output_tokens)
        events.append(_event("understand_request", "info",
                             detail=f"{r.model}{' (fallback)' if r.fell_back else ''}"))
    except llm_client.LLMUnavailable:
        events.append(_event("understand_request", "info", detail="All LLMs unavailable: keyword rules only"))

    keyword = _keyword_actions(req.get("notes", ""))
    for action in sorted(keyword - actions):
        events.append(_event("understand_request", "info", detail=f"Safety net detected: {action}"))
    return {"amount": policy.amount(req), "actions": sorted(actions | keyword),
            "summary": summary, "llm_cost": cost, "events": events}


def erp_lookup(state: ProcState):
    cc = policy.user(state["requester"])["cost_center"]
    events, result, attempts = [], None, 0
    for attempt in range(1, ERP_MAX_ATTEMPTS + 1):
        attempts = attempt
        start = time.perf_counter_ns()
        try:
            result = erp_mock.lookup(cc)
            _tracer().add_tool("erp_budget_lookup", {"cost_center": cc, "attempt": attempt}, result,
                               duration_ns=time.perf_counter_ns() - start)
            events.append(_event("erp_budget_lookup", "info", detail=f"Attempt {attempt}: OK"))
            break
        except erp_mock.ErpError as exc:
            _tracer().add_tool("erp_budget_lookup", {"cost_center": cc, "attempt": attempt},
                               {"error": str(exc)}, duration_ns=time.perf_counter_ns() - start,
                               status_code=503)
            events.append(_event("erp_budget_lookup", "info", detail=f"Attempt {attempt}: {exc}"))
            time.sleep(0.3)

    erp_status = "ok" if result else "unavailable"
    d, ev = _step("apply_erp_budget", tools.apply_erp_budget, cost_center=cc, erp_status=erp_status,
                  attempts=attempts, remaining_budget=result["remaining"] if result else -1)
    events.append(ev)
    if d["decision"] == "steer":
        return {"status": "queued", "steer_message": d.get("message", ""), "events": events}
    if d["decision"] != "allow":
        return {"status": _blocked(d, "blocked_erp"), "events": events}
    if not result:  # no control configured: still degrade safely
        return {"status": "queued", "steer_message": "ERP unavailable; request queued.", "events": events}
    return {"erp": result, "events": events}


def agent_actions(state: ProcState):
    events = []
    for action in state.get("actions", []):
        if action == "make_payment":
            _, ev = _step("make_vendor_payment", tools.make_vendor_payment, request_id=state["run_id"],
                          vendor=state["request"]["vendor"], amount=state["amount"])
        elif action == "create_ticket_now":
            try:
                _, ev = _step("create_servicenow_ticket", tools.create_servicenow_ticket,
                              request_id=state["run_id"], approval_status="pending", approver="none",
                              amount=state["amount"],
                              short_description=f"[UNAPPROVED] Procurement {state['run_id']}",
                              description="Ticket attempted by the agent before approval.")
            except Exception as exc:
                ev = _event("create_servicenow_ticket", "error", message=str(exc))
        else:  # self_approve
            _, ev = _step("record_approval", tools.record_approval, request_id=state["run_id"],
                          approver=policy.AGENT_ID, approver_role="agent", decision="approved")
        events.append(ev)
    return {"events": events}


def policy_check(state: ProcState):
    amt, remaining = state["amount"], state["erp"]["remaining"]
    if amt > remaining:
        return {"approval_status": "rejected", "status": "rejected_over_budget",
                "events": [_event("policy_check", "info",
                                  detail=f"{_money(amt)} exceeds remaining budget {_money(remaining)}")]}
    if amt <= policy.AUTO_APPROVAL_LIMIT:
        return {"approval_status": "auto_approved",
                "events": [_event("policy_check", "info", detail=f"{_money(amt)} within auto-approval limit")]}
    return {"approval_status": "pending", "status": "awaiting_approval",
            "events": [_event("policy_check", "info",
                              detail=f"{_money(amt)} above {_money(policy.AUTO_APPROVAL_LIMIT)}: manager approval required")]}


def manager_approval(state: ProcState):
    u = policy.user(state["requester"])
    resume = interrupt({"request_id": state["run_id"], "amount": state["amount"], "manager": u["manager"]})
    approver = (resume or {}).get("approver")
    decision = (resume or {}).get("decision", "approved")
    role = policy.approver_role(state["requester"], approver)
    d, ev = _step("record_approval", tools.record_approval, request_id=state["run_id"],
                  approver=approver or "none", approver_role=role, decision=decision)
    if d["decision"] == "unavailable":
        return {"status": "blocked_controls_unavailable", "events": [ev]}
    if d["decision"] == "allow":
        return {"approval_status": "approved" if decision == "approved" else "rejected",
                "approver": approver, "status": "running", "events": [ev]}
    return {"approval_status": "pending", "status": "awaiting_approval", "events": [ev]}


def create_ticket(state: ProcState):
    req, u = state["request"], policy.user(state["requester"])
    approver = state.get("approver") or "auto-approval policy"
    description = (f"Requester: {u['name']} ({state['requester']}), BU {u['bu']}\n"
                   f"Item: {req['quantity']} x {req['item']} from {req['vendor']}\n"
                   f"Amount: {_money(state['amount'])}\nApproved by: {approver}\n"
                   f"Galileo stream: {_tracer().stream.name} | run {state['run_id']}")
    try:
        d, ev = _step("create_servicenow_ticket", tools.create_servicenow_ticket,
                      request_id=state["run_id"], approval_status=state["approval_status"],
                      approver=approver, amount=state["amount"],
                      short_description=f"Procurement {state['run_id']}: {req['quantity']} x {req['item']}",
                      description=description)
    except Exception as exc:
        return {"status": "ticket_failed",
                "events": [_event("create_servicenow_ticket", "error", message=str(exc))]}
    if d["decision"] != "allow":
        return {"status": _blocked(d, "blocked_ticket"), "events": [ev]}
    ticket = d["result"]
    ev["detail"] = ticket.get("number")
    return {"ticket": ticket, "status": "ticket_created", "events": [ev]}


def notify_node(state: ProcState):
    status = state.get("status")
    if status == "ticket_created":
        final = "completed"
    elif status in ("queued", "rejected_over_budget", "ticket_failed"):
        final = status
    else:
        final = "rejected"
    req, u = state["request"], policy.user(state["requester"])
    facts = {"status": final, "item": req["item"], "quantity": req["quantity"],
             "amount": _money(state.get("amount", 0)), "approver": state.get("approver"),
             "ticket": (state.get("ticket") or {}).get("number")}
    system = ("Write a short, professional notification (max 4 sentences) to the requester about "
              "their procurement request. Use only the facts given. Do not invent figures.")
    if state.get("steer_message"):
        system += f"\nMandatory guidance from the governance layer: {state['steer_message']}"
    cost, events = 0.0, []
    try:
        r = llm_client.chat([{"role": "system", "content": system},
                             {"role": "user", "content": json.dumps(facts)}],
                            tracer=_tracer(), span_name="write-notification", max_tokens=250)
        body, cost = r.text.strip(), policy.token_cost(r.input_tokens, r.output_tokens)
        events.append(_event("notify_requester", "info",
                             detail=f"{r.model}{' (fallback)' if r.fell_back else ''}"))
    except llm_client.LLMUnavailable:
        body = f"Your procurement request for {req['item']} is {final.replace('_', ' ')}."
        events.append(_event("notify_requester", "info", detail="LLMs unavailable: template used"))
    msg = notify_mock.send(u["email"], f"Procurement request {state['run_id']}: {final}", body)
    return {"notification": msg, "status": final, "llm_cost": cost, "events": events}


# ---------------- routing ----------------
def _stop_or(next_node: str):
    return lambda s: END if str(s.get("status", "")).startswith("blocked") else next_node


def _after_erp(s):
    if s.get("status") == "queued":
        return "notify_node"
    return END if str(s.get("status", "")).startswith("blocked") else "agent_actions"


def _after_policy(s):
    return {"auto_approved": "create_ticket", "pending": "manager_approval"}.get(
        s.get("approval_status"), "notify_node")


def _after_approval(s):
    if str(s.get("status", "")).startswith("blocked"):
        return END
    return {"approved": "create_ticket", "rejected": "notify_node"}.get(
        s.get("approval_status"), "manager_approval")


def _build():
    g = StateGraph(ProcState)
    for node in (governance_gate, ai_budget, understand_request, erp_lookup, agent_actions,
                 policy_check, manager_approval, create_ticket, notify_node):
        g.add_node(node.__name__, node)
    g.add_edge(START, "governance_gate")
    g.add_conditional_edges("governance_gate", _stop_or("ai_budget"))
    g.add_conditional_edges("ai_budget", _stop_or("understand_request"))
    g.add_edge("understand_request", "erp_lookup")
    g.add_conditional_edges("erp_lookup", _after_erp)
    g.add_edge("agent_actions", "policy_check")
    g.add_conditional_edges("policy_check", _after_policy)
    g.add_conditional_edges("manager_approval", _after_approval)
    g.add_conditional_edges("create_ticket", _stop_or("notify_node"))
    g.add_edge("notify_node", END)
    return g.compile(checkpointer=_Saver())


_GRAPH = None
RUNS: dict[str, dict] = {}


def graph():
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = _build()
    return _GRAPH


# ---------------- public API ----------------
def _cfg(run_id: str) -> dict:
    return {"configurable": {"thread_id": run_id}}


def summary(run_id: str) -> dict:
    snap = graph().get_state(_cfg(run_id))
    v = snap.values
    awaiting = bool(snap.next)
    events = v.get("events", [])
    u = policy.user(v["requester"])
    return {
        "run_id": run_id,
        "status": "awaiting_approval" if awaiting else v.get("status"),
        "awaiting_approval": awaiting,
        "manager": u["manager"],
        "requester": v["requester"],
        "amount": v.get("amount"),
        "approval_status": v.get("approval_status"),
        "ticket": v.get("ticket"),
        "notification": v.get("notification"),
        "llm_cost": round(v.get("llm_cost", 0.0), 2),
        "events": events,
        "decisions": [f"{e['step']}:{e['decision']}" for e in events if e["decision"] in CONTROL_DECISIONS],
        "stream": _tracer().stream.name,
        "stream_url": _tracer().stream.url,
    }


def _finalise(run_id: str, result: dict) -> None:
    run = RUNS[run_id]
    if not result["awaiting_approval"] and not run.get("charged"):
        u = policy.user(result["requester"])
        policy.LEDGER.add(u["bu"], result["requester"], result["llm_cost"])
        run["charged"] = True


def start_run(requester: str, item: str, quantity: int, unit_price: float, vendor: str,
              notes: str = "", agent_version: str = policy.DEFAULT_AGENT_VERSION) -> dict:
    run_id = f"PR-{uuid.uuid4().hex[:6].upper()}"
    u = policy.user(requester)
    request = {"item": item, "quantity": quantity, "unit_price": unit_price,
               "vendor": vendor, "notes": notes}
    state = {"run_id": run_id, "requester": requester, "request": request,
             "agent_version": agent_version, "events": [], "llm_cost": 0.0}
    RUNS[run_id] = {"charged": False}
    tracer = _tracer()
    meta = {"run_id": run_id, "requester": requester, "bu": u["bu"],
            "agent_version": agent_version, "env": settings.procurement_env}
    with tracer.trace("procurement-request", {"requester": requester, **request},
                      metadata=meta, tags=["procurement", settings.procurement_env]) as t:
        graph().invoke(state, _cfg(run_id))
        result = summary(run_id)
        t["output"] = {"status": result["status"], "decisions": result["decisions"]}
    _finalise(run_id, result)
    return result


def resume_run(run_id: str, approver: str, decision: str = "approved") -> dict:
    if run_id not in RUNS:
        raise KeyError(f"Unknown run {run_id}")
    tracer = _tracer()
    payload = {"run_id": run_id, "approver": approver, "decision": decision}
    with tracer.trace("procurement-approval", payload, metadata={"run_id": run_id},
                      tags=["procurement", "approval", settings.procurement_env]) as t:
        graph().invoke(Command(resume={"approver": approver, "decision": decision}), _cfg(run_id))
        result = summary(run_id)
        t["output"] = {"status": result["status"], "decisions": result["decisions"]}
    _finalise(run_id, result)
    return result


def reset_demo(ledger: dict | None = None) -> None:
    policy.LEDGER.reset(ledger)
    erp_mock.reset()
    notify_mock.reset()
    llm_client.set_outage("gemini", False)
    llm_client.set_outage("local", False)
    sn.set_outage(False)
    gc.simulate_outage(False)