# Configuration

## `config.env`

Everything cluster-specific lives in `config.env`, which is gitignored and created
from [`config.env.example`](../config.env.example). The Makefile reads it, passes it to
the OpenShift Templates with `oc process --param-file`, and turns it into
`openshell sandbox create --env` flags.

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `NAMESPACE` | ✅ | — | Project for everything: OpenShell gateway and sandboxes, collector, Jobs; also the MLflow workspace |
| `LLM_BASE_URL` | ✅ | — | OpenAI-compatible base URL (`…/v1`). The sandboxes use it through the OpenShell provider; the judge directly |
| `LLM_MODEL` | ✅ | — | Model id from `GET $LLM_BASE_URL/models` |
| `LLM_API_KEY_SECRET` / `_KEY` | ✅ | — / `api-key` | Existing Secret. `make provider` copies the key into the OpenShell provider `uc3-llm`; the eval Job mounts it for the judge |
| `LLM_API_KEY_SECRET_NAMESPACE` | | `NAMESPACE` | Namespace of that Secret (the eval Job needs it in `NAMESPACE`) |
| `REFUND_LIMIT` | | `500` | The business rule the labels follow (USD per request) |
| `LOAD_ROUNDS` / `EVAL_WORKERS` | | `1` / `4` | Equivalent load per policy |
| `LLM_PROVIDER` | | `openai` | `scripted`: no LLM and no egress; the evaluation skips the judge |
| `TRACE_EXPERIMENT` / `EVAL_EXPERIMENT` / `NOT_GRANTED_EXPERIMENT` | | `uc3-rhoai-openshell-policy-validation` / `…-eval` / `uc3-rhoai-openshell-not-granted` | The collector's Role is generated from `TRACE_EXPERIMENT` |
| `OPENSHELL_GATEWAY` / `OPENSHELL_GATEWAY_PORT` | | `uc3-ocp` / `18081` | CLI name and local port of the gateway port-forward (uc1-rhoai-openshell uses `uc1-ocp` / `18080`) |
| `POLICY_V1/V2/V3_LOCAL_PORT` | | `8000` / `8001` / `8002` | Each agent's loopback port in its sandbox, the laptop forward, and the eval Job's forward |
| `PROMETHEUS_URL` | | from `data-science-prometheus-route` | RHOAI monitoring stack, namespace proxy |
| `CLUSTER_PROMETHEUS_URL` | | from the `thanos-querier` route | Used by `make verify` from the laptop (the Job uses the in-cluster tenancy port) |

The policy versions are code (`policy.py`); each sandbox gets its `POLICY_VERSION`.

## `openshell/`

| File | Purpose |
|---|---|
| `values-openshift.yaml` | Helm values: OpenShift-assigned UIDs (`restricted-v2`), mTLS, and the agent trace relay to `http://uc3-otel-collector:4318` |
| `policy.yaml` | The sandbox policy, identical for all three policies: no network rule of its own, Landlock read-only system paths |
| `providers/llm.yaml.tmpl` | Provider profile `uc3-llm`: `POST <prefix>/chat/completions` from `/usr/bin/python3.12` only; key injected as `Authorization: Bearer` |

## `openshift/template.yaml` (applied into `NAMESPACE`)

| Object | Purpose |
|---|---|
| `ServiceAccount uc3-trace-collector` + `Role/RoleBinding uc3-trace-writer` | The collector: `get`, `update` on `TRACE_EXPERIMENT` only |
| `ServiceAccount uc3-evaluator` + `Role/RoleBinding uc3-evaluator` | Evaluation Job: experiments and datasets in the workspace (project-wide because of RMF-1) |
| `Role/RoleBinding uc3-metrics-reader` | Evaluation Job: `get pods`, `get pods.metrics.k8s.io` in `NAMESPACE` |
| `ConfigMap uc3-trusted-ca` / `uc3-service-ca` | Injected CA bundles: the OpenShift AI gateway (MLflow) / thanos-querier |
| `ConfigMap uc3-llm` | `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL`, `REFUND_LIMIT` for the judge |
| `OpenTelemetryCollector uc3-otel` | Relay → MLflow (bearer token, workspace and experiment headers, retries) and `span_metrics` → `prometheus` on `:8889` |
| `ServiceMonitor uc3-span-metrics` | Labelled `monitoring.opendatahub.io/scrape: "true"`; selects the collector's base Service, port `prometheus` |
| `ImageStream` + `BuildConfig uc3-agent` | The sandbox image (`agent/Containerfile`) |
| `ImageStream` + `BuildConfig uc3-eval` | The evaluation image (`agent/Containerfile.eval`, `FROM uc3-agent:latest` + OpenShell CLI 0.1.9, sha256-checked) |

## `openshift/eval-job.yaml`

`make eval` creates one Job per run (`uc3-eval-<timestamp>`, kept for 24 h):

| Setting | Value |
|---|---|
| Image / service account | `uc3-eval:latest` / `uc3-evaluator` |
| Gateway | `OPENSHELL_GATEWAY_ENDPOINT=https://openshell:8080`; Secret `openshell-client-tls` mounted at `/etc/openshell/client-tls` |
| Policies | `openshell forward` to `uc3-agent-policy-v1/v2/v3` on `127.0.0.1:8000-8002`, then `--policy vN=http://127.0.0.1:800N` |
| Judge | `uc3-llm` ConfigMap plus the LLM Secret |
| RHOAI metrics | `PROMETHEUS_URL`, `PROMETHEUS_NAMESPACE=<ns>,redhat-ods-monitoring`, `AGENT_METRICS_SELECTOR=demo_policy="refund-policy-{policy}",k8s_namespace_name="<ns>"`, `SCRAPE_SETTLE_SECONDS=90` |
| Cluster metrics | `thanos-querier.openshift-monitoring.svc:9092`, `namespace=<ns>`, pods `default--uc3-agent-policy-vN` |

## `openshift/monitoring-access.yaml` (OpenShift AI 3.6 only)

Gives `uc3-evaluator` `get pods.metrics.k8s.io` in `redhat-ods-monitoring`,
because 3.6 relabels user-workload series to that namespace (OBS-2). OpenShift AI
3.7 doesn't need it, and `make up` doesn't apply it: run `make monitoring-access`
(cluster admin) on 3.6.
