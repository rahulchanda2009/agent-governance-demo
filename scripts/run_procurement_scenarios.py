"""
Run procurement scenarios P1-P8 against the active stream (PROCUREMENT_ENV).
Usage: python scripts/run_procurement_scenarios.py [P1 P2 ...]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import galileo_controls as gc  # noqa: E402
from app.galileo_tracing import flush_all, get_tracer  # noqa: E402
from app.procurement.scenarios import SCENARIOS, by_id, run_scenario  # noqa: E402


def main():
    status = gc.init_for("procurement")
    stream = get_tracer("procurement").stream
    print(f"\nStream: {stream.name} | Agent: {stream.agent_name} | Controls ready: {status['ready']}\n")

    chosen = [by_id(x) for x in sys.argv[1:]] or SCENARIOS
    rows = []
    for s in chosen:
        print(f"Running {s['id']}: {s['title']} ...")
        try:
            rows.append(run_scenario(s))
        except Exception as exc:
            rows.append({"id": s["id"], "title": s["title"], "passed": False,
                         "error": f"{type(exc).__name__}: {exc}"})
    flush_all()

    print("\n" + "=" * 100)
    print(f"{'ID':<4} {'Result':<7} {'Final status':<30} Galileo decisions")
    print("-" * 100)
    for r in rows:
        if "error" in r:
            print(f"{r['id']:<4} {'ERROR':<7} {r['error']}")
            continue
        res = r["result"]
        ticket = (res.get("ticket") or {}).get("number") or ""
        print(f"{r['id']:<4} {'PASS' if r['passed'] else 'CHECK':<7} "
              f"{(res['status'] or '') + (' ' + ticket if ticket else ''):<30} {', '.join(res['decisions'])}")
        if not r["passed"]:
            print(f"     expected: {', '.join(r['expected'])} -> {r['final']}")
            for e in res["events"]:
                if e["decision"] in ("deny", "steer", "unavailable", "error"):
                    print(f"     {e['step']}: {e['decision']} {e.get('control') or ''} {e.get('message') or ''}")
    print("=" * 100)
    print(f"{sum(1 for r in rows if r.get('passed'))}/{len(rows)} scenarios passed")
    print(f"Stream: {stream.url}")


if __name__ == "__main__":
    main()