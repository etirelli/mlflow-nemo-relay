"""Runtime settings, read from environment variables (`make sandboxes` sets them)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env(name: str, default: str) -> str:
    value = os.environ.get(name, "").strip()
    return value or default


@dataclass(frozen=True)
class Settings:
    # Which agent revision this process runs. UC3 keeps it fixed at "v1" (the UC2 original,
    # which attempts large and split refunds) and varies the policy instead.
    agent_version: str = field(default_factory=lambda: _env("AGENT_VERSION", "v1"))

    # The refund policy version enforced by Relay: v1, v2 or v3 (see policy.py).
    # REFUND_LIMIT is the business rule ($500 per request) used by the v2 agent prompt.
    policy_version: str = field(default_factory=lambda: _env("POLICY_VERSION", "v1"))
    refund_limit: float = field(default_factory=lambda: float(_env("REFUND_LIMIT", "500")))

    # "openai" = any OpenAI-compatible endpoint; "scripted" = deterministic offline model.
    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "openai"))
    llm_base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL", ""))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", ""))
    # With the OpenShell LLM provider attached (`make provider`), LLM_API_KEY holds an
    # opaque placeholder; the sandbox supervisor swaps in the real key on the wire.
    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY", "not-needed"))

    relay_plugins_file: str = field(
        default_factory=lambda: _env("RELAY_PLUGINS_FILE", "/app/relay/plugins.toml")
    )

    # The agent never talks to MLflow: its traces leave through the OpenShell agent trace
    # relay, and the collector writes them. These only build links in the chat UI.
    mlflow_public_uri: str = field(default_factory=lambda: _env("MLFLOW_PUBLIC_URI", ""))
    mlflow_workspace: str = field(default_factory=lambda: _env("MLFLOW_WORKSPACE", ""))
    mlflow_experiment_name: str = field(
        default_factory=lambda: _env("MLFLOW_EXPERIMENT_NAME", "uc3-rhoai-openshell-policy-validation")
    )
    mlflow_experiment_id: str = field(default_factory=lambda: _env("MLFLOW_EXPERIMENT_ID", ""))

    tool_timeout_seconds: float = field(default_factory=lambda: float(_env("TOOL_TIMEOUT_SECONDS", "2.0")))


def get_settings() -> Settings:
    return Settings()
