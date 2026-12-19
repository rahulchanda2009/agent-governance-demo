"""
Run federated scenarios F1-F3 against the federated analyst stream.
Usage: python scripts/run_federated_scenarios.py [F1 F2 ...]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import galileo_controls as gc  # noqa: E402
from app.federated.scenarios import SCENARIOS, by_id, run_scenario  # noqa: E402
from app.galileo_tracing import flush_all, get_tracer  # noqa: E402


def main():
    status = gc.init_for("federated")
    stream = get_tracer("federated").stream
    print(f"\nStream: {stream.name} | Agent: {stream.agent_name} | Controls ready: {status['ready']}\n")

    chosen = [by_id(x) for x in sys.argv[1:]] or SCENARIOS
    rows = []
    for s in chosen:
        print(f"Running {s['id']}: {s['title']} ...")
        try:
            rows.append(run_scenario(s))
        except Exception as exc:
            rows.append({"id": s["id"], "passed": False, "error": f"{type(exc).__name__}: {exc}"})
    flush_all()

    print("\n" + "=" * 100)
    for r in rows:
        if "error" in r:
            print(f"{r['id']}  ERROR  {r['error']}")
            continue
        res = r["result"]
        print(f"{r['id']}  {'PASS' if r['passed'] else 'CHECK':<6} {res['status']:<24} {', '.join(res['decisions'])}")
        for h in res["hops"]:
            extra = f" | {h['steps']} steps" if "steps" in h else ""
            print(f"      hop {h['hop']} {h['agent']:<13} {h['model']:<34} ₹{h['cost_inr']:<6} {h['duration_ms']} ms{extra}")
        print(f"      total AI cost ₹{res['total_cost_inr']} | traceparent {res['traceparent']}")
        for e in res["events"]:
            if e["decision"] in ("deny", "unavailable", "error") or e["step"] in ("plant_db", "planner"):
                print(f"      {e['step']}: {e['decision']} {e.get('control') or ''} {e.get('message') or e.get('detail') or ''}")
        if not r["passed"]:
            print(f"      expected: {', '.join(r['expected'])} -> {r['final']}")
        print("-" * 100)
    print(f"{sum(1 for r in rows if r.get('passed'))}/{len(rows)} scenarios passed")
    print(f"Stream: {stream.url}")


if __name__ == "__main__":
    main()