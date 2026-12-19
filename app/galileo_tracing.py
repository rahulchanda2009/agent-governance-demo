"""
Galileo tracing, with one tracer per stream:
procurement-dev, procurement-prod and federated.

Tracing is fail-safe: a Galileo error is printed but never breaks the demo.
Traces are serialised with a lock, because one Galileo logger tracks one active trace.

Use-case tagging: if a use case (P1-P8, F1-F3, ADHOC) is active for the request
(see app/use_cases.py), each trace is placed in that use case's session and gets
a prefixed name, use-case tags and use-case metadata.
"""
import json
import re
import threading
from contextlib import contextmanager

from app import use_cases
from app.config import StreamConfig, settings


def _safe_call(fn, **kwargs):
    """Call an SDK method, dropping keyword arguments this SDK version doesn't accept."""
    for _ in range(8):
        try:
            return fn(**kwargs)
        except TypeError as exc:
            match = re.search(r"unexpected keyword argument '(\w+)'", str(exc))
            if match and match.group(1) in kwargs:
                kwargs.pop(match.group(1))
                continue
            raise
    return fn(**kwargs)


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


def _meta(values: dict | None) -> dict:
    """Galileo metadata values must be strings."""
    return {str(k): _text(v) for k, v in (values or {}).items() if v is not None}


class DemoTracer:
    def __init__(self, stream: StreamConfig):
        self.stream = stream
        self.demo = stream.key.split("-")[0]  # procurement | federated
        self.enabled = bool(settings.galileo_api_key)
        self.error: str | None = None
        self._logger = None
        self._lock = threading.RLock()

    @property
    def logger(self):
        if self._logger is None and self.enabled:
            try:
                from galileo import GalileoLogger
                self._logger = GalileoLogger(project=settings.galileo_project,
                                             log_stream=self.stream.name)
                print(f"Galileo tracing on: {settings.galileo_project}/{self.stream.name}")
            except Exception as exc:
                self.enabled = False
                self.error = f"{type(exc).__name__}: {exc}"
                print(f"[galileo:{self.stream.key}] tracing disabled: {self.error}")
        return self._logger

    def _do(self, method: str, **kwargs):
        lg = self.logger
        if lg is None:
            return None
        try:
            return _safe_call(getattr(lg, method), **kwargs)
        except Exception as exc:
            print(f"[galileo:{self.stream.key}] {method} failed: {type(exc).__name__}: {exc}")
            return None

    # ---------------- sessions ----------------
    def _enter_session(self, uc: "use_cases.UseCase") -> None:
        """Reuses the use case's session on this stream, or starts a new one."""
        lg = self.logger
        if lg is None:
            return
        sid = uc.session_ids.get(self.stream.key)
        if sid and hasattr(lg, "set_session"):
            self._do("set_session", session_id=sid)
            return
        if not hasattr(lg, "start_session"):
            return
        result = self._do("start_session", name=uc.session_name, external_id=uc.external_id)
        sid = result or getattr(lg, "session_id", None)
        if sid:
            uc.session_ids[self.stream.key] = str(sid)

    def _leave_session(self) -> None:
        """Detaches the logger so untagged traces don't land in the last use case's session."""
        lg = self.logger
        if lg is not None and hasattr(lg, "clear_session"):
            self._do("clear_session")

    # ---------------- traces ----------------
    @contextmanager
    def trace(self, name: str, input, metadata: dict | None = None, tags: list | None = None):
        """
        Usage:
            with tracer.trace("procurement-request", payload) as t:
                ...
                t["output"] = final_result
        """
        with self._lock:
            holder = {"output": None}
            uc = use_cases.current() or use_cases.detect(self.demo, input)
            if uc is not None:
                name = uc.trace_name(name)
                tags = uc.tags(tags)
                metadata = {**uc.metadata(), **(metadata or {})}
                self._enter_session(uc)
            self._do("start_trace", input=_text(input), name=name,
                     metadata=_meta(metadata), tags=tags or [])
            try:
                yield holder
            except Exception as exc:
                if holder["output"] is None:
                    holder["output"] = {"error": f"{type(exc).__name__}: {exc}"}
                raise
            finally:
                self._end_trace(holder["output"])
                if uc is not None:
                    self._leave_session()

    def _end_trace(self, output) -> None:
        lg = self.logger
        if lg is None:
            return
        try:
            _safe_call(lg.conclude, output=_text(output), conclude_all=True)
        except Exception as exc:
            print(f"[galileo:{self.stream.key}] conclude failed: {type(exc).__name__}: {exc}")
        self.flush()

    # ---------------- spans ----------------
    def start_workflow(self, name: str, input, metadata: dict | None = None) -> None:
        self._do("add_workflow_span", input=_text(input), name=name, metadata=_meta(metadata))

    def end_span(self, output) -> None:
        self._do("conclude", output=_text(output))

    def add_llm(self, input, output, model: str, name: str = "llm",
                input_tokens: int | None = None, output_tokens: int | None = None,
                duration_ns: int | None = None, metadata: dict | None = None,
                status_code: int | None = None) -> None:
        total = (input_tokens or 0) + (output_tokens or 0) if input_tokens is not None else None
        self._do("add_llm_span", input=input, output=_text(output), model=model, name=name,
                 num_input_tokens=input_tokens, num_output_tokens=output_tokens,
                 total_tokens=total, duration_ns=duration_ns,
                 metadata=_meta(metadata), status_code=status_code)

    def add_tool(self, name: str, input, output, duration_ns: int | None = None,
                 metadata: dict | None = None, status_code: int | None = None) -> None:
        self._do("add_tool_span", input=_text(input), output=_text(output), name=name,
                 duration_ns=duration_ns, metadata=_meta(metadata), status_code=status_code)

    def flush(self) -> None:
        self._do("flush")


_tracers: dict[str, DemoTracer] = {}


def get_tracer(demo: str) -> DemoTracer:
    """demo: 'procurement' (active dev/prod stream), 'procurement-dev', 'procurement-prod' or 'federated'."""
    stream = settings.stream(demo)
    if stream.key not in _tracers:
        _tracers[stream.key] = DemoTracer(stream)
    return _tracers[stream.key]


def flush_all() -> None:
    for tracer in _tracers.values():
        tracer.flush()