"""
Central configuration for the Agent Governance demo.
All values come from .env. Variables set on the command line take priority.
"""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env", override=False)


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _list(name: str) -> list[str]:
    return [item.strip() for item in _env(name).split(",") if item.strip()]


@dataclass(frozen=True)
class StreamConfig:
    key: str          # procurement-dev | procurement-prod | federated
    name: str         # Galileo log stream name
    stream_id: str    # Galileo agent stream ID
    agent_name: str   # Agent Control agent name
    url: str          # Deep link to the stream in the Galileo console


class Settings:
    def __init__(self) -> None:
        # LLM: Gemini (primary)
        self.gemini_api_key = _env("GEMINI_API_KEY")
        self.gemini_model = _env("GEMINI_MODEL", "gemini-3.5-flash")
        self.gemini_fallback_models = _list("GEMINI_FALLBACK_MODELS")
        self.gemini_timeout_ms = _int("GEMINI_TIMEOUT_MS", 60000)
        self.gemini_disable_thinking = _bool("GEMINI_DISABLE_THINKING", True)

        # LLM: local Llama (fallback)
        self.llm_fallback_to_local = _bool("LLM_FALLBACK_TO_LOCAL", True)
        self.lmstudio_base_url = _env("LMSTUDIO_BASE_URL", "http://localhost:1234/v1")
        self.lmstudio_api_key = _env("LMSTUDIO_API_KEY", "lm-studio")
        self.lmstudio_model = _env("LMSTUDIO_MODEL", "meta-llama-3.1-8b-instruct")

        # Galileo
        self.galileo_api_key = _env("GALILEO_API_KEY")
        self.galileo_console_url = _env("GALILEO_CONSOLE_URL").rstrip("/")
        self.galileo_org = _env("GALILEO_ORG", "splunkse")
        self.galileo_project = _env("GALILEO_PROJECT")
        self.galileo_project_id = _env("GALILEO_PROJECT_ID")

        # Procurement environment (dev | prod), switchable at runtime
        env = _env("PROCUREMENT_ENV", "dev").lower()
        self.procurement_env = env if env in ("dev", "prod") else "dev"

        # Agent Control
        self.agent_control_enabled = _bool("AGENT_CONTROL_ENABLED", True)
        self.agent_control_url = _env("AGENT_CONTROL_URL")
        self.procurement_agent_name = _env("AGENT_CONTROL_PROCUREMENT_AGENT_NAME", "procurement-agent")
        self.federated_agent_name = _env("AGENT_CONTROL_FEDERATED_AGENT_NAME", "federated-agent")

        # Streams
        self.streams = {
            "procurement-dev": self._stream(
                "procurement-dev", "GALILEO_PROCUREMENT_DEV_STREAM", "procurement-dev",
                "GALILEO_PROCUREMENT_DEV_STREAM_ID", self.procurement_agent_name),
            "procurement-prod": self._stream(
                "procurement-prod", "GALILEO_PROCUREMENT_PROD_STREAM", "procurement-prod",
                "GALILEO_PROCUREMENT_PROD_STREAM_ID", self.procurement_agent_name),
            "federated": self._stream(
                "federated", "GALILEO_FEDERATED_STREAM", "federated-analyst",
                "GALILEO_FEDERATED_STREAM_ID", self.federated_agent_name),
        }

        # ServiceNow
        self.servicenow_instance = _env("SERVICENOW_INSTANCE").rstrip("/")
        self.servicenow_user = _env("SERVICENOW_USER")
        self.servicenow_password = os.getenv("SERVICENOW_PASSWORD", "")

        # Federated plug-in points (external agents)
        self.planner_mode = _env("PLANNER_MODE", "local").lower()
        self.planner_endpoint = _env("PLANNER_ENDPOINT")
        self.report_mode = _env("REPORT_MODE", "local").lower()
        self.report_endpoint = _env("REPORT_ENDPOINT")
        self.remote_protocol = _env("REMOTE_PROTOCOL", "http").lower()

        # Server
        self.app_host = _env("APP_HOST", "127.0.0.1")
        self.app_port = _int("APP_PORT", 8010)

    def _stream(self, key, name_var, default_name, id_var, agent_name) -> StreamConfig:
        stream_id = _env(id_var)
        url = ""
        if self.galileo_console_url and self.galileo_project_id and stream_id:
            url = (f"{self.galileo_console_url}/{self.galileo_org}/project/"
                   f"{self.galileo_project_id}/agent-streams/{stream_id}")
        return StreamConfig(key, _env(name_var, default_name), stream_id, agent_name, url)

    def stream(self, demo: str) -> StreamConfig:
        """Resolve 'procurement' to the active dev/prod stream; accept explicit keys too."""
        if demo == "procurement":
            return self.streams[f"procurement-{self.procurement_env}"]
        if demo in self.streams:
            return self.streams[demo]
        raise KeyError(f"Unknown demo or stream: {demo}")

    @property
    def servicenow_configured(self) -> bool:
        return bool(self.servicenow_instance and self.servicenow_user and self.servicenow_password)

    def warnings(self) -> list[str]:
        issues = []
        if not self.gemini_api_key:
            issues.append("GEMINI_API_KEY is empty: Gemini calls will be skipped.")
        if not self.galileo_api_key:
            issues.append("GALILEO_API_KEY is empty: tracing is disabled.")
        for stream in self.streams.values():
            if not stream.stream_id:
                issues.append(f"Stream ID missing for {stream.key}.")
        if not self.servicenow_configured:
            issues.append("ServiceNow settings incomplete.")
        return issues

    def public_summary(self) -> dict:
        """Settings safe to show in the UI (no secrets)."""
        return {
            "llm_primary": self.gemini_model,
            "llm_fallbacks": self.gemini_fallback_models
            + ([self.lmstudio_model] if self.llm_fallback_to_local else []),
            "galileo_project": self.galileo_project,
            "procurement_env": self.procurement_env,
            "streams": {
                key: {"name": s.name, "agent": s.agent_name, "url": s.url}
                for key, s in self.streams.items()
            },
            "agent_control_enabled": self.agent_control_enabled,
            "servicenow_instance": self.servicenow_instance,
            "planner_mode": self.planner_mode,
            "report_mode": self.report_mode,
            "warnings": self.warnings(),
        }


settings = Settings()