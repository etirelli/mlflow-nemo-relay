# Verification

## `make verify` (live, 18 checks)

`make verify` first runs `make evidence`, which copies out of the sandboxes:

- `telemetry/atof-redacted.jsonl`, `atof-baseline.jsonl`: Relay's local event streams;
- `telemetry/openshell-uc1-agent-redacted.log`: the sandbox log (OCSF events, denials);
- `telemetry/egress-probe-uc1-agent-redacted.txt`: an egress probe run inside the
  sandbox against PyPI, the partner CRM, MLflow through the gateway, the MLflow
  service, and the collector.

Then it reads the traces back from MLflow in OpenShift AI as you (`oc whoami -t`,
workspace `NAMESPACE`) and checks:

| # | Check | Proves |
|---|---|---|
| 1 | Redacted experiment has traces | The relay → collector → MLflow path works |
| 2 | A TOOL span with status OK | Successful lookups are visible |
| 3 | A TOOL span with status ERROR | Failures are visible |
| 4 | Tool spans chain up to `customer-lookup-request` | Each call keeps its place in the run |
| 5 | Tool spans have non-zero durations | Timing is useful |
| 6 | The timeout error still says what failed | Redaction keeps failures understandable |
| 7 | No SSN anywhere in the redacted traces | Relay redaction covers spans, attributes, inputs/outputs, previews |
| 8 | `[REDACTED-SSN]` markers are present | The sanitizer ran; the data wasn't just missing |
| 9 | With LLM protection on, the LLM saw references only, and the lookup succeeded | The opt-in request intercepts work |
| 10 | No SSN in the redacted ATOF file | The local copy is sanitized too |
| 11 | The baseline experiment *does* contain SSNs | The control: checks 7 and 10 are meaningful |
| 12 | Traces carry `demo.sandbox = uc1-agent-redacted` | The agent ran in the sandbox |
| 13 | The partner CRM call is an ERROR span with `EgressBlocked` | MLflow shows the denial and its reason |
| 14 | The sandbox log has `DENIED partner-crm.example.com` | OpenShell's own record of the denial |
| 15 | The egress probe is BLOCKED for every target | No internet, no MLflow (gateway or service), no direct collector access from the workload |
| 16 | Every trace carries `openshell.telemetry.source=agent` and an `openshell.sandbox.id` | Every trace came through the agent trace relay; the attribution can't be forged by the agent |
| 17 | OTLP without a token is rejected (302 at the gateway) | MLflow ingestion is authenticated |
| 18 | The collector's token gets 403 on an experiment its Role doesn't name | Least privilege: the only MLflow identity in the demo is scoped to two experiments |

Expected result: `18/18 checks passed.` The live run on 2026-11-30 (ROSA 4.22,
OpenShell 0.1.9) passed all 18.

The LLM key check isn't in `verify` because it needs the Secret's value; to run it
by hand without printing the key:

```bash
K=$(oc get secret <secret> -n <ns> -o jsonpath='{.data.api-key}' | base64 -d)
V=$(openshell -g uc1-ocp sandbox exec -n uc1-agent-redacted -- sh -c 'printf %s "$LLM_API_KEY"')
[ -n "$V" ] && [ "$V" != "$K" ] && echo "placeholder (${V:0:10}...)"; unset K V
```

## `make test` (offline, 16 tests)

No cluster, sandbox, LLM or MLflow: the tests run the real agent with the scripted
model and the real Relay policy files against a local OTLP receiver that stands in
for the agent trace relay.

| File | Covers |
|---|---|
| `test_redaction.py` | No SSN in redacted exports or ATOF; baseline leaks; the timeout error stays readable |
| `test_llm_protection.py` | The LLM request carries references; the tool gets the real SSN |
| `test_sandbox_egress.py` | A simulated OpenShell denial becomes a readable `EgressBlocked` ERROR span with the SSN redacted |
| `test_trace_relay.py` | Export goes to `OTEL_EXPORTER_OTLP_ENDPOINT` once, with the routing attributes |
| `test_openshift_config.py` | The relay endpoint is the collector Service; the gateway values let OpenShift assign UIDs; the collector sends the SA token, workspace and experiment headers and routes by mode; the Role names two experiments; the base policy allows no destination; the provider allows only chat completions from the image's interpreter |

## `make lint`

- `openshell-prover check` on the sandbox policy;
- `oc apply --dry-run=server` on the rendered template;
- `helm template` with `openshell/values-openshift.yaml`.
