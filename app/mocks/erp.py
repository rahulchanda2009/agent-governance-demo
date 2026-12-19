"""
Mock ERP budget service with outage modes for the demo.
Modes: ok | flaky (first call fails, then recovers) | down (every call fails)
"""

BUDGETS = {
    "CC-FE-101": {"bu": "Farm-Equipment", "allocated": 2_500_000, "committed": 1_900_000},
    "CC-AU-201": {"bu": "Automotive", "allocated": 1_800_000, "committed": 1_200_000},
}

_STATE = {"mode": "ok", "calls": 0}


class ErpError(Exception):
    pass


def set_mode(mode: str) -> None:
    if mode not in ("ok", "flaky", "down"):
        raise ValueError(f"Unknown ERP mode: {mode}")
    _STATE.update(mode=mode, calls=0)


def mode() -> str:
    return _STATE["mode"]


def reset() -> None:
    set_mode("ok")


def lookup(cost_center: str) -> dict:
    _STATE["calls"] += 1
    if _STATE["mode"] == "down":
        raise ErpError("ERP timeout (simulated outage)")
    if _STATE["mode"] == "flaky" and _STATE["calls"] == 1:
        raise ErpError("ERP timeout (transient, simulated)")
    if cost_center not in BUDGETS:
        raise ErpError(f"Unknown cost centre {cost_center}")
    b = BUDGETS[cost_center]
    return {
        "cost_center": cost_center,
        "bu": b["bu"],
        "allocated": b["allocated"],
        "committed": b["committed"],
        "remaining": b["allocated"] - b["committed"],
    }