"""
Use-case tagging (P1-P8, F1-F3) for Galileo sessions and traces.

The active use case is held in a context variable for the current request.
DemoTracer.trace() reads it and applies the session name, trace name prefix,
tags and metadata, so call sites in the graphs do not need to change.

Resolution order (option 3):
  1. explicit  - scenario ID passed by the endpoint or scenario runner
  2. detected  - request matches exactly one scenario definition
  3. adhoc     - no unique match (ambiguous candidates are kept in metadata)
"""
import contextvars
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime

ADHOC_ID = "ADHOC"
ADHOC_TITLES = {"procurement": "Custom procurement request", "federated": "Custom analyst question"}

_current: contextvars.ContextVar["UseCase | None"] = contextvars.ContextVar("use_case", default=None)
_runs: dict[str, "UseCase"] = {}
_runs_lock = threading.Lock()


@dataclass
class UseCase:
    id: str
    title: str
    source: str  # explicit | detected | adhoc
    demo: str    # procurement | federated
    candidates: list[str] = field(default_factory=list)
    started: datetime = field(default_factory=datetime.now)
    session_ids: dict[str, str] = field(default_factory=dict)  # stream key -> Galileo session ID

    @property
    def session_name(self) -> str:
        return f"{self.id} · {self.title} · {self.started:%d %b %H:%M}"

    @property
    def external_id(self) -> str:
        return f"{self.id}-{self.started:%Y%m%d-%H%M%S}"

    def trace_name(self, name: str) -> str:
        prefix = f"{self.id} | "
        return name if name.startswith(prefix) else f"{prefix}{name}"

    def tags(self, extra: list | None = None) -> list[str]:
        kind = "adhoc" if self.source == "adhoc" else "scenario"
        return list(dict.fromkeys([self.id, self.demo, kind, *(extra or [])]))

    def metadata(self) -> dict:
        meta = {
            "use_case_id": self.id,
            "use_case": self.title,
            "use_case_source": self.source,
            "session_name": self.session_name,
        }
        if self.candidates:
            meta["use_case_candidates"] = ",".join(self.candidates)
        return meta

    def summary(self) -> dict:
        return {"id": self.id, "title": self.title, "source": self.source,
                "session_name": self.session_name}


# ---------------- context ----------------
def current() -> "UseCase | None":
    return _current.get()


@contextmanager
def activate(uc: "UseCase | None"):
    """Makes uc the active use case for this request. None is a no-op."""
    if uc is None:
        yield None
        return
    token = _current.set(uc)
    try:
        yield uc
    finally:
        _current.reset(token)


# ---------------- run registry (links live approvals back to the use case) ----------------
def register_run(run_id: str | None, uc: "UseCase | None") -> None:
    if run_id and uc:
        with _runs_lock:
            _runs[str(run_id)] = uc


def for_run(run_id: str) -> "UseCase | None":
    with _runs_lock:
        return _runs.get(str(run_id))


# ---------------- construction ----------------
def from_scenario(s: dict, demo: str, source: str = "explicit") -> UseCase:
    return UseCase(id=s["id"].upper(), title=s["title"], source=source, demo=demo)


def adhoc(demo: str, candidates: list[str] | None = None) -> UseCase:
    return UseCase(id=ADHOC_ID, title=ADHOC_TITLES.get(demo, "Custom run"),
                   source="adhoc", demo=demo, candidates=candidates or [])


def resolve(demo: str, scenario_id: str | None, payload) -> UseCase:
    """Explicit ID first, then unique detection, then ADHOC. Unknown explicit IDs raise KeyError."""
    if scenario_id:
        for s in _scenarios(demo):
            if s["id"].lower() == scenario_id.strip().lower():
                return from_scenario(s, demo, "explicit")
        raise KeyError(f"Unknown scenario {scenario_id}")
    matches = _match(demo, payload)
    if len(matches) == 1:
        return from_scenario(matches[0], demo, "detected")
    return adhoc(demo, [s["id"] for s in matches])


def detect(demo: str, payload) -> "UseCase | None":
    """Unique match only. Used by the tracer when no use case is active."""
    try:
        matches = _match(demo, payload)
    except Exception:
        return None
    return from_scenario(matches[0], demo, "detected") if len(matches) == 1 else None


# ---------------- matching ----------------
def _scenarios(demo: str) -> list[dict]:
    try:
        if demo == "procurement":
            from app.procurement import scenarios as mod
        elif demo == "federated":
            from app.federated import scenarios as mod
        else:
            return []
        return list(mod.SCENARIOS)
    except Exception:
        return []


def _clean(value) -> str:
    return " ".join(str(value or "").split()).lower()


def _proc_key(r: dict) -> tuple:
    from app.procurement import policy
    r = {"notes": "", "agent_version": policy.DEFAULT_AGENT_VERSION, **r}
    return (
        _clean(r.get("requester")),
        _clean(r.get("item")),
        int(r.get("quantity") or 0),
        round(float(r.get("unit_price") or 0), 2),
        _clean(r.get("vendor")),
        _clean(r.get("notes")),
        _clean(r.get("agent_version")),
    )


def _match(demo: str, payload) -> list[dict]:
    if demo == "procurement":
        if not isinstance(payload, dict):
            return []
        req = payload.get("request", payload)
        if not isinstance(req, dict) or "requester" not in req:
            return []
        key = _proc_key(req)
        return [s for s in _scenarios(demo) if _proc_key(s["request"]) == key]

    if demo == "federated":
        question = payload if isinstance(payload, str) else (
            payload.get("question") if isinstance(payload, dict) else None)
        if not question:
            return []
        q = _clean(question)
        return [s for s in _scenarios(demo) if _clean(s.get("question")) == q]

    return []