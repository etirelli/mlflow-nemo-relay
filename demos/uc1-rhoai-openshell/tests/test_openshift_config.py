"""Offline checks of the OpenShift wiring: gateway values, collector, RBAC, sandbox policy, provider.

The live demo depends on these files agreeing with each other (the relay endpoint must be
the collector Service, the collector must send the workspace and experiment headers, the
provider must name the image's real interpreter). These tests catch drift without a cluster.
"""

from __future__ import annotations

from urllib.parse import urlparse

import yaml

from conftest import DEMO_DIR


def _template() -> dict:
    return yaml.safe_load((DEMO_DIR / "openshift/template.yaml").read_text())


def _object(kind: str, name: str) -> dict:
    return next(o for o in _template()["objects"] if o["kind"] == kind and o["metadata"]["name"] == name)


def _collector() -> dict:
    return _object("OpenTelemetryCollector", "uc1-otel")


def _collector_config() -> dict:
    return _collector()["spec"]["config"]


def test_collector_is_run_by_the_red_hat_build_of_opentelemetry_operator():
    collector = _collector()
    assert collector["apiVersion"] == "opentelemetry.io/v1beta1"
    assert collector["spec"]["mode"] == "deployment"
    assert "image" not in collector["spec"]  # the operator's supported collector image
    assert not any(o["kind"] in ("Deployment", "Service") for o in _template()["objects"])


def test_agent_trace_relay_points_at_the_collector_service():
    values = yaml.safe_load((DEMO_DIR / "openshell/values-openshift.yaml").read_text())
    relay = values["gatewayConfig"]["openshell.gateway.otlp.agent"]
    assert relay["enabled"] is True
    endpoint = urlparse(relay["endpoint"])
    # The operator names the Service <name>-collector and exposes the otlp receiver's port.
    assert endpoint.hostname == f"{_collector()['metadata']['name']}-collector"
    receiver = _collector_config()["receivers"]["otlp"]["protocols"]["http"]["endpoint"]
    assert receiver.endswith(f":{endpoint.port}")


def test_gateway_values_let_openshift_assign_uids():
    values = yaml.safe_load((DEMO_DIR / "openshell/values-openshift.yaml").read_text())
    assert values["podSecurityContext"] is None
    assert values["securityContext"]["runAsUser"] is None
    assert values["securityContext"]["capabilities"]["drop"] == ["ALL"]
    assert all(values["supervisor"]["podSecurityContext"][k] is None for k in ("runAsUser", "fsGroup"))
    assert values["server"]["disableTls"] is False  # mTLS stays mandatory at the handshake


def test_collector_writes_to_mlflow_with_its_service_account_and_routes_by_mode():
    config = _collector_config()
    auth = config["extensions"]["bearertokenauth/mlflow"]
    assert auth["filename"] == "/var/run/secrets/kubernetes.io/serviceaccount/token"
    for mode in ("redacted", "baseline"):
        exporter = config["exporters"][f"otlp_http/{mode}"]
        assert exporter["auth"]["authenticator"] == "bearertokenauth/mlflow"
        assert exporter["headers"]["x-mlflow-workspace"] == "${env:MLFLOW_WORKSPACE}"
        assert exporter["headers"]["x-mlflow-experiment-id"] == f"${{env:{mode.upper()}_EXPERIMENT_ID}}"
        assert exporter["tls"]["ca_file"].startswith("/etc/uc1/trusted-ca/")
    routing = config["connectors"]["routing/relay-mode"]
    assert routing["default_pipelines"] == ["traces/redacted"]  # unknown modes never land in baseline
    assert routing["table"][0]["pipelines"] == ["traces/baseline"]
    assert _collector()["spec"]["serviceAccount"] == "uc1-trace-collector"


def test_collector_role_names_the_two_experiments_only():
    rule = _object("Role", "uc1-trace-writer")["rules"][0]
    assert rule["verbs"] == ["get", "update"]
    assert rule["resourceNames"] == ["${REDACTED_EXPERIMENT}", "${BASELINE_EXPERIMENT}"]


def test_sandbox_policy_allows_no_destination_of_its_own():
    policy = yaml.safe_load((DEMO_DIR / "openshell/policy.yaml").read_text())
    assert policy["network_policies"] == {}
    assert "/opt/app-root" in policy["filesystem_policy"]["read_only"]


def test_llm_provider_allows_chat_completions_from_the_image_interpreter_only():
    profile = yaml.safe_load((DEMO_DIR / "openshell/providers/llm.yaml.tmpl").read_text())
    containerfile = (DEMO_DIR / "agent/Containerfile").read_text()
    assert "ubi9/python-312" in containerfile
    assert profile["binaries"] == ["/usr/bin/python3.12"]
    (endpoint,) = profile["endpoints"]
    assert endpoint["rules"] == [{"allow": {"method": "POST", "path": "${LLM_PATH_PREFIX}/chat/completions"}}]
    assert profile["credentials"][0]["env_vars"] == ["LLM_API_KEY"]
