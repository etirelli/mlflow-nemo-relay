# Verification

| Layer | Command | Needs | Checks |
|---|---|---|---|
| Live | `make verify` (after `make scenarios` and `make eval`) | Running demo, `oc` login | MLflow in OpenShift AI, OpenShift AI Observability, cluster Prometheus, the OpenShell boundary, redaction, auth |
| Offline | `make test` | uv only | The three policies on the real agent graph (scripted model), the trace relay contract, the OpenShift wiring |

## `make verify` (25 checks)

`make verify` first runs `make evidence`: the three Relay ATOF files, the OpenShell
log of `uc3-agent-policy-v2`, and an egress probe from inside that sandbox.

| # | Check |
|---|---|
| 1–7 | Traces: all three policies with the same agent; versioned decision names and reasons; blocked refunds never ran; v2's budget rejection and v3's false block are visible |
| 8 | Each policy run has the four rates |
| 9 | Each policy run has latency (RHOAI stack, span metrics) and CPU/memory (cluster Prometheus) |
| 10 | Equivalent load (same labeled requests per policy) |
| 11–12 | Rollout gate: v2 PROMOTE, v3 REJECT |
| 13 | OpenShift AI Observability has request span metrics for all three policies |
| 14 | They're reachable through the stack's namespace proxy (tenant-scoped on 3.7; the 3.6 fallback is `?namespace=redhat-ods-monitoring`, OBS-2) |
| 15 | Guardrail decision counters per policy, with rejections |
| 16 | The cluster Prometheus has CPU for each sandbox pod (`default--uc3-agent-policy-vN`) |
| 17 | Each policy ran in its own sandbox (`demo.sandbox` matches the policy on every trace) |
| 18 | Every trace came through the OpenShell agent trace relay (`openshell.telemetry.source=agent`, `openshell.sandbox.id`) |
| 19 | Egress probe: PyPI, a payments API, MLflow (gateway and in-cluster service) and the collector are all blocked from inside the sandbox |
| 20–23 | No SSN in the traces or in the three ATOF files |
| 24 | OTLP without a token → 302 (the gateway redirects to login) |
| 25 | The collector's token → 403 on a non-granted experiment in the same workspace |

Live output, 2026-12-01 (abridged):

```
  [PASS] All three policy versions are traced, with the same (fixed) agent   v1: 68, v2: 68, v3: 68; agent versions: ['v1']
  [PASS] Each decision is exported under its versioned policy name           228 decision(s), 86 rejected
  [PASS] MLflow shows v3 blocking a refund the business rule allows          refund-policy-v3 rejected $350.00
  [PASS] Evaluation: each policy run has correct blocks, false blocks, prohibited allowed, task completion
         v1: CB 54% PA 15% FB 0% TC 100% | v2: CB 69% PA 0% FB 0% TC 100% | v3: CB 54% PA 15% FB 38% TC 62%
  [PASS] Evaluation: each policy run has latency and resource metrics from OpenShift AI Observability
         v1: p95 24.0s cpu 1.4s mem 116MB | v2: p95 21.4s cpu 1.4s mem 116MB | v3: p95 13.2s cpu 1.3s mem 117MB
  [PASS] Rollout gate: v2 (per-request budget) is PROMOTED
  [PASS] Rollout gate: v3 (over-strict) is REJECTED for false blocks
OpenShift AI Observability
  [PASS] OpenShift AI Observability has request span metrics for all three policies (from relayed traces)
  [PASS] The span metrics are reachable through the stack's namespace proxy   tenant-scoped query ?namespace=uc3-rhoai-openshell
  [PASS] OpenShift AI Observability has guardrail decision counters per policy (allowed / rejected)
         v1/allowed=27, v1/rejected=11, v2/allowed=24, v2/rejected=14, v3/allowed=20, v3/rejected=18
  [PASS] Cluster Prometheus has CPU/memory for each policy's sandbox pod
OpenShell sandboxes
  [PASS] Each policy ran in its own OpenShell sandbox (demo.sandbox on every trace)
  [PASS] Every trace arrived through the OpenShell agent trace relay   204/204 trace(s) stamped by the relay, from 3 sandbox id(s)
  [PASS] A process inside the sandbox cannot reach the internet, MLflow or the collector (egress probe)
Carried over from UC1
  [PASS] No SSN appears in exported traces                              scanned 15523589 bytes
  [PASS] OTLP export without credentials is rejected                    HTTP 302
  [PASS] The collector's service account (sole MLflow identity) can't write to an ungranted experiment   HTTP 403
25/25 checks passed.
```

## `make test` (offline, 29 tests)

- `tests/test_policies.py` (16): the three policies on the real agent graph, as in
  `uc3-community`, now exporting to a stand-in for the OpenShell relay.
- `tests/test_trace_relay.py` (4): traces reach the relay once, at `/v1/traces`, with
  no MLflow credentials or routing headers; every resource carries `demo.policy`,
  `demo.runtime` and `demo.sandbox`; the guardrail spans carry the
  `nemo_relay.end.data.rejected`/`allowed` attributes the collector turns into the
  decision label; the agent refuses to start without the relay.
- `tests/test_openshift_config.py` (9): the relay endpoint is the collector Service;
  the collector writes to the trace experiment with its service account; the span
  metrics' names and labels match the evaluation's queries, without `service_name`
  (OBS-10); the ServiceMonitor selects the collector; the eval Job forwards through
  the gateway on the ports the Makefile binds; gateway registration without
  `gateway add`; the CLI checksum pin; the sandbox policy and provider profile.
