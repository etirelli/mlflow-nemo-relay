"""OpenShift AI specifics: rotating service account token, optional TLS block."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from conftest import plugins_file
from customer_lookup_agent.relay_runtime import BearerHeaderFile, render_plugins_file


def test_bearer_header_file_follows_token_rotation(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    token = tmp_path / "token"
    token.write_text("first-token\n")
    header = BearerHeaderFile(str(token), interval=3600)
    header.refresh()
    assert header.path.read_text() == "Bearer first-token"
    # The header file holds a credential: owner-only permissions.
    assert stat.S_IMODE(os.stat(header.path).st_mode) == 0o600

    token.write_text("rotated-token")  # kubelet rotates the projected token
    header.refresh()
    assert header.path.read_text() == "Bearer rotated-token"


def test_tls_block_is_optional(otlp_receiver, monkeypatch, tmp_path):
    # Without a CA (offline tests, plain-HTTP loopback receiver): no [tls] table.
    rendered = Path(render_plugins_file(plugins_file("redacted"))).read_text()
    assert "endpoints.tls" not in rendered

    # On OpenShift AI: the service CA is trusted explicitly.
    ca = tmp_path / "service-ca.crt"
    ca.write_text("dummy")
    monkeypatch.setenv("MLFLOW_OTLP_CA_CERT", str(ca))
    rendered = Path(render_plugins_file(plugins_file("redacted"))).read_text()
    assert "[components.config.opentelemetry.endpoints.tls]" in rendered
    assert f'certificate = "{ca}"' in rendered


def test_otlp_endpoint_follows_the_route_the_server_has(monkeypatch):
    """OpenShift AI 3.6 serves OTLP at the service root, 3.7 under the /mlflow prefix."""
    from dataclasses import replace

    from customer_lookup_agent import relay_runtime
    from customer_lookup_agent.relay_runtime import otlp_traces_endpoint
    from customer_lookup_agent.settings import get_settings

    svc = "https://mlflow.redhat-ods-applications.svc:8443"
    settings = replace(get_settings(), mlflow_tracking_uri=svc + "/mlflow", mlflow_otlp_endpoint="")
    headers = {"Authorization": "Bearer t"}

    def server(routes):
        probed = []

        def exists(url, _headers, _ca):
            probed.append(url)
            return url in routes

        monkeypatch.setattr(relay_runtime, "_otlp_route_exists", exists)
        return probed

    server({svc + "/mlflow/v1/traces"})  # 3.7
    assert otlp_traces_endpoint(settings, headers) == svc + "/mlflow/v1/traces"
    probed = server({svc + "/v1/traces"})  # 3.6
    assert otlp_traces_endpoint(settings, headers) == svc + "/v1/traces"
    assert probed == [svc + "/mlflow/v1/traces", svc + "/v1/traces"]
    server(set())  # unreachable: fall back to the 3.6 layout
    assert otlp_traces_endpoint(settings, headers) == svc + "/v1/traces"
    # An explicit setting wins, with no probe.
    probed = server(set())
    assert otlp_traces_endpoint(replace(settings, mlflow_otlp_endpoint="https://x/otlp"), headers) == "https://x/otlp"
    assert probed == []


def test_otlp_probe_treats_only_404_as_missing(monkeypatch):
    import io
    import urllib.error

    from customer_lookup_agent import relay_runtime

    def opener_raising(code):
        class Opener:
            def open(self, request, timeout):
                raise urllib.error.HTTPError(request.full_url, code, "x", {}, io.BytesIO(b""))

        return lambda *handlers: Opener()

    for code, expected in ((404, False), (400, True), (401, True), (403, True), (302, True)):
        monkeypatch.setattr(relay_runtime.urllib.request, "build_opener", opener_raising(code))
        assert relay_runtime._otlp_route_exists("https://h/v1/traces", {}, None) is expected
