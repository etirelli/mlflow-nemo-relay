# Demo script: 6 minutes

**Audience:** platform and ML engineers, security-minded architects, OpenShift AI customers.
**Message:** *Relay keeps sensitive data out of the evidence. OpenShell, running
on OpenShift, keeps the agent from sending it anywhere it shouldn't. MLflow in
OpenShift AI shows engineers what happened, without the sensitive data.*

## Before you present (T-15 min)

```bash
cd demos/uc1-rhoai-openshell
make check                        # cluster, MLflow, Agent Sandbox, gateway, LLM Secret
make up                           # or: make up-scripted (no LLM, fully deterministic)
make demo                         # warms everything up; expect "18/18 checks passed"
```

Open five tabs or windows:
1. http://localhost:8000: the chat UI. The header shows `sandbox: uc1-agent-redacted`.
2. MLflow in OpenShift AI (`make up` prints the URL), experiment
   **uc1-rhoai-openshell-redacted** → *Traces*.
3. MLflow, experiment **uc1-rhoai-openshell-baseline** → *Traces*.
4. A terminal in `demos/uc1-rhoai-openshell`, with `openshell/policy.yaml` open next to it.
5. Optional, to open with the architecture: [architecture-slide.html](architecture-slide.html) in
   fullscreen (`F`). Step through it with `→`; `1`–`5` jump to the numbered flows.

Tip: `make term` (the OpenShell TUI) in a second terminal shows denials live.

---

## 1. The problem (30 s)

> "This support agent looks customers up by Social Security number. Two things
> can go wrong: the SSN ends up in traces that many people can read, or a tool,
> a bad integration or a prompt injection sends customer data somewhere it
> should never go. Today we handle both, on OpenShift, and engineers keep full
> visibility."

## 2. The agent runs in a sandbox, on the cluster (60 s)

```bash
make status
#  two sandboxes, two forwards;
#  pods: openshell-0 (gateway), os-supervisor-… (one per sandbox),
#        default--uc1-agent-redacted / -baseline (the agents), uc1-otel-collector
```

> "OpenShell runs right in this OpenShift project, from its Helm chart, under
> the default restricted SCC: no privileged pods, no added capabilities. Each
> sandbox is two pods. The agent's pod has no network of its own; a
> NetworkPolicy lets it talk only to its supervisor."

Show `openshell/policy.yaml`, then `make policy-show`:

> "The base policy allows no destination at all. The only rule comes from the
> LLM provider: the agent's Python process may call one endpoint, chat
> completions, on one host. The provider also holds the API key, so the
> sandbox never sees it. Not even MLflow is reachable: traces leave through
> OpenShell's agent trace relay."

## 3. Run a lookup (60 s)

In the chat UI, with **Redacted** selected:

- **Successful lookup**: a green `lookup_customer: success` chip.
- **Lookup that times out**: a red `error` chip and a plain explanation.

> "The chat shows the real SSN. The engineer is entitled to it, and the tool
> got it. Nothing about execution changed."

## 4. Block an exfiltration attempt (60 s)

Click **Sync to partner CRM (blocked by sandbox)**. The agent looks the
customer up (green), then calls `notify_partner_crm` and gets an amber chip,
**blocked by OpenShell policy**.

```bash
make deny-log
#  NET:REFUSE [MED] DENIED partner-crm.example.com [reason:policy_dns_ineligible]
#  NET:OPEN [MED] DENIED /usr/bin/python3.12(0) -> partner-crm.example.com:443 [reason:transparent_tcp_policy_denied]
make probe
#  BLOCKED: https://pypi.org/simple/ …
#  BLOCKED: https://partner-crm.example.com/… …
#  BLOCKED: https://<gateway>/mlflow/v1/traces …
#  BLOCKED: https://mlflow.redhat-ods-applications.svc:8443/mlflow/v1/traces …
#  BLOCKED: http://uc1-otel-collector:4318/v1/traces …
```

> "The tool really tried. The boundary refused, before a byte left the pod, and
> logged which binary tried to go where. The agent can't reach MLflow either,
> not through the gateway and not through the service."

## 5. Inspect in MLflow (90 s)

Click **view trace in MLflow** on the CRM reply (it opens the project's workspace).

- **Trace list:** previews read `… SSN [REDACTED-SSN] …`.
- **CRM trace:** `customer-lookup-request → customer_lookup_agent → tools →
  notify_partner_crm`, status **ERROR**, output `EgressBlocked: could not
  connect to partner-crm.example.com … The record for SSN [REDACTED-SSN] was not sent.`
- **Span attributes:** `demo.sandbox = uc1-agent-redacted`, plus
  `openshell.sandbox.id` and `openshell.telemetry.source = agent`, stamped by
  the supervisor, not the agent.

> "Engineers see that the agent attempted a prohibited action, what the policy
> decided, and where in the run. The SSN never reached MLflow. And MLflow knows
> which sandbox each trace came from, in a way the agent can't forge."

## 6. Who writes to MLflow (30 s)

> "The only MLflow identity here is the collector's service account. Its Role
> names two experiments, get and update only. The agent holds no MLflow
> credential at all. That's ordinary OpenShift RBAC on MLflow workspaces."

## 7. Before / after (30 s)

Switch the UI toggle to **Baseline (no redaction)**, run **Successful lookup**,
and open its trace in tab 3.

> "Same image, same sandbox policy, same provider. Without Relay's redaction the
> SSN is all over the trace. OpenShell controls *where* data goes. Relay controls
> *what* is in the telemetry. You need both."

## 8. Proof and close (30 s)

```bash
make verify        # 18/18
```

> "Relay sanitizes telemetry before export. OpenShell, on OpenShift, confines
> the agent to the destinations you approve and holds its secrets. MLflow in
> OpenShift AI lets engineers investigate tool outcomes, including denials,
> without exposing sensitive inputs."

---

## Optional: L7 on an allowed host (30 s)

```bash
openshell -g uc1-ocp sandbox exec -n uc1-agent-redacted -- python -c \
  "import httpx; print(httpx.get('<LLM_BASE_URL>/models').text[:160])"
# {"error":"policy_denied","policy":"_provider_uc1_llm","rule":"GET /v1/models",...}
```

> "Even on the one allowed host, only the one allowed call goes through."

## Recording a video

- Use `make up-scripted` for deterministic output and no LLM latency.
- Log in to the MLflow tabs (OpenShift OAuth) before you start recording.
- Keep `make term` in a side window for the denial moment.
