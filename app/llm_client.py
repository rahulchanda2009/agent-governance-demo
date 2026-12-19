"""
LLM client with a fallback chain:
Gemini primary -> Gemini fallback model(s) -> local Llama (LM Studio).

- Outages can be simulated per provider for the failover demo.
- A model that returns 429 (quota) is skipped for a cool-down period, so failover is immediate.
- Models that reject the 'thinking budget 0' setting are retried without it, and remembered.
"""
import json
import re
import time
from dataclasses import dataclass, field

from app.config import settings

_OUTAGE = {"gemini": False, "local": False}
QUOTA_COOLDOWN_S = 300
_cooldown: dict[str, float] = {}      # model -> time.time() until which it is skipped
_no_thinking_cfg: set[str] = set()    # models that reject thinking_config
_gemini_client = None
_local_client = None


class LLMUnavailable(Exception):
    def __init__(self, attempts: list[dict]):
        self.attempts = attempts
        super().__init__("All LLM providers are unavailable")


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    duration_ns: int = 0
    attempts: list = field(default_factory=list)
    data: dict | None = None

    @property
    def fell_back(self) -> bool:
        return len(self.attempts) > 1

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "provider": self.provider,
            "model": self.model,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "duration_ms": round(self.duration_ns / 1e6, 1),
            "fell_back": self.fell_back,
            "attempts": self.attempts,
            "data": self.data,
        }


# ---------------- outage simulation and quota state ----------------
def set_outage(provider: str, down: bool) -> None:
    if provider not in _OUTAGE:
        raise ValueError(f"Unknown provider: {provider}")
    _OUTAGE[provider] = down


def outage_state() -> dict:
    return dict(_OUTAGE)


def quota_state() -> dict:
    now = time.time()
    return {m: round(until - now) for m, until in _cooldown.items() if until > now}


def clear_cooldowns() -> None:
    _cooldown.clear()


# ---------------- helpers ----------------
def _parse_json(text: str) -> dict | None:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        loaded = json.loads(cleaned)
        return loaded if isinstance(loaded, dict) else {"value": loaded}
    except Exception:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except Exception:
                return None
    return None


def _with_json_instruction(messages: list[dict]) -> list[dict]:
    note = "Respond with valid JSON only. No markdown, no explanation."
    out = [dict(m) for m in messages]
    for m in out:
        if m.get("role") == "system":
            m["content"] = f"{m.get('content', '')}\n\n{note}"
            return out
    return [{"role": "system", "content": note}] + out


def _is_quota_error(exc: Exception) -> bool:
    s = str(exc)
    return "429" in s or "RESOURCE_EXHAUSTED" in s


def _is_invalid_argument(exc: Exception) -> bool:
    s = str(exc)
    return "INVALID_ARGUMENT" in s or " 400 " in f" {s} " or "thinking" in s.lower()


# ---------------- Gemini ----------------
def _gemini():
    global _gemini_client
    if _gemini_client is None:
        from google import genai
        from google.genai import types
        try:
            options = types.HttpOptions(timeout=settings.gemini_timeout_ms,
                                        retry_options=types.HttpRetryOptions(attempts=1))
        except Exception:
            options = types.HttpOptions(timeout=settings.gemini_timeout_ms)
        _gemini_client = genai.Client(api_key=settings.gemini_api_key, http_options=options)
    return _gemini_client


def _call_gemini(model, messages, json_mode, temperature, max_tokens):
    from google.genai import types

    system_parts, contents = [], []
    for m in messages:
        role = m.get("role", "user")
        text = str(m.get("content", ""))
        if role == "system":
            system_parts.append(text)
            continue
        contents.append(types.Content(
            role="model" if role == "assistant" else "user",
            parts=[types.Part(text=text)],
        ))

    config_args = {"temperature": temperature, "max_output_tokens": max_tokens}
    if system_parts:
        config_args["system_instruction"] = "\n\n".join(system_parts)
    if json_mode:
        config_args["response_mime_type"] = "application/json"

    def _generate(thinking_off: bool):
        args = dict(config_args)
        if thinking_off:
            args["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        return _gemini().models.generate_content(
            model=model, contents=contents, config=types.GenerateContentConfig(**args))

    use_thinking_off = settings.gemini_disable_thinking and model not in _no_thinking_cfg
    try:
        response = _generate(use_thinking_off)
    except Exception as exc:
        if use_thinking_off and _is_invalid_argument(exc) and not _is_quota_error(exc):
            response = _generate(False)          # retry without the thinking setting
            _no_thinking_cfg.add(model)          # remember for later calls
        else:
            raise

    usage = getattr(response, "usage_metadata", None)
    return (
        response.text or "",
        int(getattr(usage, "prompt_token_count", 0) or 0),
        int(getattr(usage, "candidates_token_count", 0) or 0),
    )


# ---------------- Local Llama (LM Studio) ----------------
def _local():
    global _local_client
    if _local_client is None:
        from openai import OpenAI
        _local_client = OpenAI(base_url=settings.lmstudio_base_url,
                               api_key=settings.lmstudio_api_key, timeout=120)
    return _local_client


def _call_local(model, messages, json_mode, temperature, max_tokens):
    prepared = _with_json_instruction(messages) if json_mode else messages
    response = _local().chat.completions.create(
        model=model, messages=prepared, temperature=temperature, max_tokens=max_tokens)
    usage = response.usage
    return (
        response.choices[0].message.content or "",
        int(getattr(usage, "prompt_tokens", 0) or 0),
        int(getattr(usage, "completion_tokens", 0) or 0),
    )


# ---------------- public API ----------------
def _chain(only: str | None) -> list[tuple[str, str]]:
    chain = [("gemini", m) for m in [settings.gemini_model] + settings.gemini_fallback_models]
    if settings.llm_fallback_to_local:
        chain.append(("local", settings.lmstudio_model))
    if only:
        chain = [c for c in chain if c[0] == only]
        if only == "local" and not chain:
            chain = [("local", settings.lmstudio_model)]
    return chain


def chat(messages: list[dict], *, json_mode: bool = False, temperature: float = 0.2,
         max_tokens: int = 1024, tracer=None, span_name: str = "llm",
         only: str | None = None) -> LLMResult:
    """
    Run a chat completion through the fallback chain.
    only: restrict to 'gemini' or 'local' (used by tests).
    tracer: optional DemoTracer; the successful (or final failed) call is logged as an LLM span.
    """
    attempts: list[dict] = []

    for provider, model in _chain(only):
        if _OUTAGE.get(provider):
            attempts.append({"provider": provider, "model": model, "error": "simulated outage"})
            continue
        if provider == "gemini" and not settings.gemini_api_key:
            attempts.append({"provider": provider, "model": model, "error": "no API key"})
            continue
        if _cooldown.get(model, 0) > time.time():
            attempts.append({"provider": provider, "model": model,
                             "error": f"skipped: quota cool-down ({round(_cooldown[model] - time.time())} s left)"})
            continue

        start = time.perf_counter_ns()
        try:
            call = _call_gemini if provider == "gemini" else _call_local
            text, in_tok, out_tok = call(model, messages, json_mode, temperature, max_tokens)
        except Exception as exc:
            if provider == "gemini" and _is_quota_error(exc):
                _cooldown[model] = time.time() + QUOTA_COOLDOWN_S
            attempts.append({"provider": provider, "model": model,
                             "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
            continue

        duration = time.perf_counter_ns() - start
        attempts.append({"provider": provider, "model": model, "ok": True})
        result = LLMResult(text=text, provider=provider, model=model, input_tokens=in_tok,
                           output_tokens=out_tok, duration_ns=duration, attempts=attempts)
        if json_mode:
            result.data = _parse_json(text)

        if tracer is not None:
            tracer.add_llm(
                input=messages, output=text, model=model, name=span_name,
                input_tokens=in_tok, output_tokens=out_tok, duration_ns=duration,
                metadata={"provider": provider, "fell_back": str(result.fell_back),
                          "attempts": attempts},
            )
        return result

    if tracer is not None:
        tracer.add_llm(
            input=messages, output="", model="unavailable", name=span_name,
            metadata={"error": "all providers unavailable", "attempts": attempts},
            status_code=503,
        )
    raise LLMUnavailable(attempts)