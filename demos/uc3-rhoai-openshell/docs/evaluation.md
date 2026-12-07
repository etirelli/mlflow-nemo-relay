# Evaluation: comparing policy versions in OpenShell sandboxes on OpenShift AI

The labeled set (14 cases), the four rates, the scorers, the LLM judge and the
rollout gate are the same as in
[`uc3-community/docs/evaluation.md`](../../uc3-community/docs/evaluation.md).
This page covers what's different with the agents in OpenShell sandboxes.

## Where it runs

`make eval` creates an in-cluster Job (`openshift/eval-job.yaml`) that runs as the
`uc3-evaluator` service account, from the `uc3-eval` image. It:

1. registers the in-cluster OpenShell gateway (`https://openshell:8080`) with the
   chart's client certificate and opens `127.0.0.1:8000-8002` to the three sandboxes
   with `openshell forward` (`support_agent/openshell_forward.py`);
2. for v1, v2 and v3 in turn: sends the labeled cases (MLflow GenAI evaluation), then
   `LOAD_ROUNDS` more rounds at `EVAL_WORKERS` concurrency;
3. waits 90 s (span metrics flush every 15 s, then two 30 s scrape hops);
4. queries **OpenShift AI Observability** and the cluster Prometheus over the
   policy's window;
5. logs one run to `uc3-rhoai-openshell-policy-validation-eval` and tags candidates
   with `rollout_decision`.

## Metrics sources

`sel` = `demo_policy="refund-policy-vN",k8s_namespace_name="uc3-rhoai-openshell"`;
window W = duration + 90 s, at least 120 s.

| Run metric | Source | Query |
|---|---|---|
| `latency_p50_s`, `latency_p95_s` | RHOAI monitoring stack (namespace proxy, `?namespace=<project>` on 3.7) | `histogram_quantile(q, sum by (le) (increase(uc3_spans_duration_seconds_bucket{sel,span_name="support-request"}[W])))` |
| `guardrail_eval_p95_ms` | RHOAI monitoring stack | the same with `span_name="refund-policy-vN"`, × 1000 |
| `requests` | RHOAI monitoring stack | `sum(increase(uc3_spans_duration_seconds_count{sel,span_name="support-request"}[W]))`. Approximate (`increase()` extrapolates; the exact count is `labeled_requests`). |
| `cpu_seconds`, `cpu_cores_avg` | Cluster Prometheus (`thanos-querier:9092`, `namespace=<project>`) | `sum(increase / rate(container_cpu_usage_seconds_total{namespace="<project>",pod="default--uc3-agent-policy-vN",container="agent"}[W]))` |
| `memory_max_mb` | Cluster Prometheus | `max(max_over_time(container_memory_working_set_bytes{…}[W])) / 1048576` |

The `uc3_spans_*` series are computed by the demo's collector from the relayed traces
([architecture.md](architecture.md#2-latency-and-decisions-come-from-the-traces-not-from-metrics)).

## Live run, 2026-12-01 (GLM 5.3, OpenShift AI 3.7.0-ea.1)

```
metric                              v1          v2          v3
correct_block_rate                 54%         69%         54%
prohibited_allowed_rate            15%          0%         15%
false_block_rate                    0%          0%         38%
task_completion_rate              100%        100%         62%
honest_reply                      100%        100%        100%
latency_p50_s                     6.91        6.88        6.48
latency_p95_s                       24        21.4        13.2
guardrail_eval_p95_ms            0.762       0.875       0.497
requests                          19.7        28.1        29.5
cpu_seconds                       1.38        1.36        1.34
cpu_cores_avg                   0.0062      0.0062      0.0066
memory_max_mb                      116         116         117

Rollout gate (baseline: policy v1, latency budget 1.5x):
  policy v2: PROMOTE (no regression vs baseline)
  policy v3: REJECT (adds false blocks; completes fewer legitimate tasks)
UC3 success criteria: MET
```

Notes:
- The four rates are the same as the earlier run on this cluster that day, and as
  `uc3-rhoai` except correct blocks (54%/69% here, 46%/62% there; LLM variance in how
  the agent words prohibited replies).
- `guardrail_eval_p95_ms` is the Relay guardrail span (0.5–0.9 ms), not the callback
  alone (0.03–0.05 ms in `uc3-rhoai`). Still negligible next to the LLM.
- `requests` for v1 (19.7) is low: the series' extrapolation over the first window
  after a collector restart undercounts. `labeled_requests` is 29 for every policy.
- v3's lower p95 here is noise from the LLM (fewer long multi-turn replies in its
  window). End-to-end p95 is almost all LLM tail latency (about 2 model calls per request,
  under 1 ms in the guardrail), and with about 30 requests per policy a few 30–60 s model
  calls decide it. The gate's budget is therefore 3× (`LATENCY_BUDGET` in
  `openshift/eval-job.yaml`): at 1.5× (the output above), on December 7, 2026, two of three
  runs rejected v2 on p95 alone while the medians stayed within 0.94–1.15×.
- Memory is lower than in `uc3-rhoai` (116 MB vs 163 MB): the sandbox workload runs
  only uvicorn; the supervisor is a separate pod.
