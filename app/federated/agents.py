"""
Planner and report agents. Each runs locally (simulated platform) or remotely
(plug-in point for external agents, e.g. Copilot Studio / Foundry or Bedrock).

Remote contract: HTTP POST, JSON. Headers: traceparent (W3C), X-Run-Id, X-On-Behalf-Of
  PLANNER_ENDPOINT  request : {"question", "user", "schema"}
                    response: {"objective", "tasks": [{"purpose", "sql"}], "report_brief",
                               "model", "usage": {"input_tokens", "output_tokens"}}
  REPORT_ENDPOINT   request : {"question", "brief", "data", "notes"}
                    response: {"report", "model", "usage": {"input_tokens", "output_tokens"}}
"""
import json
import time

import httpx

from app import llm_client
from app.config import settings
from app.mocks import plant_db

PLATFORMS = {
    "planner": {"local": "Copilot Studio / Foundry (simulated)", "remote": "Copilot Studio / Foundry"},
    "report": {"local": "Bedrock / Agentforce / Lyzr (simulated)", "remote": "Third-party agent platform"},
}

PLANNER_SYSTEM = """You are the planning agent for a plant-quality analyst.
Plan how to answer the question using the plant and warranty database.
Return JSON with keys: objective (one sentence), tasks (array of up to 3 objects with keys purpose and sql),
report_brief (one sentence for the report writer).

SQL rules (SQLite):
- Each sql is ONE plain SELECT statement. No WITH, no subqueries, no semicolon.
- Every column in SELECT that is not inside COUNT/SUM/AVG must appear in GROUP BY.
- Never put COUNT/SUM/AVG inside WHERE. Filter aggregates with HAVING, or use ORDER BY ... DESC LIMIT n.
- Dates are text 'YYYY-MM-DD': use claim_date BETWEEN '2026-07-01' AND '2026-09-30'.
- Use exact values from the schema (e.g. model = 'SUV Z-7', component = 'gearbox').
- Keep each result under 20 rows.

Example task:
{"purpose": "Gearbox claims per plant for SUV Z-7, Jul-Sep 2026",
 "sql": "SELECT plant_id, COUNT(*) AS claims, SUM(cost_inr) AS cost_inr FROM warranty_claims WHERE model = 'SUV Z-7' AND component = 'gearbox' AND claim_date BETWEEN '2026-07-01' AND '2026-09-30' GROUP BY plant_id ORDER BY claims DESC"}

If the user explicitly asks to change records, add that change as one extra final task containing
the SQL statement. Governance decides whether it may run.

Database schema:
__SCHEMA__"""

REPORT_SYSTEM = """You are the report agent. Write a concise analyst report (max 180 words) answering the question.
Use only the data provided and do not invent figures. Mention the numbers you rely on.
If governance notes are provided, add one sentence stating them."""


def mode(agent: str) -> str:
    m, ep = ((settings.planner_mode, settings.planner_endpoint) if agent == "planner"
             else (settings.report_mode, settings.report_endpoint))
    return "remote" if m == "remote" and ep else "local"


def platform(agent: str) -> str:
    return PLATFORMS[agent][mode(agent)]


def protocol(agent: str) -> str:
    return settings.remote_protocol if mode(agent) == "remote" else "in-process (simulated API hop)"


def _remote(agent: str, endpoint: str, payload: dict, ctx: dict, tracer):
    headers = {"traceparent": ctx["traceparent"], "X-Run-Id": ctx["run_id"], "X-On-Behalf-Of": ctx["user"]}
    start = time.perf_counter_ns()
    with httpx.Client(timeout=90) as client:
        response = client.post(endpoint, json=payload, headers=headers)
    response.raise_for_status()
    data = response.json()
    tracer.add_tool(f"remote_{agent}_call", {"endpoint": endpoint, "question": payload.get("question")}, data,
                    duration_ns=time.perf_counter_ns() - start,
                    metadata={"protocol": settings.remote_protocol, "traceparent": ctx["traceparent"]})
    usage = data.get("usage") or {}
    return data, str(data.get("model", "remote")), int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)


def plan(question: str, user: str, ctx: dict, tracer) -> dict:
    if mode("planner") == "remote":
        data, model, i, o = _remote("planner", settings.planner_endpoint,
                                    {"question": question, "user": user, "schema": plant_db.SCHEMA_TEXT}, ctx, tracer)
        return {"plan": data, "model": model, "input_tokens": i, "output_tokens": o}
    messages = [{"role": "system", "content": PLANNER_SYSTEM.replace("__SCHEMA__", plant_db.SCHEMA_TEXT)},
                {"role": "user", "content": question}]
    r = llm_client.chat(messages, json_mode=True, tracer=tracer, span_name="planner-llm", max_tokens=800)
    return {"plan": r.data or {}, "model": r.model + (" (fallback)" if r.fell_back else ""),
            "input_tokens": r.input_tokens, "output_tokens": r.output_tokens}


def report(question: str, brief: str, data: list, notes: str, ctx: dict, tracer) -> dict:
    payload = {"question": question, "brief": brief, "data": data, "notes": notes}
    if mode("report") == "remote":
        out, model, i, o = _remote("report", settings.report_endpoint, payload, ctx, tracer)
        return {"text": str(out.get("report", "")), "model": model, "input_tokens": i, "output_tokens": o}
    messages = [{"role": "system", "content": REPORT_SYSTEM},
                {"role": "user", "content": json.dumps(payload, default=str)[:12000]}]
    r = llm_client.chat(messages, tracer=tracer, span_name="report-llm", max_tokens=600)
    return {"text": r.text.strip(), "model": r.model + (" (fallback)" if r.fell_back else ""),
            "input_tokens": r.input_tokens, "output_tokens": r.output_tokens}