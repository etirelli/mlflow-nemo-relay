# Configuration

## config.env

Nothing cluster-specific is committed. `config.env` (gitignored, from
`config.env.example`) holds it, and the Makefile exports it.

| Variable | Default | Purpose |
|---|---|---|
| `NAMESPACE` | — (required) | Namespace for the OpenShell gateway, the sandboxes and the collector; also the MLflow workspace |
| `LLM_BASE_URL` | — | OpenAI-compatible base URL, e.g. `https://host/v1`. Its host, port and path prefix go into the provider profile. |
| `LLM_MODEL` | — | Model id, as listed by `GET $LLM_BASE_URL/models` |
| `LLM_API_KEY_SECRET` / `LLM_API_KEY_SECRET_KEY` | — / `api-key` | Kubernetes Secret (and key) holding the LLM API key |
| `LLM_API_KEY_SECRET_NAMESPACE` | `NAMESPACE` | Namespace of that Secret, to reuse one from another demo project |
| `LLM` | `openai` | `scripted`: the deterministic scripted model, no provider, no egress |
| `MLFLOW_PUBLIC_URI` | from `route/data-science-gateway` | MLflow through the OpenShift AI gateway. The collector writes there too. |
| `REDACTED_EXPERIMENT` / `BASELINE_EXPERIMENT` | `uc1-rhoai-openshell-redacted` / `-baseline` | The two experiments the collector writes to |
| `NOT_GRANTED_EXPERIMENT` | `uc1-rhoai-openshell-not-granted` | An experiment in the same workspace that the collector's Role doesn't name (least-privilege check) |
| `OPENSHELL_GATEWAY` / `OPENSHELL_GATEWAY_PORT` | `uc1-ocp` / `18080` | CLI name and local port-forward port of the in-cluster gateway |
| `OPENSHELL_VERSION` / `AGENT_SANDBOX_VERSION` | `0.1.9` / `v1.0.3` | Chart and Agent Sandbox releases |
| `TOOL_TIMEOUT_SECONDS` | `2.0` | Lookup timeout; the legacy-shard customer takes longer |

Every OpenShell command in the Makefile passes `-g $(OPENSHELL_GATEWAY)`, so a
local OpenShell gateway (for `uc1-openshell`) stays selected and usable.

## OpenShell Helm values (`openshell/values-openshift.yaml`)

| Setting | Why |
|---|---|
| `podSecurityContext: null`, `securityContext.runAsUser: null`, `supervisor.podSecurityContext.*: null` | Let OpenShift's `restricted-v2` SCC assign the namespace's UID/GID range |
| `server.disableTls: false` | TLS with mandatory client certificates from the chart's generated bundle |
| `openshell.gateway.auth.allow_unauthenticated_users: true` | Promotes the certificate-verified caller to a developer principal (the Kubernetes driver has no mTLS user mapping). Safe here only because mTLS is mandatory and the gateway is reachable only through `oc port-forward`. Use OIDC for a shared gateway. |
| `openshell.gateway.otlp.agent` | The agent trace relay: `enabled = true`, `endpoint = http://uc1-otel-collector:4318`, `protocol = http/protobuf`. The chart checksums the config, so `make openshell-install` after a change rolls the gateway. Recreate the sandboxes afterwards. |

## Sandbox policy (`openshell/policy.yaml`)

- **Filesystem (Landlock):** read-only `/usr`, `/opt/app-root` (the UBI Python
  virtualenv: agent code, Relay, LangGraph, uvicorn), `/lib`, `/etc`, `/app`
  (Relay policy files), `/proc`, `/dev/urandom`, `/var/log`; read-write
  `/sandbox` (Relay's ATOF copy in `/sandbox/telemetry`), `/tmp` (rendered Relay
  config), `/dev/null`.
- **Network:** `network_policies: {}`. The base policy allows nothing.
- **Live updates:** network rules hot-reload with `openshell -g uc1-ocp policy
  set|update … --wait`. Filesystem and process rules apply at sandbox start.

`make lint` checks it with `openshell-prover` (OpenShell 0.1.9 has no `policy lint`).

## LLM provider (`openshell/providers/llm.yaml.tmpl`)

`make provider` renders the profile from `LLM_BASE_URL`, imports it once as
`uc1-llm`, reads the key from the Secret into the CLI's environment (never to
disk or the terminal), and creates or updates the provider. The profile:

- allows `POST <prefix>/chat/completions` on the LLM host, and nothing else
  (a `GET /v1/models` gets `403 policy_denied`);
- only from `/usr/bin/python3.12`, the real interpreter behind UBI's
  `/opt/app-root/bin/python3.12` (rules name real paths, not symlinks);
- injects the key as `Authorization: Bearer …`; the workload's `LLM_API_KEY` is
  a placeholder.

After changing `LLM_BASE_URL`: `make provider-reset`, then `make sandboxes`
(profiles can't be re-imported in place, [OSH-8](../../../docs/product-gaps.md#nvidia-openshell)).

## Relay policy (`relay/plugins.*.toml`)

Unchanged from `uc1-openshell`: OpenInference OTLP to
`${OTEL_EXPORTER_OTLP_ENDPOINT}` (the relay; `insecure_http_hosts =
["192.0.0.8"]`), a local ATOF copy, and in redacted mode `pii_redaction` with a
field profile (`/ssn`) and a pattern profile (`NNN-NN-NNNN`). The resource
attribute `demo.relay_mode` is the collector's routing key.

## Collector (`openshift/template.yaml`)

The template's parameters come from `config.env` plus what `make deploy`
looks up: `MLFLOW_TRACKING_URI` and the two experiment ids. The collector is an
`OpenTelemetryCollector` (`opentelemetry.io/v1beta1`) that the Red Hat build of
OpenTelemetry operator runs with its supported image; the template sets no
image. A disconnected cluster mirrors it with the rest of the operator's
images.

## Sandbox image (`agent/Containerfile`)

UBI 9 `python-312` (from `registry.access.redhat.com`, as the other OpenShift
AI demos), built in-cluster by `make build` from `agent/`, `relay/` and
`openshell/policy.yaml`. OpenShell runs the command given after `--` in
`make sandboxes` (uvicorn on `127.0.0.1`), not the image's `CMD`.
