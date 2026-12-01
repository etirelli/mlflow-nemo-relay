# Troubleshooting

## Installing OpenShell

**`helm install` fails on the Agent Sandbox preflight.** The chart checks for the
`sandboxes.agents.x-k8s.io` API. Run `make agent-sandbox-install` (cluster-admin)
first, and wait for `deployment/agent-sandbox-controller` in `agent-sandbox-system`.

**Sandbox startup fails its Landlock or seccomp probe.** The node kernel needs
Landlock (RHCOS from OpenShift 4.19) and must let an unprivileged process add a
nested seccomp filter. Check with a throwaway sandbox:
`openshell -g uc1-ocp sandbox create --name probe --detach -- sleep 600`, then
`openshell -g uc1-ocp logs probe --source sandbox`.

**Gateway pods are rejected by the SCC.** The chart's default `runAsUser: 1000`
and `fsGroup: 1000` aren't in the namespace's range. Install with
`openshell/values-openshift.yaml` (`make openshell-install`), which nulls them.

## Connecting the CLI

**`invalid peer certificate: BadSignature`.** The CLI has a different CA than the
gateway. `openshell gateway add --local` writes its own TLS bundle into
`~/.config/openshell/gateways/<name>/mtls` and replaces any bundle copied there
before. `make gateway` copies the chart's bundle after registering; run it again.
The chart regenerates its PKI on a fresh install, so do the same after
`make openshell-uninstall` + `make openshell-install`.

**`Connect` errors after a while, or after `make openshell-install`.** The
`oc port-forward` died or the gateway pod restarted (a config change rolls it).
`make gateway-stop gateway` reconnects. Most targets run `make gateway` first.

**Commands act on the wrong gateway.** `openshell gateway add` selects the new
gateway; `make gateway` re-selects the previous one. The Makefile always passes
`-g uc1-ocp`; pass it yourself on manual commands.

## Sandboxes

**`make sandboxes` stops at "the OpenShell agent trace relay is off".** The
gateway config lacks `[openshell.gateway.otlp.agent]`. Check
`oc -n <ns> get cm openshell-config -o yaml`, run `make openshell-install`,
then `make sandboxes`.

**The agent never becomes ready on :8000.** `make logs` shows the sandbox's
output. Common causes: a missing `MLFLOW_EXPERIMENT_ID` (run `make bootstrap`),
or the LLM provider missing (`make provider`, or `LLM=scripted`).

**The image pull uses an old build.** `make sandboxes` pins the image by digest
from `istag/uc1-agent:latest`. After `make build`, recreate the sandboxes.

**The build fails with `toomanyrequests` from Docker Hub.** The sandbox image is
UBI-based and pulls from `registry.access.redhat.com`, and the collector is the
Red Hat build of OpenTelemetry image from `registry.redhat.io`. Docker Hub is
not involved; check the Containerfile's base image and the build's pull secret.

**`make deploy` times out waiting for `deployment/uc1-otel-collector`.** The
operator creates it from `opentelemetrycollector/uc1-otel`. Check
`oc describe opentelemetrycollector uc1-otel` and the operator logs in
`openshift-opentelemetry-operator`. If its webhook rejects the CR right after a
cluster upgrade, delete the operator pods (it detects cert-manager only at
startup; `oc rollout restart` is reverted by OLM).

## Traces

**No traces in MLflow.** Work along the path:
1. `make collector-logs`: export errors (401/403 from MLflow, TLS errors).
2. 403: the collector's Role names the experiments by name; check
   `REDACTED_EXPERIMENT`/`BASELINE_EXPERIMENT` match the experiments `make bootstrap`
   created, and re-run `make deploy`.
3. 302: the gateway redirected to the login page, so no token was sent. Check the
   collector runs as `uc1-trace-collector` and mounts its token.
4. Nothing reaches the collector: check the relay endpoint in the gateway config and
   that the Service `uc1-otel-collector` exists in the same namespace as the
   supervisor pods.

**Traces land in the wrong experiment.** The collector routes on the Relay
resource attribute `demo.relay_mode`; anything other than `baseline` goes to the
redacted experiment. The ids are looked up at `make deploy`; after deleting and
recreating experiments, run `make deploy` again.

## LLM

**The LLM call fails with `403 policy_denied`.** The provider rule allows only
`POST <prefix>/chat/completions` on the host from `LLM_BASE_URL`. After changing
the URL: `make provider-reset sandboxes`.

**401 from the LLM.** The key in the provider is stale: `make provider` updates it
from the Secret.

**The agent doesn't call `notify_partner_crm`.** Small models skip a casually
worded second tool call ([ENG-4](../../../docs/product-gaps.md#tooling-and-demo-engineering));
the scenario names the tool explicitly.
