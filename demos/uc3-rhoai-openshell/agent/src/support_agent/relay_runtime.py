"""NeMo Relay activation, with traces leaving the sandbox through the OpenShell agent trace relay.

The agent runs in an OpenShell sandbox on OpenShift. It holds no MLflow credential
and has no network route to MLflow: with ``[openshell.gateway.otlp.agent]`` enabled
on the gateway, OpenShell sets ``OTEL_EXPORTER_OTLP_ENDPOINT`` in every sandbox
process, and the Relay policy file exports there. The supervisor accepts OTLP at
that address, stamps ``openshell.sandbox.id`` on each resource, and forwards the
traces to the demo's collector. The collector holds the MLflow identity (a service
account whose Role names the trace experiment only), writes the traces to MLflow,
and derives the latency and guardrail metrics that OpenShift AI Observability
scrapes (the sandbox itself can't be scraped).
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

import nemo_relay

from support_agent.settings import Settings

log = logging.getLogger(__name__)

_PLACEHOLDER = re.compile(r"\$\{([A-Z0-9_]+)\}")
_OPTIONAL_BEGIN = re.compile(r"^\s*#\s*begin-optional:\s*([A-Z0-9_]+)\s*$")
_OPTIONAL_END = re.compile(r"^\s*#\s*end-optional\s*$")


def configure_relay_export(settings: Settings) -> str:
    """Check that the OpenShell agent trace relay is on; export the TOML variables.

    ``make sandboxes`` also sets ``OTEL_TRACES_EXPORTER=none`` (and the logs and metrics
    equivalents): with ``OTEL_EXPORTER_OTLP_ENDPOINT`` set, Relay would otherwise add
    its automatic exporter and export every span a second time.

    Returns the MLflow experiment id, which is used only for UI links.
    """
    if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip():
        raise RuntimeError(
            "OTEL_EXPORTER_OTLP_ENDPOINT is not set, so the OpenShell agent trace relay is off. "
            "Enable [openshell.gateway.otlp.agent] on the gateway (make openshell-install), "
            "then recreate the sandbox."
        )
    os.environ.setdefault("RELAY_TELEMETRY_DIR", "/sandbox/telemetry")
    os.environ.setdefault("SANDBOX_NAME", "none")
    os.environ.setdefault("AGENT_VERSION", settings.agent_version)
    os.environ.setdefault("POLICY_VERSION", settings.policy_version)
    Path(os.environ["RELAY_TELEMETRY_DIR"]).mkdir(parents=True, exist_ok=True)
    return settings.mlflow_experiment_id


def render_plugins_file(template_path: str) -> str:
    """Expand ${VAR} placeholders in a plugins TOML file and return the rendered path.

    Blocks between ``# begin-optional: VAR`` and ``# end-optional`` are kept
    only when VAR is set and non-empty.
    """

    def expand(match: re.Match) -> str:
        name = match.group(1)
        if name not in os.environ:  # fail fast on a missing variable
            raise KeyError(f"{template_path}: environment variable {name} is not set")
        return os.environ[name]

    out_lines: list[str] = []
    skipping = False
    for line in Path(template_path).read_text().splitlines(keepends=True):
        if m := _OPTIONAL_BEGIN.match(line):
            skipping = not os.environ.get(m.group(1), "").strip()
            continue
        if _OPTIONAL_END.match(line):
            skipping = False
            continue
        if skipping:
            continue
        out_lines.append(line if line.lstrip().startswith("#") else _PLACEHOLDER.sub(expand, line))
    out = Path(tempfile.gettempdir()) / f"relay-{Path(template_path).name}"
    out.write_text("".join(out_lines))
    return str(out)


@asynccontextmanager
async def relay_activation(settings: Settings):
    """Activate the Relay plugin host for the lifetime of the application."""
    plugins_file = render_plugins_file(settings.relay_plugins_file)
    log.info("Activating NeMo Relay for agent %s with %s", settings.agent_version, plugins_file)
    async with nemo_relay.plugin.activate({}, plugins_file) as activation:
        try:
            yield activation
        finally:
            await nemo_relay.subscribers.flush_async()
