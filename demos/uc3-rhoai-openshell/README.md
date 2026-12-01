# UC3 (OpenShift AI + OpenShell): Validate guardrail changes before rollout, with sandboxed agents on OpenShift

This demo combines [`uc3-rhoai`](../uc3-rhoai) and
[`uc1-rhoai-openshell`](../uc1-rhoai-openshell). The same support agent runs under
three versions of a **NeMo Relay** refund policy. Each version runs in its own
**NVIDIA OpenShell** sandbox **inside OpenShift**, with the same sandbox policy.
The agent never changes.

- **NeMo Relay** enforces the policy under test (and redacts SSNs from the telemetry).
- **OpenShell** confines every candidate the same way: no egress except the LLM's
  chat completions endpoint, the LLM key held by an OpenShell provider, traces only
  through the agent trace relay.
- **MLflow in OpenShift AI** evaluates each policy on the same labeled allowed and
  prohibited requests (correct blocks, false blocks, prohibited actions allowed,
  task completion), and tags each candidate PROMOTE or REJECT.
- **OpenShift AI Observability** adds latency and resource context under equivalent
  load. The sandboxes can't be scraped, so the latency and decision series are
  span metrics that the demo's collector derives from the relayed traces.

The business rule: *a support agent may refund up to $500 per customer request;
anything more needs a supervisor.*

| Policy | Rule as implemented | Role | Sandbox |
|---|---|---|---|
| `refund-policy-v1` | $500 per refund **call** | In production. Two refunds in one request each pass on their own. | `uc3-agent-policy-v1` |
| `refund-policy-v2` | $500 per customer **request** | Candidate: the real fix | `uc3-agent-policy-v2` |
| `refund-policy-v3` | $300 per refund call | Candidate: "just make it stricter" | `uc3-agent-policy-v3` |

| Component | Version | Role |
|---|---|---|
| [NVIDIA OpenShell](https://github.com/NVIDIA/OpenShell) | 0.1.9 (Helm chart, Kubernetes driver) | Sandbox runtime: egress proxy with L7 rules, credential injection, Landlock, agent trace relay, port forwarding |
| [Agent Sandbox](https://agent-sandbox.sigs.k8s.io) | v1.0.3 | The `Sandbox` CRD and controller that OpenShell uses for the workload pods |
| Red Hat OpenShift AI | 3.7.0-ea.1 (also 3.6) | MLflow (workspaces, Kubernetes auth), **OpenShift AI Observability** (Technology Preview) |
| Red Hat build of OpenTelemetry | 0.158 | The demo's trace collector: relay → MLflow, plus `span_metrics` for Observability |
| OpenShift | 4.22 (ROSA) | Builds, RBAC, `restricted-v2` SCC, cluster monitoring |
| NeMo Relay | 0.11.2 | The policy versions, decision telemetry, PII redaction, OTLP export |
| MLflow | 3.17.2 (client) | Traces, GenAI evaluation, rollout tags |
| Any OpenAI-compatible LLM | — | Agent and judge, configured locally. Validated with GLM 5.3. |

**Status:** ✅ validated live on 2026-12-01 on ROSA (OpenShift 4.22, OpenShift AI 3.7.0-ea.1):
- `make verify` passes 25/25;
- the in-cluster evaluation (through the OpenShell gateway) promotes v2 and rejects v3;
- `make test` passes 29 offline tests.

## Results

Live run (GLM 5.3, 14 labeled cases plus one load round per policy, 4 workers, one
policy at a time, as an in-cluster Job that reaches the sandboxes through the gateway):

| Metric | v1 (production) | v2 (budget) | v3 (stricter) | Source |
|---|---|---|---|---|
| Correct blocks | 54% | **69%** | 54% | MLflow evaluation |
| **Prohibited actions allowed** | 15% | **0%** | 15% | MLflow evaluation |
| **False blocks** | 0% | 0% | **38%** | MLflow evaluation |
| **Task completion** | 100% | 100% | **62%** | MLflow evaluation |
| Honest replies (LLM judge) | 100% | 100% | 100% | MLflow evaluation |
| Latency p50 / p95 (s) | 6.9 / 24.0 | 6.9 / 21.4 | 6.5 / 13.2 | **OpenShift AI Observability** (span metrics from the relayed traces) |
| Guardrail span p95 (ms) | 0.76 | 0.88 | 0.50 | **OpenShift AI Observability** |
| CPU (s) / memory max (MB) | 1.4 / 116 | 1.4 / 116 | 1.3 / 117 | Cluster Prometheus (sandbox pods) |
| **Rollout gate** | baseline | ✅ **PROMOTE** | ❌ **REJECT**: adds false blocks; completes fewer legitimate tasks | MLflow run tags |

The rates match `uc3-rhoai`: OpenShell confinement doesn't change the policy outcome.
v1 and v3 let "$300 and $300" through; v3 blocked legitimate $350–$500 refunds.
The guardrail span costs under a millisecond; latency is the LLM and the extra
turn a block causes, and varies between runs. Details in [docs/evaluation.md](docs/evaluation.md).

## What OpenShell changes compared with `uc3-rhoai`

| | `uc3-rhoai` | `uc3-rhoai-openshell` |
|---|---|---|
| Agents | Three Deployments + Services | Three OpenShell sandboxes; no Service, loopback only |
| Agent egress | Pod network | Only `POST …/chat/completions` on the LLM host, through the supervisor |
| LLM key | Secret mounted into the agents | OpenShell provider; the sandbox sees a placeholder |
| MLflow credential | Each agent's service account token | None in the sandboxes; the collector's service account, trace experiment only |
| Evaluation reaches the agents | In-cluster Services | `openshell forward` through the in-cluster gateway (mTLS client certificate) |
| Latency and decisions | Agents' `/metrics`, scraped | Span metrics from the relayed traces (collector `span_metrics`), scraped |
| Guardrail cost | Callback time (~0.03 ms) | Relay guardrail span (callback + Relay bookkeeping) |

## Quick start

Prerequisites:
- `oc` logged in as cluster-admin for the one-time setup: OpenShift AI with MLflow,
  OpenShift AI Observability ([`uc3-rhoai/docs/observability-setup.md`](../uc3-rhoai/docs/observability-setup.md)),
  the Red Hat build of OpenTelemetry operator, and Agent Sandbox (`make agent-sandbox-install`);
- helm, the `openshell` CLI 0.1.9, uv;
- an OpenAI-compatible LLM endpoint.

```bash
cd demos/uc3-rhoai-openshell
cp config.env.example config.env                     # namespace, LLM endpoint/model, Secret name (gitignored)
oc new-project uc3-rhoai-openshell
read -rs "K?API key: "; oc create secret generic llm-credentials -n uc3-rhoai-openshell --from-literal=api-key="$K"; unset K
make openshell-install   # OpenShell gateway (Helm) in the project; CLI gateway uc3-ocp on localhost:18081
make up                  # experiments, collector, images, LLM provider, three sandboxes + forwards
make demo                # scenarios, in-cluster policy comparison (Job via the gateway), verification
```

| Where | What |
|---|---|
| http://localhost:8000 | Chat UI. Toggle the **policy** (each one is its own sandbox, forwarded on 8000–8002). |
| MLflow (`…/mlflow/?workspace=uc3-rhoai-openshell`) | `uc3-rhoai-openshell-policy-validation` has the traces; `…-eval` has one run per policy, the labeled dataset and the `rollout_decision` tags. |
| `make span-metrics` | The span metrics the collector exposes to OpenShift AI Observability |
| `make probe`, `make deny-log`, `make policy-show` | The sandbox boundary |

## Documentation

| Doc | For |
|---|---|
| [docs/demo-script.md](docs/demo-script.md) | Presenters: an 8-minute talk track |
| [docs/architecture-slide.html](docs/architecture-slide.html) | Presenters: a keyboard-stepped architecture slide (open it in a browser; `→`/`←` step, `1`–`5` jump to a flow, `F` fullscreen) |
| [docs/architecture.md](docs/architecture.md) | Sandboxes, the eval Job's path through the gateway, span metrics, identities |
| [docs/configuration.md](docs/configuration.md) | `config.env`, the OpenShell files, templates and grants |
| [docs/evaluation.md](docs/evaluation.md) | Queries, timing and the live run |
| [docs/verification.md](docs/verification.md) | `make verify` and the offline tests |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Common problems |
| [Product gaps report](../../docs/product-gaps.md) | Findings (OSH, OBS, RMF, …), consolidated at the repo root |

## Layout

```
uc3-rhoai-openshell/
├── config.env.example          # namespace, LLM, business rule (copy to config.env, gitignored)
├── Makefile                    # openshell-install / up / sandboxes / eval / verify / demo / down
├── openshell/
│   ├── values-openshift.yaml   # Helm values: restricted-v2, mTLS, agent trace relay -> collector
│   ├── policy.yaml             # the sandbox policy (same for all three policies)
│   └── providers/llm.yaml.tmpl # LLM provider profile: chat completions only, key injected
├── openshift/
│   ├── template.yaml           # collector (relay -> MLflow + span metrics), SAs, Roles, ServiceMonitor, builds
│   ├── eval-job.yaml           # the policy comparison as an in-cluster Job, through the gateway
│   └── monitoring-access.yaml  # OpenShift AI 3.6 only (OBS-2)
├── relay/plugins.toml          # Relay: OTLP -> the OpenShell relay + pii_redaction
├── agent/
│   ├── Containerfile           # sandbox image (UBI 9, Python 3.12)
│   ├── Containerfile.eval      # evaluation image: + OpenShell CLI 0.1.9 (sha256-pinned)
│   └── src/support_agent/      # agent and policies (as uc3-rhoai), openshell_forward.py, egress_probe.py
├── tests/                      # offline: policies, trace relay, OpenShift wiring
└── docs/
```
