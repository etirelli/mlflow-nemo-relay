# UC1 (OpenShift AI + OpenShell): Observe tool calls without exposing sensitive inputs, from a sandboxed agent on OpenShift

This demo combines [`uc1-rhoai`](../uc1-rhoai) and [`uc1-openshell`](../uc1-openshell).
The LangGraph agent runs in an **NVIDIA OpenShell** sandbox **inside OpenShift**:
the OpenShell gateway is installed in the cluster with its Helm chart, and its
Kubernetes compute driver runs each sandbox as a pair of pods. The traces go
to **MLflow in Red Hat OpenShift AI**.

- **NeMo Relay** controls *what the telemetry contains*. It redacts the SSN
  from every span before export.
- **OpenShell** controls *where the agent can connect and what it can touch*.
  It allows the LLM's chat completions endpoint, and nothing else. It also
  holds the LLM API key, so the sandbox only sees a placeholder.
- **MLflow in OpenShift AI** shows the evidence, in the project's workspace:
  tool outcomes, timing, and errors, including the connection the sandbox
  refused.

| Component | Version | Role |
|---|---|---|
| [NVIDIA OpenShell](https://github.com/NVIDIA/OpenShell) | 0.1.9 (Helm chart, Kubernetes driver) | Sandbox runtime: Landlock filesystem rules, a policy-enforced egress proxy (L7 for HTTP), credential injection through providers, the agent trace relay |
| [Agent Sandbox](https://agent-sandbox.sigs.k8s.io) | v1.0.3 | Kubernetes SIG controller and `Sandbox` CRD that OpenShell uses to create the workload pods |
| [NeMo Relay](https://github.com/NVIDIA/NeMo-Relay) (`nemo-relay[langgraph]`) | 0.11.2 | Agent runtime: managed tool/LLM execution, `pii_redaction` plugin, OTLP export |
| [LangGraph](https://github.com/langchain-ai/langgraph) / LangChain | 1.2 / 1.4 | The agent (`create_agent` with `NemoRelayMiddleware`) |
| MLflow in Red Hat OpenShift AI | 3.6 / 3.7 (MLflow 3.15 / 3.17) | Per-project workspace, Kubernetes RBAC on experiments, OTLP ingestion through the data science gateway |
| [Red Hat build of OpenTelemetry](https://docs.redhat.com/en/documentation/red_hat_build_of_opentelemetry/) (operator `opentelemetry-product`, `OpenTelemetryCollector` CR) | 0.158.0 | Receives the traces from the OpenShell relay, adds the collector's service-account token, routes each Relay mode to its experiment |
| OpenShift | 4.19+ (validated on 4.22, ROSA) | Landlock is in the RHCOS kernel from 4.19; OVN-Kubernetes enforces the sandbox NetworkPolicies |
| Any OpenAI-compatible LLM | — | Configured in `config.env`; the key comes from a Kubernetes Secret into an OpenShell provider. Or the built-in scripted model. |

> **Status:** validated end to end on 2026-11-30. Setup: ROSA (OpenShift 4.22.22,
> RHCOS 9.8, OVN-Kubernetes), OpenShift AI with MLflow, OpenShell chart 0.1.9,
> Agent Sandbox v1.0.3, LLM `rits/zai-org/glm-5-3` through an OpenAI-compatible
> endpoint. Result: `make demo` passes 18/18, and `make test` passes 16 offline
> tests. The sandboxes run under the default `restricted-v2` SCC: no privileged
> SCC, no added capability. Findings are in the consolidated
> [product gaps report](../../docs/product-gaps.md#nvidia-openshell).

## What the demo shows

1. **Run a customer lookup inside a sandbox on OpenShift.** The agent runs in
   the `uc1-agent-redacted` sandbox, a workload pod with no network of its
   own plus a supervisor pod. It looks up a synthetic customer by SSN
   (success), then one on a slow "legacy shard" (a controlled **timeout**).
2. **Sanitize and export.** Relay's `pii_redaction` plugin replaces the SSN
   with `[REDACTED-SSN]` before the OTLP exporter sees the data. The export
   leaves the sandbox through OpenShell's **agent trace relay**: the
   supervisor stamps `openshell.sandbox.id` on it and forwards it to the
   in-cluster collector. The collector writes it to MLflow with its own
   service account, whose Role names the two demo experiments only. The
   agent has no route to MLflow and holds no MLflow credential.
3. **Block an exfiltration path.** You ask the agent to *"sync the record to
   the partner CRM"*. The agent calls `notify_partner_crm`, and the sandbox
   refuses the connection to `partner-crm.example.com` before any data
   leaves. The tool reports `EgressBlocked: …`, and the agent explains it.
4. **Inspect in MLflow.** Each trace shows `customer-lookup-request → agent →
   tools → lookup_customer / notify_partner_crm`, with status (OK / ERROR),
   duration, and readable errors. The SSN appears nowhere in a trace. The
   root span carries `demo.sandbox = uc1-agent-redacted`, and every span
   carries the `openshell.sandbox.id` the supervisor stamped.
5. **Before/after.** A second sandbox, `uc1-agent-baseline`, runs the same
   image and policy without redaction, and its traces leak the SSN.
6. **Keep the SSN from the LLM (opt-in).** Tick *Keep SSN from the LLM* in the
   chat UI: two Relay request intercepts replace the SSN with a reference
   such as `SSN_REF_1` before the model sees it.
7. **Proof.** `make verify` collects evidence from the sandbox (the Relay ATOF
   file, the OpenShell deny log, an egress probe) and checks 18 criteria
   against MLflow in OpenShift AI.

## Quick start

Prerequisites:
- `oc` logged in to an OpenShift 4.19+ cluster with OpenShift AI and MLflow
  (`oc get mlflow mlflow` reports `Available`). The first install needs
  cluster-admin, for the cluster-scoped Agent Sandbox controller.
- The **Red Hat build of OpenTelemetry** operator (OperatorHub,
  `opentelemetry-product`, all namespaces). The OpenShift AI monitoring stack
  uses it too, so it is often already installed. It runs the trace collector.
- **helm** 3 or later, the **openshell** CLI 0.1.9, and **uv**.
- An OpenAI-compatible LLM endpoint and its API key in a Secret, or none at
  all with the scripted model.

```bash
cd demos/uc1-rhoai-openshell
cp config.env.example config.env          # set NAMESPACE, LLM_BASE_URL, LLM_MODEL, the key Secret
oc new-project uc1-rhoai-openshell
oc create secret generic llm-credentials -n uc1-rhoai-openshell --from-literal=api-key=...

make agent-sandbox-install                # one time per cluster (cluster-admin)
make openshell-install                    # OpenShell gateway in the namespace; registers it as `uc1-ocp`
make up                                   # experiments, collector, image build, LLM provider, sandboxes
make demo                                 # scenarios + evidence + 18 checks
```

`make up-scripted` runs everything with the deterministic scripted model
instead: no LLM, no provider, and no egress at all.

| URL / command | What |
|---|---|
| http://localhost:8000 | Chat UI (toggle *Redacted* / *Baseline*), forwarded from sandbox `uc1-agent-redacted` through the OpenShell gateway |
| http://localhost:8001 | Baseline agent, from sandbox `uc1-agent-baseline` |
| `https://<data-science-gateway>/mlflow/?workspace=<namespace>` | MLflow in OpenShift AI (`make up` prints it) |
| `make deny-log` | Connections the OpenShell policy denied |
| `make probe` | Run an egress probe inside the sandbox (PyPI, partner CRM, MLflow, the collector) |
| `make collector-logs` | The collector between the OpenShell relay and MLflow |
| `make policy-show` | The effective sandbox policy (base policy + the LLM provider's rule) |
| `make status` | Sandboxes, forwards, and the pods in the namespace |
| `make term` | OpenShell TUI, with live `action=deny` events |

`make down` deletes the sandboxes, the collector and the build objects, and
keeps the gateway, the provider and the experiments. `make clean` also deletes
the collected evidence. `make openshell-uninstall` removes the gateway.

## Documentation

| Doc | For |
|---|---|
| [docs/demo-script.md](docs/demo-script.md) | Presenters: a 6-minute talk track with click-by-click steps |
| [docs/architecture-slide.html](docs/architecture-slide.html) | Presenters: a keyboard-stepped architecture slide (open it in a browser; `→`/`←` step, `1`–`5` jump to a flow, `F` fullscreen) |
| [docs/architecture.md](docs/architecture.md) | OpenShell on OpenShift: the pods, the trace path, identity and RBAC |
| [docs/configuration.md](docs/configuration.md) | `config.env`, the Helm values, the sandbox policy and provider, the Relay policy |
| [docs/verification.md](docs/verification.md) | The 18 automated checks and the offline test suite |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Common problems and fixes |
| [Product gaps report](../../docs/product-gaps.md) | Validation status and findings (consolidated, repo root) |

## Layout

```
uc1-rhoai-openshell/
├── Makefile                # agent-sandbox-install / openshell-install / up / demo / verify / down / test / lint
├── config.env.example      # cluster-specific settings (copy to config.env, gitignored)
├── openshell/
│   ├── values-openshift.yaml      # OpenShell Helm values: restricted-v2 SCC, mTLS, agent trace relay -> collector
│   ├── policy.yaml                # sandbox policy: filesystem rules, no network destination of its own
│   └── providers/llm.yaml.tmpl    # LLM provider: POST <prefix>/chat/completions only, key injection
├── openshift/template.yaml # OpenTelemetryCollector + its MLflow identity (SA, Role, RoleBinding), trusted CA, image build
├── relay/
│   ├── plugins.redacted.toml      # Relay policy: OTLP -> OpenShell agent trace relay + pii_redaction
│   └── plugins.baseline.toml      # same exporters, no redaction
├── agent/
│   ├── Containerfile              # sandbox image on UBI 9 (built in-cluster)
│   └── src/customer_lookup_agent/ # agent, tools (incl. notify_partner_crm), app, egress probe, verify, bootstrap
├── tests/                  # offline pytest suite (simulated relay and denial, OpenShift wiring checks)
└── docs/
```

## Differences from `uc1-rhoai` and `uc1-openshell`

| | uc1-rhoai | uc1-openshell | uc1-rhoai-openshell |
|---|---|---|---|
| Where the agent runs | Deployment on OpenShift | OpenShell sandbox on Podman (laptop) | OpenShell sandbox on OpenShift (Kubernetes driver) |
| MLflow | OpenShift AI, project workspace | Upstream MLflow in compose | OpenShift AI, project workspace |
| Who writes the traces | The agent, with its service-account token | The collector, with basic auth | The collector, with its service-account token |
| Agent's route to MLflow | Direct, through the gateway | None (agent trace relay) | None (agent trace relay) |
| LLM key | Kubernetes Secret as an env var in the agent | OpenShell provider (optional) | Kubernetes Secret, copied into an OpenShell provider; the sandbox sees a placeholder |
| Extra tool | — | `notify_partner_crm`, blocked by policy | `notify_partner_crm`, blocked by policy |
| Experiments | `uc1-rhoai-*` | `uc1-openshell-*` | `uc1-rhoai-openshell-*` |
| Checks | 12 | 18 | 18 |
