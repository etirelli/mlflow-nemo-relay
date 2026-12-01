# Troubleshooting

Start with `make status`, `make logs`, `make collector-logs` and `make span-metrics`.
For OpenShell installation and CLI problems (Agent Sandbox preflight, Landlock,
SCC, `BadSignature` after a reinstall, the gateway port-forward) see
[`uc1-rhoai-openshell/docs/troubleshooting.md`](../../uc1-rhoai-openshell/docs/troubleshooting.md):
the setup is the same, with the gateway `uc3-ocp` on port 18081.

## The eval Job fails before the evaluation starts

The Job prints the gateway status and one line per sandbox first.

- **`cannot reach the OpenShell gateway`.** Check `oc get svc openshell` in the
  namespace and that the Secret `openshell-client-tls` exists (the chart creates
  it). After `make openshell-uninstall` + `make openshell-install` the chart
  regenerates its PKI; the Job mounts the new Secret automatically.
- **`uc3-agent-policy-vN: NOT READY`.** The forward started but the agent didn't
  answer `/healthz`. Check `make status` (the sandboxes must be `Ready`) and
  `make logs`. The Job prints each forward's log on failure.
- **The ports differ.** The Job forwards `POLICY_V*_LOCAL_PORT`, which must be the
  ports the agents bind inside the sandboxes. After changing them in `config.env`,
  run `make sandboxes` before `make eval`.

## The evaluation logs no latency (`latency_p95_s` missing)

Work along the metrics path:

1. **Traces reach the collector.** `make span-metrics` must show
   `uc3_spans_calls_total{…span_name="support-request"…}` for each `demo_policy`.
   If not, see "No traces in MLflow" below.
2. **The RHOAI stack scrapes the collector.**
   `oc get --raw "/api/v1/namespaces/redhat-ods-monitoring/services/data-science-collector-targetallocator:80/proxy/scrape_configs"`
   must list `serviceMonitor/<ns>/uc3-span-metrics/0`. The ServiceMonitor selects
   the operator's base Service by `app.kubernetes.io/instance=<ns>.uc3-otel` and
   port `prometheus`.
3. **The RHOAI collector converts them.** If the stack only has `up`,
   `target_info` and `scrape_*` series for the collector, check
   `oc logs -n redhat-ods-monitoring data-science-collector-collector-0 | grep 'duplicate label'`.
   A span-metric label that collides with a resource attribute drops the whole
   metric family (OBS-10); the `transform/span-metrics-labels` processor removes
   `service.name`. After a label change, the previous collector pod's series keep
   logging the error for a while (the RHOAI exporter holds them in memory); the
   current pod's series arrive normally.
4. **The query path.** On OpenShift AI 3.6, the series are relabeled to
   `namespace=redhat-ods-monitoring` (OBS-2): run `make monitoring-access`.
5. **Timing.** The span metrics flush every 15 s, then two 30 s scrape hops.
   The Job waits 90 s after each policy's load.

## No traces in MLflow

1. `make collector-logs`: export errors (401/403 from MLflow, TLS errors).
2. 403: the collector's Role names `TRACE_EXPERIMENT`; after recreating
   experiments, run `make deploy` again (it looks up the experiment id).
3. Nothing reaches the collector: check the relay endpoint in the gateway config
   (`oc get cm openshell-config -o yaml`) and run `make sandboxes` (it fails fast
   when the relay is off).

## The collector warns that `"spanmetrics" alias is deprecated`

Older copies of the template used the `spanmetrics` component name. Collector
0.158 calls it `span_metrics`; `make deploy` with the current template fixes it.

## `guardrail_eval_p95_ms` is higher than in `uc3-rhoai`

That's expected. Here it's the Relay guardrail span's duration (callback plus
Relay's scope bookkeeping); `uc3-rhoai` timed only the callback. See
[architecture.md](architecture.md#2-latency-and-decisions-come-from-the-traces-not-from-metrics).

## Ports 8000–8002 are in use

They're shared with `uc3-rhoai`, `uc3-community` and the UC1 demos. Stop their
forwards first (`make down` there, or `openshell -g uc1-ocp forward stop …`).

## The LLM call fails with `403 policy_denied` or 401

The provider allows only `POST <prefix>/chat/completions` on the host from
`LLM_BASE_URL`. After changing the URL: `make provider-reset sandboxes`. For 401,
`make provider` updates the key from the Secret.

## The gate says NOT MET

See [`uc3-community/docs/troubleshooting.md`](../../uc3-community/docs/troubleshooting.md):
LLM variance, the latency budget, missing cases.
