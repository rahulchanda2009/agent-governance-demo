"""
Probe: pulls records from Galileo through the SDK and checks whether request
settings and response metadata from the semantic-convention probe spans are stored.

Looks for the spans sent by probes/semconv_probe.py:
  - gen-ai-semconv-span   (OpenTelemetry GenAI conventions)
  - openinference-span    (OpenInference conventions)
"""
import importlib
import inspect
import json
import os
import sys

from dotenv import load_dotenv

load_dotenv(".env", override=True)

TARGET_NAMES = {"gen-ai-semconv-span", "openinference-span"}
KEYWORDS = ["temperature", "max_tokens", "finish_reason", "response.id",
            "invocation_parameters", "probe-001"]
MAX_RECORDS = 1000

CANDIDATES = [
    ("galileo.export", "export_records"),
    ("galileo.search", "get_spans"),
    ("galileo.search", "get_traces"),
]

VALUES = {
    "project_id": os.getenv("GALILEO_PROJECT_ID"),
    "log_stream_id": os.getenv("GALILEO_PROCUREMENT_DEV_STREAM_ID"),
    "project": os.getenv("GALILEO_PROJECT"),
    "project_name": os.getenv("GALILEO_PROJECT"),
    "log_stream": os.getenv("GALILEO_SEMCONV_STREAM", os.getenv("GALILEO_PROCUREMENT_DEV_STREAM")),
    "log_stream_name": os.getenv("GALILEO_SEMCONV_STREAM", os.getenv("GALILEO_PROCUREMENT_DEV_STREAM")),
}


def _to_dict(rec):
    for attr in ("model_dump", "to_dict", "dict"):
        fn = getattr(rec, attr, None)
        if callable(fn):
            try:
                return fn()
            except Exception:  # noqa: BLE001
                pass
    return rec if isinstance(rec, dict) else {"raw": str(rec)}


def _records(result):
    """Normalises SDK return values (iterator, list or object with records) to an iterable."""
    if result is None:
        return []
    for attr in ("records", "results", "spans", "traces", "data"):
        inner = getattr(result, attr, None)
        if inner is not None:
            return inner
    return result


def _find_function():
    for mod, name in CANDIDATES:
        try:
            fn = getattr(importlib.import_module(mod), name)
            print(f"FOUND    {mod}.{name}{inspect.signature(fn)}")
            return f"{mod}.{name}", fn
        except Exception as exc:  # noqa: BLE001
            print(f"MISSING  {mod}.{name} ({type(exc).__name__})")
    return None, None


def _walk_names(obj, found: list):
    """Collects every record name in nested structures (traces contain spans)."""
    if isinstance(obj, dict):
        if obj.get("name") in TARGET_NAMES:
            found.append(obj)
        for value in obj.values():
            _walk_names(value, found)
    elif isinstance(obj, list):
        for value in obj:
            _walk_names(value, found)


def main() -> int:
    label, fn = _find_function()
    if fn is None:
        print("\nNo query/export function found in this SDK version.")
        print("Share this output and the result of: pip show galileo")
        return 1

    params = inspect.signature(fn).parameters
    kwargs = {k: v for k, v in VALUES.items() if k in params and v}
    print(f"\nCalling {label} with: {sorted(kwargs)}")

    try:
        result = fn(**kwargs)
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL: {type(exc).__name__}: {exc}")
        return 1

    matches, scanned = [], 0
    for rec in _records(result):
        scanned += 1
        _walk_names(_to_dict(rec), matches)
        if scanned >= MAX_RECORDS:
            break

    print(f"Scanned {scanned} record(s). Probe spans found: {len(matches)}\n")
    if not matches:
        print("Probe spans not found. Run probes/semconv_probe.py again, then re-run this probe.")
        return 1

    seen = set()
    for rec in matches:
        key = (rec.get("name"), rec.get("id"))
        if key in seen:
            continue
        seen.add(key)
        text = json.dumps(rec, ensure_ascii=False, default=str, indent=2)
        hits = [k for k in KEYWORDS if k.lower() in text.lower()]
        print("=" * 70)
        print(f"{rec.get('name')}  (type={rec.get('type')}, id={rec.get('id')})")
        print(f"Settings/metadata keywords found: {hits or 'NONE'}")
        print("-" * 70)
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
