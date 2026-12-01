# Architecture

## Layers of control

| Layer | Question it answers | Mechanism in this demo |
|---|---|---|
| **NeMo Relay** | Which refunds may execute? What may the telemetry contain? | The refund policy under test (`refund-policy-v1/v2/v3`, a tool conditional-execution guardrail) and `pii_redaction`, in the agent process |
| **OpenShell** | Where may the agent *process* connect, and what may it touch? | Each policy runs in its own sandbox with the same `openshell/policy.yaml`: no egress except the LLM's chat completions endpoint (provider rule, key injected by the supervisor), Landlock filesystem rules, traces only through the agent trace relay |
| **MLflow in OpenShift AI** | Is the candidate better? | Traces of every decision, GenAI evaluation per policy, the rollout gate as run tags |
| **OpenShift AI Observability** | What does it cost to run? | Latency and decision counters (span metrics from the relayed traces), CPU and memory of each sandbox pod (cluster Prometheus) |

The sandbox policy is identical for v1, v2 and v3, so the comparison isolates the
Relay policy change. OpenShell is the containment the candidates run in, not a
variable under test.

## What runs in the namespace

Everything lives in `NAMESPACE` (default `uc3-rhoai-openshell`), which is also the
MLflow workspace:

| Object | Created by | Role |
|---|---|---|
| `statefulset/openshell` | OpenShell Helm chart (`make openshell-install`) | The gateway: CLI API, sandbox lifecycle (Kubernetes driver), provider store, port forwarding |
| `os-supervisor-<id>` pods | The gateway, one per sandbox | Policy engine, egress proxy, LLM key injection, agent trace relay |
| `default--uc3-agent-policy-v1/v2/v3` pods | Agent Sandbox controller | The agent under each policy, from the same image; `/sandbox` on a PVC |
| `opentelemetrycollector/uc3-otel` → `deploy/svc uc3-otel-collector` | `openshift/template.yaml`; the Red Hat build of OpenTelemetry operator creates the Deployment and Service | Receives relayed traces; writes them to MLflow; derives span metrics on `:8889` |
| `servicemonitor/uc3-span-metrics` | `openshift/template.yaml` | Labelled `monitoring.opendatahub.io/scrape: "true"`: the RHOAI stack scrapes the collector |
| `sa/uc3-trace-collector` + `role/uc3-trace-writer` | `openshift/template.yaml` | The only MLflow identity on the trace path: `get`/`update` on the trace experiment |
| `sa/uc3-evaluator` + roles | `openshift/template.yaml` | The evaluation Job: evaluation experiment, datasets, namespace metrics |
| `bc/uc3-agent`, `bc/uc3-eval` | `openshift/template.yaml` | In-cluster builds: the sandbox image, and the evaluation image (sandbox image + OpenShell CLI 0.1.9, checksum-pinned) |
| `job/uc3-eval-<id>` | `make eval` (`openshift/eval-job.yaml`) | The policy comparison |

## Data flow

```mermaid
flowchart LR
    subgraph ns["namespace uc3-rhoai-openshell (= MLflow workspace)"]
        gw["OpenShell gateway<br/>svc/openshell :8080 (mTLS)"]
        subgraph s1["sandbox uc3-agent-policy-v1/v2/v3 (one each)"]
            agent["support agent :800N on 127.0.0.1<br/>Relay refund-policy-vN + pii_redaction"]
        end
        sup["supervisor<br/>egress proxy, key injection,<br/>agent trace relay"]
        col["uc3-otel-collector<br/>SA uc3-trace-collector"]
        job["uc3-eval-&lt;id&gt; Job<br/>SA uc3-evaluator<br/>openshell forward 8000-8002"]
        sm["ServiceMonitor uc3-span-metrics"]
    end
    llm[("OpenAI-compatible LLM")]
    mlflow["MLflow in OpenShift AI"]
    rhoai["RHOAI monitoring stack<br/>(redhat-ods-monitoring)"]
    cprom["cluster Prometheus<br/>(thanos-querier :9092)"]

    agent -->|"LLM call, placeholder key"| sup
    sup -->|"POST /chat/completions, real key"| llm
    agent -->|"OTLP to 192.0.0.8:4318"| sup
    sup -->|"relay, stamps openshell.sandbox.id"| col
    col -->|"traces: SA token, workspace,<br/>experiment headers"| mlflow
    sm -.-> rhoai
    rhoai -->|"scrape :8889<br/>uc3_spans_*"| col
    job -->|"mTLS, forward"| gw
    gw --> sup
    sup -->|"127.0.0.1:800N"| agent
    job -->|"latency, decisions"| rhoai
    job -->|"CPU/memory of default--uc3-agent-policy-vN"| cprom
    job -->|"runs, rates, rollout tags"| mlflow
```

## Three differences from `uc3-rhoai`, and why

### 1. The evaluation Job reaches the agents through the OpenShell gateway

A sandbox's workload pod accepts connections only from its own supervisor
(`openshell-sandbox-workloads` NetworkPolicy), and the agent binds to loopback.
There is no Service to call. The Job does what the laptop does:

1. `support_agent.openshell_forward` writes the CLI's gateway entry
   (`$HOME/.config/openshell/gateways/in-cluster/metadata.json`, endpoint
   `https://openshell:8080`) and copies the chart's client certificate from the
   mounted Secret `openshell-client-tls`. It doesn't use `openshell gateway add`,
   which would overwrite the bundle (OSH-17).
2. It starts `openshell forward start 800N uc3-agent-policy-vN -d` for each policy
   and waits until each agent answers `/healthz`.
3. `support_agent.evaluation` runs against `http://127.0.0.1:8000-8002`, as in
   `uc3-rhoai`.

The gateway's server certificate names the Service `openshell`, and no
NetworkPolicy restricts ingress to the gateway pod, so this works from any pod in
the namespace that mounts the Secret. That Secret is the access boundary: with
`allow_unauthenticated_users` (OSH-18), whoever holds the client certificate is a
developer on the gateway. A shared install would use OIDC instead.

### 2. Latency and decisions come from the traces, not from `/metrics`

Nothing can scrape the sandbox, and the agent trace relay carries only
`POST /v1/traces` (no OTLP metrics). So the collector computes them from the
trace stream with the `span_metrics` connector:

| Series | Labels | Meaning |
|---|---|---|
| `uc3_spans_duration_seconds` (histogram) | `span_name`, `demo_policy`, `guardrail_decision`, `status_code` | Span duration. `span_name="support-request"` is the end-to-end request; `span_name="refund-policy-vN"` is the Relay guardrail evaluation |
| `uc3_spans_calls_total` | the same | Span count; for guardrail spans, decisions by `guardrail_decision` (`allowed`/`rejected`) |

- `demo_policy` is the Relay resource attribute `demo.policy` (`refund-policy-vN`),
  set in `relay/plugins.toml`.
- `guardrail_decision` is set by a `transform` processor from Relay's
  `nemo_relay.end.data.rejected`/`allowed` span attributes.
- Buckets go from 100 µs to 120 s, so guardrail spans and LLM turns both resolve.
- A second `transform` processor drops `service_name` (which the connector always
  adds) and the resource identity before export. The RHOAI collector turns its scrape
  target's resource attributes into labels, and a duplicate `service_name` label makes
  it drop the whole metric family without any visible sign in the stack (OBS-10).

The RHOAI collector scrapes `:8889` through the ServiceMonitor and stamps
`k8s_namespace_name` with the collector pod's namespace, which is what the
evaluation selects on.

Two consequences:
- **Guardrail cost is the Relay span, not the callback.** In `uc3-rhoai` the agent
  timed the policy callback itself (about 0.03–0.05 ms). Here the span also covers
  Relay's scope bookkeeping, so expect a few tenths of a millisecond. It's still
  negligible next to the LLM.
- **Metrics follow the trace path.** If the relay or the collector drops a batch,
  both the trace and its metrics are missing. The collector retries exports to
  MLflow, but the relay makes one attempt per batch (OSH-14).

### 3. One MLflow identity on the trace path

The sandboxes hold no MLflow credential. The collector writes all three policies'
traces into the one trace experiment with its service account, whose Role names
only that experiment. `make verify` checks that its token gets 403 on another
experiment in the same workspace.

## Trace structure in MLflow

```
support-request                     AGENT   demo.policy = refund-policy-v2, demo.sandbox = uc3-agent-policy-v2,
│                                           openshell.sandbox.id = <uuid>, openshell.telemetry.source = agent
└── support_agent_v1                AGENT
    ├── model → <model>             LLM
    ├── refund-policy-v2            GUARDRAIL  allowed
    ├── issue_refund                TOOL       $300
    ├── refund-policy-v2            GUARDRAIL  rejected: "... would bring this request's refunds to $600.00 ..."
    └── model → <model>             LLM
```
