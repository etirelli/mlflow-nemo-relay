"""Offline checks of the OpenShift wiring: gateway values, collector, span metrics, RBAC, eval Job.

The live demo depends on these files agreeing with each other: the relay endpoint must be
the collector Service, the span metrics must use the labels the evaluation queries, the
ServiceMonitor must select the collector, and the eval Job must reach the sandboxes through
the gateway on the ports `make sandboxes` binds. These tests catch drift without a cluster.
"""

from __future__ import annotations

import hashlib
import re
from urllib.parse import urlparse

import yaml
from support_agent import evaluation, openshell_forward

from conftest import DEMO_DIR


def _load(path: str) -> dict:
    return yaml.safe_load((DEMO_DIR / path).read_text())


def _object(template: dict, kind: str, name: str | None = None) -> dict:
    return next(
        o
        for o in template["objects"]
        if o["kind"] == kind and (name is None or o["metadata"]["name"] == name)
    )


def _collector() -> dict:
    return _object(_load("openshift/template.yaml"), "OpenTelemetryCollector", "uc3-otel")


def _config() -> dict:
    return _collector()["spec"]["config"]


def test_collector_is_run_by_the_red_hat_build_of_opentelemetry_operator():
    collector = _collector()
    assert collector["apiVersion"] == "opentelemetry.io/v1beta1"
    assert "image" not in collector["spec"]
    template = _load("openshift/template.yaml")
    assert not any(o["kind"] in ("Deployment", "Service") for o in template["objects"])  # sandboxes, not pods


def test_agent_trace_relay_points_at_the_collector_service():
    relay = _load("openshell/values-openshift.yaml")["gatewayConfig"]["openshell.gateway.otlp.agent"]
    assert relay["enabled"] is True
    endpoint = urlparse(relay["endpoint"])
    assert endpoint.hostname == f"{_collector()['metadata']['name']}-collector"
    assert _config()["receivers"]["otlp"]["protocols"]["http"]["endpoint"].endswith(f":{endpoint.port}")


def test_collector_writes_to_the_trace_experiment_with_its_service_account():
    config = _config()
    exporter = config["exporters"]["otlp_http/mlflow"]
    assert exporter["auth"]["authenticator"] == "bearertokenauth/mlflow"
    assert exporter["headers"]["x-mlflow-experiment-id"] == "${env:TRACE_EXPERIMENT_ID}"
    assert config["extensions"]["bearertokenauth/mlflow"]["filename"].endswith("serviceaccount/token")
    assert _collector()["spec"]["serviceAccount"] == "uc3-trace-collector"
    rule = _object(_load("openshift/template.yaml"), "Role", "uc3-trace-writer")["rules"][0]
    assert rule["verbs"] == ["get", "update"] and rule["resourceNames"] == ["${TRACE_EXPERIMENT}"]


def test_span_metrics_have_the_labels_and_names_the_evaluation_queries():
    config = _config()
    spanmetrics = config["connectors"]["span_metrics"]
    dims = {d["name"] for d in spanmetrics["dimensions"]}
    assert dims == {"demo.policy", "guardrail.decision"}
    assert spanmetrics["histogram"]["unit"] == "s"
    # Prometheus names: namespace uc3.spans + duration (unit s) -> uc3_spans_duration_seconds.
    assert spanmetrics["namespace"].replace(".", "_") + "_duration_seconds" == evaluation.SPAN_METRIC
    assert "demo_policy=" in evaluation.AGENT_SELECTOR
    # Guardrail spans need sub-millisecond buckets.
    assert spanmetrics["histogram"]["explicit"]["buckets"][0].endswith("us")
    pipelines = config["service"]["pipelines"]
    assert "span_metrics" in pipelines["traces"]["exporters"]
    assert pipelines["metrics/spans"]["receivers"] == ["span_metrics"]
    assert pipelines["metrics/spans"]["exporters"] == ["prometheus"]
    # No service_name label: it collides with the RHOAI collector's resource labels (OBS-10).
    assert pipelines["metrics/spans"]["processors"] == ["transform/span-metrics-labels"]
    labels = config["processors"]["transform/span-metrics-labels"]["metric_statements"][0]
    assert (
        labels["context"] == "datapoint" and 'delete_key(attributes, "service.name")' in labels["statements"]
    )
    statements = " ".join(
        config["processors"]["transform/relay-attribution"]["trace_statements"][0]["statements"]
    )
    assert 'attributes["guardrail.decision"]' in statements and "nemo_relay.end.data.rejected" in statements


def test_service_monitor_feeds_the_rhoai_stack_from_the_collector():
    template = _load("openshift/template.yaml")
    monitor = _object(template, "ServiceMonitor")
    assert monitor["metadata"]["labels"]["monitoring.opendatahub.io/scrape"] == "true"
    assert monitor["spec"]["selector"]["matchLabels"]["app.kubernetes.io/instance"] == "${NAMESPACE}.uc3-otel"
    port = _config()["exporters"]["prometheus"]["endpoint"].rsplit(":", 1)[1]
    assert port == "8889"


def test_eval_job_reaches_the_sandboxes_through_the_gateway():
    job_template = _load("openshift/eval-job.yaml")
    params = {p["name"]: p.get("value") for p in job_template["parameters"]}
    job = _object(job_template, "Job")
    pod = job["spec"]["template"]["spec"]
    container = pod["containers"][0]
    command = container["args"][0]
    assert command.startswith("python -m support_agent.openshell_forward")
    assert "--policy v1=http://127.0.0.1:${POLICY_V1_PORT}" in command
    assert container["image"].endswith("/uc3-eval:latest")
    env = {e["name"]: e.get("value") for e in container["env"]}
    assert urlparse(env["OPENSHELL_GATEWAY_ENDPOINT"]).hostname == "openshell"
    mounts = {m["name"]: m["mountPath"] for m in container["volumeMounts"]}
    assert mounts["openshell-client-tls"] == env["OPENSHELL_CLIENT_TLS_DIR"]
    secret = next(v for v in pod["volumes"] if v["name"] == "openshell-client-tls")["secret"]
    assert secret["secretName"] == "openshell-client-tls"
    assert "demo_policy=" in env["AGENT_METRICS_SELECTOR"]
    # The Job's ports are the loopback ports the Makefile binds each agent to.
    makefile = (DEMO_DIR / "Makefile").read_text()
    for version, port in (("V1", "8000"), ("V2", "8001"), ("V3", "8002")):
        assert params[f"POLICY_{version}_PORT"] == port
        assert f"POLICY_{version}_LOCAL_PORT ?= {port}" in makefile


def test_gateway_registration_writes_a_cli_entry_without_gateway_add(tmp_path, monkeypatch):
    tls = tmp_path / "tls"
    tls.mkdir()
    for key in ("ca.crt", "tls.crt", "tls.key"):
        (tls / key).write_text(key)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    gateway_dir = openshell_forward.register_gateway("in-cluster", "https://openshell:8080", tls)
    metadata = yaml.safe_load((gateway_dir / "metadata.json").read_text())
    assert metadata["gateway_endpoint"] == "https://openshell:8080" and metadata["auth_mode"] == "mtls"
    assert (gateway_dir / "mtls" / "tls.key").stat().st_mode & 0o777 == 0o600
    assert openshell_forward.parse_targets(["uc3-agent-policy-v1=8000"]) == {"uc3-agent-policy-v1": 8000}


def test_eval_image_pins_the_openshell_cli_by_checksum():
    containerfile = (DEMO_DIR / "agent/Containerfile.eval").read_text()
    sha = re.search(r"OPENSHELL_SHA256=([0-9a-f]{64})", containerfile)
    assert sha and "sha256sum -c" in containerfile
    assert hashlib.sha256(b"").hexdigest() != sha.group(1)
    build = _object(_load("openshift/template.yaml"), "BuildConfig", "uc3-eval")
    assert build["spec"]["strategy"]["dockerStrategy"]["from"]["name"] == "uc3-agent:latest"


def test_sandbox_policy_allows_no_destination_of_its_own():
    policy = _load("openshell/policy.yaml")
    assert policy["network_policies"] == {}
    profile = _load("openshell/providers/llm.yaml.tmpl")
    assert profile["id"] == "uc3-llm" and profile["binaries"] == ["/usr/bin/python3.12"]
