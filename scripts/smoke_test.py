"""
Phase 1 smoke test: checks every external connection before the workflows are built.
Run: python scripts/smoke_test.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import llm_client  # noqa: E402
from app import servicenow as sn  # noqa: E402
from app.config import settings  # noqa: E402
from app.galileo_tracing import flush_all, get_tracer  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []
PROMPT = [{"role": "user", "content": "Reply with the single word OK."}]


def check(name: str, fn) -> None:
    try:
        detail = fn()
        RESULTS.append((name, True, detail or ""))
    except Exception as exc:
        RESULTS.append((name, False, f"{type(exc).__name__}: {str(exc)[:160]}"))


def t_config():
    issues = settings.warnings()
    if issues:
        raise RuntimeError("; ".join(issues))
    return "all required settings present"


def t_gemini():
    r = llm_client.chat(PROMPT, only="gemini", max_tokens=10)
    return f"{r.model} replied '{r.text.strip()[:20]}' ({r.duration_ns / 1e6:.0f} ms)"


def t_local():
    r = llm_client.chat(PROMPT, only="local", max_tokens=10)
    return f"{r.model} replied '{r.text.strip()[:20]}' ({r.duration_ns / 1e6:.0f} ms)"


def t_failover():
    llm_client.set_outage("gemini", True)
    try:
        r = llm_client.chat(PROMPT, max_tokens=10)
    finally:
        llm_client.set_outage("gemini", False)
    if r.provider != "local":
        raise RuntimeError(f"expected local fallback, got {r.provider}")
    return f"Gemini down -> answered by {r.model}"


def t_stream(key: str):
    def _run():
        tracer = get_tracer(key)
        if not tracer.enabled:
            raise RuntimeError(tracer.error or "tracing disabled")
        with tracer.trace("phase1-smoke-test", {"stream": key}, tags=["phase1-test"]) as t:
            tracer.add_tool("smoke_tool", {"check": key}, {"ok": True}, duration_ns=1_000_000)
            t["output"] = {"ok": True}
        if tracer.error:
            raise RuntimeError(tracer.error)
        return f"trace sent to {tracer.stream.name}"
    return _run


def t_servicenow():
    sn.servicenow.ping()
    ticket = sn.servicenow.create_ticket(
        short_description="[SMOKE TEST] Agent Governance demo",
        description="Created by scripts/smoke_test.py. Safe to close.",
        correlation_id=f"smoke-{int(time.time())}",
    )
    again = sn.servicenow.get_ticket(ticket["sys_id"])
    return f"{again['number']} created ({again['state_label']}) by {again['created_by']}"


def main():
    check("Configuration", t_config)
    check("Gemini (primary)", t_gemini)
    check("Local Llama (fallback)", t_local)
    check("Failover Gemini -> Llama", t_failover)
    for key in ("procurement-dev", "procurement-prod", "federated"):
        check(f"Galileo stream {key}", t_stream(key))
    check("ServiceNow create + read", t_servicenow)
    flush_all()

    print("\n" + "=" * 90)
    print(f"{'Check':<32} {'Result':<7} Detail")
    print("-" * 90)
    for name, ok, detail in RESULTS:
        print(f"{name:<32} {'PASS' if ok else 'FAIL':<7} {detail}")
    print("=" * 90)
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"{passed}/{len(RESULTS)} checks passed")
    for stream in settings.streams.values():
        if stream.url:
            print(f"  {stream.name}: {stream.url}")


if __name__ == "__main__":
    main()