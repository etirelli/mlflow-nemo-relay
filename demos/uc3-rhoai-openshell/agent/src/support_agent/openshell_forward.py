"""Open localhost ports to the policy sandboxes through the in-cluster OpenShell gateway.

The evaluation Job can't call the agents over the pod network: a sandbox's workload pod
accepts connections only from its own supervisor (NetworkPolicy), and the agent binds to
loopback. Inbound traffic goes the same way as on the laptop: ``openshell forward``, which
tunnels through the gateway and the supervisor to ``127.0.0.1:<port>`` inside the sandbox.

This module registers the gateway with the CLI *without* ``openshell gateway add`` (which
writes its own TLS bundle over any copied one, OSH-17, and wants an interactive setup):
it writes the CLI's gateway metadata and the chart's client certificate (the Secret
``openshell-client-tls``, mounted into the Job) under ``$HOME/.config/openshell``.
Then it starts one detached forward per sandbox and waits until each agent answers
``/healthz``.

    python -m support_agent.openshell_forward uc3-agent-policy-v1=8000 uc3-agent-policy-v2=8001 ...
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx

GATEWAY_NAME = os.environ.get("OPENSHELL_GATEWAY", "in-cluster")
# The chart's server certificate names the Service `openshell` (and its FQDNs).
GATEWAY_ENDPOINT = os.environ.get("OPENSHELL_GATEWAY_ENDPOINT", "https://openshell:8080")
CLIENT_TLS_DIR = Path(os.environ.get("OPENSHELL_CLIENT_TLS_DIR", "/etc/openshell/client-tls"))
OPENSHELL = os.environ.get("OPENSHELL_BIN", "openshell")


def config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "openshell"


def register_gateway(
    name: str = GATEWAY_NAME, endpoint: str = GATEWAY_ENDPOINT, tls_dir: Path = CLIENT_TLS_DIR
) -> Path:
    """Write the CLI's gateway entry and mTLS bundle; return the gateway directory."""
    gateway_dir = config_dir() / "gateways" / name
    mtls = gateway_dir / "mtls"
    mtls.mkdir(parents=True, exist_ok=True)
    os.chmod(mtls, 0o700)
    for key in ("ca.crt", "tls.crt", "tls.key"):
        source = tls_dir / key
        if not source.is_file():
            raise FileNotFoundError(
                f"{source} is missing: mount the Secret openshell-client-tls at {tls_dir}"
            )
        target = mtls / key
        shutil.copyfile(source, target)
        os.chmod(target, 0o600 if key == "tls.key" else 0o644)
    metadata = {
        "name": name,
        "gateway_endpoint": endpoint,
        "is_remote": False,
        "gateway_port": 0,
        "auth_mode": "mtls",
    }
    (gateway_dir / "metadata.json").write_text(json.dumps(metadata, indent=2))
    return gateway_dir


def start_forward(sandbox: str, port: int, log_dir: Path) -> None:
    """Start a detached forward. It inherits stdout/stderr, so they go to a file (OSH-9)."""
    log_dir.mkdir(parents=True, exist_ok=True)
    with open(log_dir / f"forward-{sandbox}.log", "w") as log:
        subprocess.run(
            [OPENSHELL, "-g", GATEWAY_NAME, "forward", "start", str(port), sandbox, "-d"],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=60,
        )


def wait_healthy(port: int, timeout: float = 120) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=5).json().get("ok"):
                return True
        except (httpx.HTTPError, ValueError):
            pass
        time.sleep(2)
    return False


def parse_targets(values: list[str]) -> dict[str, int]:
    targets = {}
    for value in values:
        sandbox, sep, port = value.partition("=")
        if not sep or not sandbox or not port.isdigit():
            raise ValueError(f"expected SANDBOX=PORT, got {value!r}")
        targets[sandbox] = int(port)
    return targets


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("targets", nargs="+", help="SANDBOX=PORT (the agent's loopback port in the sandbox)")
    parser.add_argument("--log-dir", default=os.environ.get("FORWARD_LOG_DIR", "/tmp/openshell-forward"))
    args = parser.parse_args()
    targets = parse_targets(args.targets)

    register_gateway()
    print(
        f"OpenShell gateway {GATEWAY_NAME}: {GATEWAY_ENDPOINT} (mTLS, chart client certificate)", flush=True
    )
    status = subprocess.run(
        [OPENSHELL, "-g", GATEWAY_NAME, "status"], capture_output=True, text=True, timeout=60
    )
    print("\n".join(ln for ln in status.stdout.splitlines() if "Status" in ln or "Version" in ln), flush=True)
    if status.returncode != 0:
        sys.exit(f"cannot reach the OpenShell gateway: {status.stderr.strip()}")

    failed = []
    for sandbox, port in targets.items():
        start_forward(sandbox, port, Path(args.log_dir))
        ok = wait_healthy(port)
        print(f"  {sandbox}: 127.0.0.1:{port} {'ready' if ok else 'NOT READY'}", flush=True)
        if not ok:
            failed.append(sandbox)
    if failed:
        for sandbox in failed:
            log = Path(args.log_dir) / f"forward-{sandbox}.log"
            print(f"--- {log}\n{log.read_text() if log.exists() else '(no log)'}")
        sys.exit(f"forwards not ready: {', '.join(failed)}")


if __name__ == "__main__":
    main()
