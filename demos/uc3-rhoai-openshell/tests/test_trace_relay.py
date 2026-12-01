"""Traces leave the sandbox through the OpenShell agent trace relay, and carry what the collector needs.

The receiver from ``conftest`` plays the relay. Besides "no MLflow credentials in the
sandbox", the collector derives OpenShift AI Observability's metrics from these traces,
so the test also checks the attributes its span metrics depend on: the ``demo.policy``
resource attribute (the policy label), the ``support-request`` root span (end-to-end
latency) and the guardrail spans' ``nemo_relay.end.data.rejected``/``allowed`` (the
decision label).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

import nemo_relay
import pytest
from langchain_core.messages import HumanMessage
from support_agent import refunds
from support_agent.agent import build_agent
from support_agent.policy import RefundPolicy
from support_agent.relay_runtime import configure_relay_export, relay_activation
from support_agent.settings import get_settings

from conftest import DEMO_DIR, plugins_file

EXPORTER_SWITCHES = ("OTEL_TRACES_EXPORTER", "OTEL_LOGS_EXPORTER", "OTEL_METRICS_EXPORTER")
SPLIT = "Refund $300 and $300 to CUST-1004 for two cancelled bookings."


def attrs(item: dict) -> dict:
    return {a["key"]: next(iter(a["value"].values()), None) for a in item.get("attributes", [])}


async def run_once(version: str, message: str) -> None:
    settings = replace(
        get_settings(), relay_plugins_file=plugins_file(), agent_version="v1", policy_version=version
    )
    configure_relay_export(settings)
    policy = RefundPolicy(version)
    async with relay_activation(settings):
        policy.register()
        try:
            agent = build_agent(settings)
            request_id = refunds.start_request()
            with nemo_relay.scope.scope(
                "support-request", nemo_relay.ScopeType.Agent, input={"message": message}
            ):
                await agent.ainvoke({"messages": [HumanMessage(message)]})
            policy.release(request_id)
        finally:
            nemo_relay.guardrails.deregister_tool_conditional_execution(policy.name)


@pytest.mark.parametrize("version", ["v1", "v2"])
async def test_traces_reach_the_relay_once_without_mlflow_credentials(version, otlp_receiver, monkeypatch):
    monkeypatch.setenv("POLICY_VERSION", version)
    await run_once(version, SPLIT)

    makefile = (DEMO_DIR / "Makefile").read_text()
    assert all(f"--env {name}=none" in makefile for name in EXPORTER_SWITCHES)
    assert {r["path"] for r in otlp_receiver.requests} == {"/v1/traces"}
    spans = otlp_receiver.spans
    assert spans and all(attrs(s).get("openinference.span.kind") for s in spans)
    assert max(Counter(s["spanId"] for s in spans).values()) == 1  # no duplicate export
    for request in otlp_receiver.requests:
        # The collector outside the sandbox adds these; the agent never has them.
        assert "authorization" not in request["headers"]
        assert "x-mlflow-experiment-id" not in request["headers"]
        assert "x-mlflow-workspace" not in request["headers"]
        for resource_spans in request["body"]["resourceSpans"]:
            resource = attrs(resource_spans["resource"])
            # The span metrics' policy label (spanmetrics dimension demo.policy).
            assert resource["demo.policy"] == f"refund-policy-{version}"
            assert resource["demo.runtime"] == "openshell"
            assert resource["demo.sandbox"] == "uc3-agent-policy-v1"  # SANDBOX_NAME from conftest


async def test_spans_carry_what_the_collector_turns_into_metrics(otlp_receiver, monkeypatch):
    monkeypatch.setenv("POLICY_VERSION", "v2")
    await run_once("v2", SPLIT)
    names = Counter(s["name"] for s in otlp_receiver.spans)
    assert names["support-request"] == 1  # end-to-end request latency
    guardrails = [attrs(s) for s in otlp_receiver.spans if s["name"] == "refund-policy-v2"]
    # v2's budget allows the first $300 and rejects the second.
    decisions = Counter(
        "rejected"
        if str(a.get("nemo_relay.end.data.rejected")).lower() == "true"
        else "allowed"
        if str(a.get("nemo_relay.end.data.allowed")).lower() == "true"
        else "?"
        for a in guardrails
    )
    assert decisions == {"allowed": 1, "rejected": 1}


def test_the_relay_must_be_on(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    with pytest.raises(RuntimeError, match="agent trace relay is off"):
        configure_relay_export(get_settings())
