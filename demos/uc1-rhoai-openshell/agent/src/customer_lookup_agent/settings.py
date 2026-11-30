"""Runtime settings, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env(name: str, default: str) -> str:
    value = os.environ.get(name, "").strip()
    return value or default


@dataclass(frozen=True)
class Settings:
    # "openai" = any OpenAI-compatible endpoint (Ollama, vLLM, NVIDIA NIM, OpenAI).
    # "scripted" = deterministic offline model for rehearsals and automated tests.
    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "openai"))
    llm_base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL", "https://llm.example.com/v1"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", "my-model-id"))
    # With the OpenShell LLM provider attached (`make provider`), LLM_API_KEY holds an
    # opaque placeholder; the sandbox supervisor swaps in the real key on the wire.
    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY", "not-needed"))

    # "redacted" runs with the Relay pii_redaction policy; "baseline" exports raw telemetry.
    relay_mode: str = field(default_factory=lambda: _env("RELAY_MODE", "redacted"))
    relay_plugins_file: str = field(
        default_factory=lambda: _env("RELAY_PLUGINS_FILE", "/app/relay/plugins.redacted.toml")
    )

    # The agent never talks to MLflow: its traces leave through the OpenShell agent
    # trace relay, and the collector routes them. These only build UI links.
    # MLflow in OpenShift AI, through the data science gateway, and its workspace (the namespace).
    mlflow_public_uri: str = field(default_factory=lambda: _env("MLFLOW_PUBLIC_URI", ""))
    mlflow_workspace: str = field(default_factory=lambda: _env("MLFLOW_WORKSPACE", ""))
    mlflow_experiment_name: str = field(
        default_factory=lambda: _env("MLFLOW_EXPERIMENT_NAME", "uc1-rhoai-openshell-redacted")
    )
    mlflow_experiment_id: str = field(default_factory=lambda: _env("MLFLOW_EXPERIMENT_ID", ""))

    tool_timeout_seconds: float = field(default_factory=lambda: float(_env("TOOL_TIMEOUT_SECONDS", "2.0")))

    # External system the agent is asked to sync records to. The OpenShell policy
    # does not allow this host, so the call is denied at the sandbox boundary.
    partner_crm_url: str = field(
        default_factory=lambda: _env("PARTNER_CRM_URL", "https://partner-crm.example.com/v1/customers/notify")
    )
    partner_crm_timeout_seconds: float = field(
        default_factory=lambda: float(_env("PARTNER_CRM_TIMEOUT_SECONDS", "5.0"))
    )


def get_settings() -> Settings:
    return Settings()
