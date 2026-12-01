# Architecture

## Three layers of control

| Layer | Question it answers | Mechanism in this demo |
|---|---|---|
| **NeMo Relay** | What may the agent's *telemetry* contain? | `pii_redaction` sanitize guardrails on every lifecycle event, before any exporter |
| **OpenShell** | Where may the agent *process* connect, and what may it read or write? | The workload pod has no network of its own. Egress goes only through its supervisor, which enforces `openshell/policy.yaml` plus the LLM provider's rule (L7 for HTTP). Landlock filesystem rules apply too. Traces leave through the supervisor's agent trace relay. |
| **MLflow in OpenShift AI** | What happened, and why? | Traces in the project's workspace, with tool status, timing and readable (sanitized) errors, including denied egress |

Relay protects the data in the evidence. OpenShell protects the data in
execution. Neither replaces the other: with Relay alone, a buggy or
prompt-injected tool can still send a customer record anywhere; with
OpenShell alone, the SSN still lands in MLflow, because the trace path is
allowed ([OSH-13](../../../docs/product-gaps.md#nvidia-openshell)).

## What runs in the namespace

Everything lives in one namespace (`NAMESPACE`, default `uc1-rhoai-openshell`),
which is also the MLflow workspace:

| Object | Created by | Role |
|---|---|---|
| `statefulset/openshell` | OpenShell Helm chart (`make openshell-install`) | The gateway: API for the CLI, sandbox lifecycle through the Kubernetes driver, provider and credential store, sandbox JWTs |
| `os-supervisor-<id>` pods | The gateway, one per sandbox | The trusted side of each sandbox: policy engine, egress proxy, credential injection, agent trace relay |
| `default--<sandbox>` pods | Agent Sandbox controller, from the `Sandbox` resource the gateway creates | The untrusted workload: the agent, from the demo image, with `/sandbox` on a PVC |
| NetworkPolicies `openshell-sandbox-*`, `os-control-<id>` | Chart and driver | Workload pods accept only their supervisor and initiate no connections; supervisors own egress |
| `opentelemetrycollector/uc1-otel` → `deploy/uc1-otel-collector`, `svc/uc1-otel-collector` | `openshift/template.yaml` (`make deploy`); the Red Hat build of OpenTelemetry operator creates the Deployment and Service | Receives the relayed traces, adds the MLflow identity, routes by Relay mode |
| `sa/uc1-trace-collector`, `role/uc1-trace-writer` | `openshift/template.yaml` | The only MLflow identity in the demo: `get`/`update` on the two demo experiments |
| `bc/uc1-agent`, `is/uc1-agent` | `openshift/template.yaml` | In-cluster build of the sandbox image (`make build`) |

The cluster-scoped Agent Sandbox controller and CRD live in
`agent-sandbox-system` (`make agent-sandbox-install`, once per cluster). A
production install would run the gateway in its own namespace and add each
sandbox namespace with the `openshell-workspace` chart; one namespace keeps
the demo self-contained.

## Components and data flow

```mermaid
flowchart LR
    user["Support engineer<br/>(browser / REST)"] -->|"localhost:8000<br/>openshell forward"| gw

    subgraph ns["namespace uc1-rhoai-openshell (= MLflow workspace)"]
        gw["OpenShell gateway<br/>statefulset/openshell"]

        subgraph sbx["workload pod default--uc1-agent-redacted (no network of its own)"]
            api["FastAPI :8000<br/>(bound to 127.0.0.1)"] --> agent_graph["LangGraph agent<br/>+ NemoRelayMiddleware"]
            agent_graph -->|"lookup_customer"| tool["Synthetic records<br/>+ slow legacy shard"]
            agent_graph -->|"notify_partner_crm"| crm["httpx POST<br/>partner-crm.example.com"]
            agent_graph -. "events (raw)" .-> pii["Relay pii_redaction"]
            pii -. "sanitized" .-> otel["OTLP exporter<br/>to 192.0.0.8:4318"]
        end

        subgraph sup["supervisor pod os-supervisor-…"]
            proxy{{"policy engine<br/>+ egress proxy<br/>+ key injection"}}
            relay["agent trace relay<br/>stamps openshell.sandbox.id"]
        end

        collector["uc1-otel-collector<br/>SA token, experiment<br/>by Relay mode"]
    end

    gw <-->|"session + boundary channel"| sup
    agent_graph -->|"LLM call (placeholder key)"| proxy
    crm --> proxy
    otel --> relay
    proxy -->|"allow: POST /v1/chat/completions<br/>real key injected"| llm[("OpenAI-compatible LLM")]
    proxy -->|"DENY"| x(("partner CRM<br/>(never reached)"))
    relay -->|"http://uc1-otel-collector:4318"| collector
    collector -->|"https://&lt;gateway&gt;/mlflow/v1/traces<br/>Bearer SA token + workspace header"| mlflow["MLflow in OpenShift AI"]
    mlflow --> ui["MLflow UI"]
```

## OpenShell on OpenShift

The [upstream OpenShift guide](https://github.com/NVIDIA/OpenShell/blob/main/docs/kubernetes/openshift.mdx)
is the basis. What this demo relies on, as observed on ROSA 4.22:

- **No privileged SCC.** The Kubernetes driver reads the namespace's
  `openshift.io/sa.scc.uid-range` and runs the workload, its init containers
  and the supervisor as that UID and GID, with `allowPrivilegeEscalation:
  false`, all capabilities dropped and `RuntimeDefault` seccomp.
  `openshell/values-openshift.yaml` drops the chart's fixed IDs so the
  gateway runs under `restricted-v2` too (as upstream
  `ci/values-openshift-scc.yaml`).
- **Landlock and seccomp from inside the pod.** The sandbox installs its own
  Landlock rules and a nested seccomp filter without capabilities. That needs
  a kernel with Landlock: RHCOS from OpenShift 4.19. Inside the workload,
  `/proc/self/status` shows `NoNewPrivs: 1` and several seccomp filters.
- **The network boundary is NetworkPolicy.** The workload pod accepts only its
  supervisor on the boundary port and starts no connections, so OVN-Kubernetes
  (or any CNI that enforces egress NetworkPolicy) is required. Inside the
  workload, the agent's connections go to the supervisor's proxy, which applies
  the policy, as on Podman. The observed denial is the same:
  `NET:REFUSE [MED] DENIED partner-crm.example.com [reason:policy_dns_ineligible]`
  and `NET:OPEN [MED] DENIED /usr/bin/python3.12(0) -> partner-crm.example.com:443`.
- **The relay address is the same.** OpenShell sets
  `OTEL_EXPORTER_OTLP_ENDPOINT=http://192.0.0.8:4318` in the workload, as on
  Podman, so the Relay policy files are unchanged from `uc1-openshell`.
- **Images.** The sandbox image is built in-cluster and pulled by digest from
  the internal registry (`make sandboxes` resolves `istag/uc1-agent:latest`),
  so a rebuild is never shadowed by a node's cached copy. The gateway,
  supervisor and sandbox-runtime images come from `ghcr.io/nvidia/openshell`.
- **CLI access.** The gateway is a ClusterIP Service. `make gateway`
  port-forwards it to `localhost:18080` and registers it with the CLI as
  `uc1-ocp`, with the chart's generated client certificate. mTLS is mandatory
  at the TLS handshake; `allow_unauthenticated_users` only promotes that
  certificate-verified caller to a developer principal, because the Kubernetes
  driver has no mTLS user mapping (as upstream `ci/values-openshift-e2e.yaml`).
  A shared install would use OIDC instead.
- **Inbound.** `openshell forward start 8000 <sandbox>` reaches
  `127.0.0.1:8000` inside the workload through the gateway and the supervisor.
  That is why uvicorn binds to loopback, and why the agent needs no Service or
  Route.

## Identity, credentials and RBAC

| Secret | Where it lives | Who can use it |
|---|---|---|
| MLflow access | The collector's projected service-account token | The collector only. `role/uc1-trace-writer` grants `get`/`update` on `experiments.mlflow.kubeflow.org` named `uc1-rhoai-openshell-redacted` and `-baseline`, so it can't create, list or write other experiments (checked by `make verify`). |
| LLM API key | A Kubernetes Secret; `make provider` copies it into the OpenShell provider `uc1-llm` | The supervisor injects it on requests to the LLM host. The workload's `LLM_API_KEY` is a placeholder (`openshell:…`). |
| Gateway client certificate | `secret/openshell-client-tls`, copied to `~/.config/openshell/gateways/uc1-ocp/mtls` | Whoever runs the CLI through the port-forward |

The agent runs with the chart's `openshell-sandbox` service account. It has no
MLflow permissions, and the sandbox has no network route to MLflow anyway (the
egress probe checks both the gateway URL and the in-cluster service).

## Trace path and routing

1. The Relay policy file exports to `${OTEL_EXPORTER_OTLP_ENDPOINT}`.
   `make sandboxes` sets `OTEL_TRACES_EXPORTER=none` (and the logs and metrics
   equivalents), so Relay doesn't add its automatic exporter too.
2. The supervisor stamps `openshell.sandbox.id` and
   `openshell.telemetry.source=agent` on each resource and forwards the batch to
   `http://uc1-otel-collector:4318`. That endpoint is a gateway setting
   (`[openshell.gateway.otlp.agent]` in `openshell/values-openshift.yaml`); the
   supervisor pods run in the same namespace, so the short Service name resolves.
3. The collector copies the two attributes onto every span, picks the
   experiment from Relay's `demo.relay_mode` resource attribute (`baseline` →
   the baseline experiment, everything else → redacted), and exports to
   `https://<data-science-gateway>/mlflow/v1/traces` with:
   - `Authorization: Bearer <SA token>` (`bearertokenauth`, re-read from the
     projected token file when the kubelet rotates it);
   - `X-MLFLOW-WORKSPACE: <namespace>` and `x-mlflow-experiment-id: <id>`
     (`make deploy` looks the ids up);
   - the cluster's trusted CA bundle (injected ConfigMap `uc1-trusted-ca`).
   It retries failed exports; the relay makes one attempt per batch
   ([OSH-14](../../../docs/product-gaps.md#nvidia-openshell)).

Going through the gateway rather than the MLflow service keeps the OTLP path
the same on OpenShift AI 3.6 and 3.7 ([RMF-2](../../../docs/product-gaps.md#mlflow-in-openshift-ai)).

## Two sandboxes, one image, one policy

`uc1-agent-redacted` and `uc1-agent-baseline` use the same image, the same
`openshell/policy.yaml` and the same provider. They differ only in
`RELAY_PLUGINS_FILE`, the experiment, and the loopback port, so the
before/after comparison isolates the Relay policy.

## Trace structure in MLflow

```
customer-lookup-request            AGENT   demo.sandbox = uc1-agent-redacted, openshell.sandbox.id = <uuid>
└── customer_lookup_agent          AGENT
    ├── model → <model>            LLM
    ├── tools → lookup_customer    TOOL    OK, ~200 ms   (or ERROR, ~2,000 ms timeout)
    ├── model → <model>            LLM
    ├── tools → notify_partner_crm TOOL    ERROR  "EgressBlocked: could not connect to partner-crm.example.com (ConnectError …). The record for SSN [REDACTED-SSN] was not sent."
    └── model → <model>            LLM
```
