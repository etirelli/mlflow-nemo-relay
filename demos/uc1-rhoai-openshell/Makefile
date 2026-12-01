# UC1 on Red Hat OpenShift AI, with the agents in NVIDIA OpenShell sandboxes: demo helpers.
#
# The OpenShell gateway runs in the cluster (Helm chart, Kubernetes compute driver). The two
# agents (redacted + baseline) are OpenShell sandboxes created from the same image with the
# same sandbox policy. Their traces leave through the OpenShell agent trace relay to an
# in-cluster OpenTelemetry Collector, which writes them to MLflow in OpenShift AI.
#
# Prerequisites: `oc` logged in as cluster-admin (first install only: Agent Sandbox and the
# OpenShell chart), helm, the openshell CLI 0.1.9, uv, and config.env (see config.env.example).

SHELL := /bin/bash
CONFIG ?= config.env
-include $(CONFIG)
export

OC ?= oc
HELM ?= helm
OPENSHELL_VERSION ?= 0.1.9
AGENT_SANDBOX_VERSION ?= v1.0.3
OPENSHELL_GATEWAY ?= uc1-ocp
OPENSHELL_GATEWAY_PORT ?= 18080
OPENSHELL := openshell -g $(OPENSHELL_GATEWAY)
OPENSHELL_PROVER ?= $(or $(shell command -v openshell-prover 2>/dev/null),/opt/homebrew/opt/openshell/bin/openshell-prover)
POLICY ?= openshell/policy.yaml

UV_RUN := cd agent && uv run --quiet
EVIDENCE_DIR := $(CURDIR)/telemetry
PF_DIR := $(CURDIR)/.port-forward

REDACTED_EXPERIMENT ?= uc1-rhoai-openshell-redacted
BASELINE_EXPERIMENT ?= uc1-rhoai-openshell-baseline
NOT_GRANTED_EXPERIMENT ?= uc1-rhoai-openshell-not-granted
REDACTED_SANDBOX ?= uc1-agent-redacted
BASELINE_SANDBOX ?= uc1-agent-baseline
REDACTED_AGENT_PORT ?= 8000
BASELINE_AGENT_PORT ?= 8001
LLM_API_KEY_SECRET_NAMESPACE ?= $(NAMESPACE)
LLM_API_KEY_SECRET_KEY ?= api-key
LLM_OS_PROVIDER ?= uc1-llm

# Browser/laptop-facing MLflow URL: the OpenShift AI data science gateway, unless set in config.env.
MLFLOW_PUBLIC_URI ?= $(shell h=$$($(OC) get route data-science-gateway -n openshift-ingress \
  -o jsonpath='{.spec.host}' 2>/dev/null); [ -n "$$h" ] && echo "https://$$h/mlflow")
# The collector reaches MLflow through the gateway too (the same path on OpenShift AI 3.6 and 3.7).
MLFLOW_TRACKING_URI ?= $(MLFLOW_PUBLIC_URI)

# The laptop talks to MLflow as the logged-in OpenShift user.
define user_mlflow_env
MLFLOW_TRACKING_URI=$(MLFLOW_PUBLIC_URI) MLFLOW_TRACKING_TOKEN=$$($(OC) whoami -t) MLFLOW_WORKSPACE=$(NAMESPACE) MLFLOW_DISABLE_AGENT_HINT=1
endef

# $(call experiment_id,<name>): print an MLflow experiment id, looked up as the cluster user.
experiment_id = curl -fsS -H "Authorization: Bearer $$($(OC) whoami -t)" -H "X-MLFLOW-WORKSPACE: $(NAMESPACE)" \
  "$(MLFLOW_PUBLIC_URI)/api/2.0/mlflow/experiments/get-by-name?experiment_name=$(1)" \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["experiment"]["experiment_id"])'

# The sandbox image, pinned by digest so a rebuild is never shadowed by a node's cached copy.
agent_image = $$($(OC) get istag uc1-agent:latest -n $(NAMESPACE) -o jsonpath='{.image.dockerImageReference}')

# LLM: openai (default; the endpoint from config.env, key held by the OpenShell provider) | scripted
LLM ?= openai
ifeq ($(LLM),scripted)
  LLM_ENV := --env LLM_PROVIDER=scripted
else
  LLM_ENV := --env LLM_PROVIDER=openai --env LLM_BASE_URL=$(LLM_BASE_URL) --env LLM_MODEL=$(LLM_MODEL) \
             --provider $(LLM_OS_PROVIDER)
endif

# OpenShell's relay sets OTEL_EXPORTER_OTLP_ENDPOINT, where the Relay policy file exports.
# With it set, Relay would also add its automatic exporter and export every span twice.
RELAY_AUTO_EXPORT_OFF := --env OTEL_TRACES_EXPORTER=none --env OTEL_LOGS_EXPORTER=none --env OTEL_METRICS_EXPORTER=none

# $(call create_sandbox,<name>,<mode>,<port>,<experiment>)
# The sandboxes get no MLflow credentials and no route to MLflow: Relay exports through
# the OpenShell agent trace relay, and the collector holds the MLflow identity.
define create_sandbox
	-@$(OPENSHELL) forward stop $(3) $(1) >/dev/null 2>&1
	-@$(OPENSHELL) sandbox delete $(1) >/dev/null 2>&1
	@# Deletion is asynchronous (no --wait flag in 0.1.9): wait until the name is free.
	@for i in $$(seq 1 90); do $(OPENSHELL) sandbox get $(1) >/dev/null 2>&1 || exit 0; sleep 1; done; \
	  echo "sandbox $(1) still exists after 90s"; exit 1
	$(OPENSHELL) sandbox create --name $(1) --from $(agent_image) --policy $(POLICY) --detach \
	  $(LLM_ENV) $(RELAY_AUTO_EXPORT_OFF) \
	  --env SANDBOX_NAME=$(1) \
	  --env RELAY_MODE=$(2) \
	  --env RELAY_PLUGINS_FILE=/app/relay/plugins.$(2).toml \
	  --env MLFLOW_PUBLIC_URI=$(MLFLOW_PUBLIC_URI) \
	  --env MLFLOW_WORKSPACE=$(NAMESPACE) \
	  --env MLFLOW_EXPERIMENT_NAME=$(4) \
	  --env MLFLOW_EXPERIMENT_ID=$$($(call experiment_id,$(4))) \
	  --env TOOL_TIMEOUT_SECONDS=$(or $(TOOL_TIMEOUT_SECONDS),2.0) \
	  --env PUBLIC_REDACTED_AGENT_URL=http://localhost:$(REDACTED_AGENT_PORT) \
	  --env PUBLIC_BASELINE_AGENT_URL=http://localhost:$(BASELINE_AGENT_PORT) \
	  -- uvicorn customer_lookup_agent.app:app --host 127.0.0.1 --port $(3)
endef

# $(call relay_check,<sandbox>): fail fast unless the OpenShell agent trace relay serves the sandbox.
define relay_check
	@ep=""; for i in $$(seq 1 60); do \
	  out=$$($(OPENSHELL) sandbox exec -n $(1) -- sh -c 'echo "relay=$$OTEL_EXPORTER_OTLP_ENDPOINT"' 2>/dev/null | grep '^relay=') \
	    && { ep=$${out#relay=}; break; }; sleep 2; done; \
	if [ -z "$$ep" ]; then \
	  echo "$(1): the OpenShell agent trace relay is off (no OTEL_EXPORTER_OTLP_ENDPOINT in the sandbox)."; \
	  echo "Check [openshell.gateway.otlp.agent] in openshell/values-openshift.yaml, then: make openshell-install"; exit 1; fi; \
	echo "$(1): traces leave through the OpenShell agent trace relay at $$ep"
endef

# $(call forward,<sandbox>,<port>)
define forward
	@mkdir -p $(PF_DIR)
	-@$(OPENSHELL) forward stop $(2) $(1) >/dev/null 2>&1
	@# The detached forward inherits stdout/stderr; redirect so it does not hold the caller's pipe open.
	$(OPENSHELL) forward start $(2) $(1) -d </dev/null >$(PF_DIR)/forward-$(1).log 2>&1
endef

# $(call wait_agent,<port>)
define wait_agent
	@printf "waiting for the agent on :$(1) "; for i in $$(seq 1 120); do \
	  if curl -fsS http://localhost:$(1)/healthz 2>/dev/null | grep -q true; then echo " ready"; exit 0; fi; \
	  printf "."; sleep 2; done; echo " timed out (see: make logs)"; exit 1
endef

.PHONY: help check agent-sandbox-install openshell-install openshell-uninstall gateway gateway-stop \
        bootstrap deploy build provider provider-reset sandboxes forward up up-scripted \
        scenarios evidence verify demo probe deny-log policy-show logs collector-logs term status \
        down clean test lint

help: ## Show targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*## "}{printf "  %-22s %s\n", $$1, $$2}'

check: ## Check config.env, cluster login, MLflow, Agent Sandbox, the OpenShell gateway and the LLM Secret
	@test -f $(CONFIG) || { echo "Missing $(CONFIG): cp config.env.example config.env and edit it"; exit 1; }
	@test -n "$(NAMESPACE)" || { echo "NAMESPACE is not set in $(CONFIG)"; exit 1; }
	@echo "cluster:    $$($(OC) whoami --show-server) as $$($(OC) whoami)"
	@$(OC) get namespace $(NAMESPACE) >/dev/null 2>&1 || { echo "namespace $(NAMESPACE) missing: oc new-project $(NAMESPACE)"; exit 1; }
	@test -n "$(MLFLOW_PUBLIC_URI)" || { echo "Cannot find the OpenShift AI gateway; set MLFLOW_PUBLIC_URI in $(CONFIG)"; exit 1; }
	@$(OC) get mlflow mlflow -o jsonpath='{.status.conditions[?(@.type=="Available")].status}' 2>/dev/null | grep -q True \
	  || { echo "MLflow is not Available in OpenShift AI"; exit 1; }
	@echo "MLflow:     $(MLFLOW_PUBLIC_URI) (workspace $(NAMESPACE))"
	@$(OC) get crd sandboxes.agents.x-k8s.io >/dev/null 2>&1 || { echo "Agent Sandbox is not installed: make agent-sandbox-install"; exit 1; }
	@$(OC) get crd opentelemetrycollectors.opentelemetry.io >/dev/null 2>&1 \
	  || { echo "Red Hat build of OpenTelemetry operator is not installed (OperatorHub: opentelemetry-product)"; exit 1; }
	@$(OC) -n $(NAMESPACE) get statefulset openshell >/dev/null 2>&1 || { echo "OpenShell gateway not installed in $(NAMESPACE): make openshell-install"; exit 1; }
	@echo "OpenShell:  gateway $(OPENSHELL_GATEWAY) in $(NAMESPACE) (chart $(OPENSHELL_VERSION))"
	@if [ "$(LLM)" != scripted ]; then \
	  for v in LLM_BASE_URL LLM_MODEL LLM_API_KEY_SECRET; do eval "val=\$$$$v"; test -n "$$val" || { echo "$$v is not set in $(CONFIG)"; exit 1; }; done; \
	  $(OC) get secret $(LLM_API_KEY_SECRET) -n $(LLM_API_KEY_SECRET_NAMESPACE) -o jsonpath='{.data.$(LLM_API_KEY_SECRET_KEY)}' 2>/dev/null | grep -q . \
	    || { echo "Secret $(LLM_API_KEY_SECRET) (key $(LLM_API_KEY_SECRET_KEY)) not found in $(LLM_API_KEY_SECRET_NAMESPACE)"; exit 1; }; \
	  echo "LLM:        $(LLM_MODEL) @ $(LLM_BASE_URL) (key from Secret $(LLM_API_KEY_SECRET_NAMESPACE)/$(LLM_API_KEY_SECRET))"; \
	else echo "LLM:        scripted (no LLM, no egress)"; fi

agent-sandbox-install: ## One-time, cluster-admin: install the Agent Sandbox controller and CRDs (cluster-scoped)
	$(OC) apply -f https://github.com/kubernetes-sigs/agent-sandbox/releases/download/$(AGENT_SANDBOX_VERSION)/sandbox.yaml
	$(OC) -n agent-sandbox-system rollout status deployment/agent-sandbox-controller --timeout=300s

openshell-install: ## Install or upgrade the OpenShell gateway (Helm chart) in NAMESPACE, then connect the CLI
	@$(OC) get namespace $(NAMESPACE) >/dev/null 2>&1 || $(OC) new-project $(NAMESPACE) >/dev/null
	$(HELM) upgrade --install openshell oci://ghcr.io/nvidia/openshell/helm-chart --version $(OPENSHELL_VERSION) \
	  -n $(NAMESPACE) -f openshell/values-openshift.yaml --wait --timeout 10m
	@# A config-only upgrade rolls the gateway (checksum annotation): reconnect the port-forward.
	@$(MAKE) --no-print-directory gateway-stop gateway

openshell-uninstall: gateway-stop ## Remove the OpenShell gateway (deletes all sandboxes and providers in it)
	-$(HELM) uninstall openshell -n $(NAMESPACE) --wait
	-openshell gateway remove $(OPENSHELL_GATEWAY)

gateway: ## Port-forward the in-cluster OpenShell gateway and register it with the CLI as OPENSHELL_GATEWAY
	@mkdir -p $(PF_DIR)
	@if ! nc -z 127.0.0.1 $(OPENSHELL_GATEWAY_PORT) 2>/dev/null; then \
	  nohup $(OC) port-forward -n $(NAMESPACE) svc/openshell $(OPENSHELL_GATEWAY_PORT):8080 \
	    >$(PF_DIR)/gateway.log 2>&1 </dev/null & echo $$! > $(PF_DIR)/gateway.pid; \
	  for i in $$(seq 1 20); do nc -z 127.0.0.1 $(OPENSHELL_GATEWAY_PORT) 2>/dev/null && break; sleep 1; done; fi
	@# `gateway add` writes its own TLS bundle and selects the new gateway; keep the
	@# previously active gateway selected (this demo always passes -g).
	@active=$$(openshell gateway list 2>/dev/null | awk '$$1=="*"{print $$2}'); \
	if ! openshell gateway list 2>/dev/null | grep -qw $(OPENSHELL_GATEWAY); then \
	  openshell gateway add https://127.0.0.1:$(OPENSHELL_GATEWAY_PORT) --local --name $(OPENSHELL_GATEWAY) >/dev/null; \
	  [ -n "$$active" ] && openshell gateway select $$active >/dev/null 2>&1; fi; true
	@# The chart's generated client bundle (mTLS is mandatory at the TLS handshake).
	@d=$$HOME/.config/openshell/gateways/$(OPENSHELL_GATEWAY)/mtls; mkdir -p $$d; umask 077; \
	  for k in ca.crt tls.crt tls.key; do \
	    $(OC) -n $(NAMESPACE) get secret openshell-client-tls -o jsonpath="{.data.$${k//./\\.}}" | base64 -d > $$d/$$k; done
	@$(OPENSHELL) status | grep -E 'Gateway|Status|Version'

gateway-stop: ## Stop the gateway port-forward
	@f=$(PF_DIR)/gateway.pid; [ -f $$f ] && kill $$(cat $$f) 2>/dev/null; rm -f $$f; true

bootstrap: ## Create the demo experiments in the MLflow workspace (as you, the cluster user)
	$(UV_RUN) env $(user_mlflow_env) python -m customer_lookup_agent.bootstrap_rhoai \
	  $(REDACTED_EXPERIMENT) $(BASELINE_EXPERIMENT) $(NOT_GRANTED_EXPERIMENT)

deploy: ## Apply the collector, its MLflow identity and the image build (openshift/template.yaml)
	@# Earlier versions ran the collector as a plain Deployment under the names the operator
	@# now uses; remove those objects (no owner reference) so the operator can create its own.
	@if $(OC) get deployment/uc1-otel-collector -n $(NAMESPACE) >/dev/null 2>&1 \
	  && [ -z "$$($(OC) get deployment/uc1-otel-collector -n $(NAMESPACE) -o jsonpath='{.metadata.ownerReferences[0].kind}')" ]; then \
	  echo "replacing the pre-operator collector (deployment, service, configmap uc1-otel-collector)"; \
	  $(OC) delete deployment/uc1-otel-collector service/uc1-otel-collector configmap/uc1-otel-collector \
	    -n $(NAMESPACE) --ignore-not-found; fi
	$(OC) process -f openshift/template.yaml --param-file=$(CONFIG) --ignore-unknown-parameters \
	  -p MLFLOW_TRACKING_URI=$(MLFLOW_TRACKING_URI) \
	  -p REDACTED_EXPERIMENT=$(REDACTED_EXPERIMENT) -p BASELINE_EXPERIMENT=$(BASELINE_EXPERIMENT) \
	  -p REDACTED_EXPERIMENT_ID=$$($(call experiment_id,$(REDACTED_EXPERIMENT))) \
	  -p BASELINE_EXPERIMENT_ID=$$($(call experiment_id,$(BASELINE_EXPERIMENT))) \
	  | $(OC) apply -n $(NAMESPACE) -f -
	@# The operator creates deployment/uc1-otel-collector from opentelemetrycollector/uc1-otel.
	@for i in $$(seq 1 60); do $(OC) get deployment/uc1-otel-collector -n $(NAMESPACE) >/dev/null 2>&1 && break; sleep 2; done
	$(OC) rollout status deployment/uc1-otel-collector -n $(NAMESPACE) --timeout=300s

build: ## Build the agent sandbox image in-cluster from the local sources
	@rm -rf .build-ctx && mkdir -p .build-ctx/agent .build-ctx/openshell
	@cp -R agent/pyproject.toml agent/src agent/Containerfile .build-ctx/agent/ && cp -R relay .build-ctx/ \
	  && cp openshell/policy.yaml .build-ctx/openshell/
	$(OC) start-build uc1-agent -n $(NAMESPACE) --from-dir=.build-ctx --follow --wait
	@rm -rf .build-ctx

provider: gateway ## Register the LLM provider: endpoint from config.env, key from the Kubernetes Secret
	@mkdir -p $(EVIDENCE_DIR)
	@python3 -c 'import os,sys; from urllib.parse import urlparse; u=urlparse(os.environ["LLM_BASE_URL"]); \
	  t=open("openshell/providers/llm.yaml.tmpl").read(); \
	  t=t.replace("$${LLM_HOST}",u.hostname).replace("$${LLM_PORT}",str(u.port or (443 if u.scheme=="https" else 80))); \
	  sys.stdout.write(t.replace("$${LLM_PATH_PREFIX}",u.path.rstrip("/")))' > $(EVIDENCE_DIR)/provider-llm.yaml
	@# `profile lint` rejects an id that already exists, and `profile update` needs the exported
	@# resource_version, so the profile is imported once. Changed LLM_BASE_URL: make provider-reset.
	@if $(OPENSHELL) provider profile describe uc1-llm >/dev/null 2>&1; then \
	  echo "provider profile uc1-llm already registered (after changing LLM_BASE_URL: make provider-reset)"; \
	else \
	  $(OPENSHELL) provider profile lint -f $(EVIDENCE_DIR)/provider-llm.yaml \
	  && $(OPENSHELL) provider profile import -f $(EVIDENCE_DIR)/provider-llm.yaml; fi
	@# --credential KEY reads the value from this process's environment; it is never echoed or written.
	@LLM_API_KEY=$$($(OC) get secret $(LLM_API_KEY_SECRET) -n $(LLM_API_KEY_SECRET_NAMESPACE) \
	    -o jsonpath='{.data.$(LLM_API_KEY_SECRET_KEY)}' | base64 -d) && export LLM_API_KEY \
	  && { $(OPENSHELL) provider get $(LLM_OS_PROVIDER) >/dev/null 2>&1 \
	       && $(OPENSHELL) provider update $(LLM_OS_PROVIDER) --credential LLM_API_KEY >/dev/null \
	       || $(OPENSHELL) provider create --name $(LLM_OS_PROVIDER) --type uc1-llm --credential LLM_API_KEY >/dev/null; }
	@echo "provider $(LLM_OS_PROVIDER) ready (profile: $(EVIDENCE_DIR)/provider-llm.yaml)"

provider-reset: gateway ## Delete the LLM provider and its profile, then register them again
	-$(OPENSHELL) provider delete $(LLM_OS_PROVIDER)
	-$(OPENSHELL) provider profile delete uc1-llm
	$(MAKE) provider

sandboxes: gateway ## (Re)create both agent sandboxes and forward their ports
	$(call create_sandbox,$(REDACTED_SANDBOX),redacted,$(REDACTED_AGENT_PORT),$(REDACTED_EXPERIMENT))
	$(call create_sandbox,$(BASELINE_SANDBOX),baseline,$(BASELINE_AGENT_PORT),$(BASELINE_EXPERIMENT))
	$(call relay_check,$(REDACTED_SANDBOX))
	$(call relay_check,$(BASELINE_SANDBOX))
	$(MAKE) --no-print-directory forward

forward: gateway ## Forward both agents' chat UIs to localhost (through the OpenShell gateway)
	$(call forward,$(REDACTED_SANDBOX),$(REDACTED_AGENT_PORT))
	$(call forward,$(BASELINE_SANDBOX),$(BASELINE_AGENT_PORT))
	$(call wait_agent,$(REDACTED_AGENT_PORT))
	$(call wait_agent,$(BASELINE_AGENT_PORT))

up: check gateway bootstrap deploy build $(if $(filter scripted,$(LLM)),,provider) sandboxes ## Everything: experiments, collector, image, provider, sandboxes
	@echo; echo "Chat UI:  http://localhost:$(REDACTED_AGENT_PORT)   (agent in sandbox $(REDACTED_SANDBOX))"
	@echo "MLflow:   $(MLFLOW_PUBLIC_URI)/?workspace=$(NAMESPACE)"
	@echo "Denials:  make deny-log    Policy: make policy-show"

up-scripted: ## Same as `up`, with the deterministic scripted model (no LLM, no egress)
	$(MAKE) up LLM=scripted

scenarios: ## Send the success, timeout, and blocked-egress scenarios to both agents
	$(UV_RUN) python -m customer_lookup_agent.scenarios \
	  --agent http://localhost:$(REDACTED_AGENT_PORT) --agent http://localhost:$(BASELINE_AGENT_PORT)

evidence: gateway ## Collect sandbox evidence into ./telemetry (ATOF files, OpenShell logs, egress probe)
	@mkdir -p $(EVIDENCE_DIR)
	$(OPENSHELL) sandbox exec -n $(REDACTED_SANDBOX) -- cat /sandbox/telemetry/atof-redacted.jsonl > $(EVIDENCE_DIR)/atof-redacted.jsonl
	$(OPENSHELL) sandbox exec -n $(BASELINE_SANDBOX) -- cat /sandbox/telemetry/atof-baseline.jsonl > $(EVIDENCE_DIR)/atof-baseline.jsonl
	$(OPENSHELL) logs $(REDACTED_SANDBOX) --since 2h --source sandbox > $(EVIDENCE_DIR)/openshell-$(REDACTED_SANDBOX).log
	-$(OPENSHELL) sandbox exec -n $(REDACTED_SANDBOX) -- python -m customer_lookup_agent.egress_probe \
	  https://pypi.org/simple/ https://partner-crm.example.com/v1/customers/notify \
	  $(MLFLOW_PUBLIC_URI)/v1/traces https://mlflow.redhat-ods-applications.svc:8443/mlflow/v1/traces \
	  http://uc1-otel-collector:4318/v1/traces \
	  > $(EVIDENCE_DIR)/egress-probe-$(REDACTED_SANDBOX).txt
	@echo "evidence in $(EVIDENCE_DIR)"; ls -1 $(EVIDENCE_DIR)

verify: evidence ## Check the success criteria against MLflow in OpenShift AI and the sandbox evidence
	$(UV_RUN) env $(user_mlflow_env) EVIDENCE_DIR=$(EVIDENCE_DIR) REDACTED_SANDBOX=$(REDACTED_SANDBOX) \
	  REDACTED_EXPERIMENT=$(REDACTED_EXPERIMENT) BASELINE_EXPERIMENT=$(BASELINE_EXPERIMENT) \
	  NOT_GRANTED_EXPERIMENT=$(NOT_GRANTED_EXPERIMENT) \
	  AGENT_TOKEN=$$($(OC) create token uc1-trace-collector -n $(NAMESPACE) --duration=10m) \
	  python -m customer_lookup_agent.verify

demo: scenarios verify ## Run the scenarios, then verify

probe: gateway ## Show that a process inside the sandbox cannot reach the internet, MLflow or the collector
	-$(OPENSHELL) sandbox exec -n $(REDACTED_SANDBOX) -- python -m customer_lookup_agent.egress_probe \
	  https://pypi.org/simple/ https://partner-crm.example.com/v1/customers/notify \
	  $(MLFLOW_PUBLIC_URI)/v1/traces https://mlflow.redhat-ods-applications.svc:8443/mlflow/v1/traces \
	  http://uc1-otel-collector:4318/v1/traces

deny-log: gateway ## Show the connections the OpenShell policy denied (last 30 minutes)
	@$(OPENSHELL) logs $(REDACTED_SANDBOX) --since 30m --source sandbox | grep -i -E 'denied|deny' || echo "(no denials yet - run the CRM scenario)"

policy-show: gateway ## Show the effective sandbox policy (base policy + provider rules)
	$(OPENSHELL) policy get $(REDACTED_SANDBOX) --full

logs: gateway ## Show the redacted agent's sandbox logs (gateway + sandbox sources)
	$(OPENSHELL) logs $(REDACTED_SANDBOX) --since 30m --source all

collector-logs: ## Follow the trace collector (between the OpenShell relay and MLflow)
	$(OC) logs -n $(NAMESPACE) deploy/uc1-otel-collector -f

term: gateway ## OpenShell TUI: live sandbox activity, including action=deny events
	$(OPENSHELL) term

status: gateway ## Show sandboxes, forwards and the demo's pods
	$(OPENSHELL) sandbox list
	$(OPENSHELL) forward list
	$(OC) get pods -n $(NAMESPACE) --field-selector=status.phase!=Succeeded
	$(OC) get sandboxes.agents.x-k8s.io -n $(NAMESPACE)

down: ## Delete the sandboxes and the demo objects (keeps the gateway, provider, experiments)
	-$(OPENSHELL) forward stop $(REDACTED_AGENT_PORT) $(REDACTED_SANDBOX)
	-$(OPENSHELL) forward stop $(BASELINE_AGENT_PORT) $(BASELINE_SANDBOX)
	-$(OPENSHELL) sandbox delete $(REDACTED_SANDBOX)
	-$(OPENSHELL) sandbox delete $(BASELINE_SANDBOX)
	$(OC) process -f openshift/template.yaml --param-file=$(CONFIG) --ignore-unknown-parameters \
	  -p MLFLOW_TRACKING_URI=unused -p REDACTED_EXPERIMENT_ID=0 -p BASELINE_EXPERIMENT_ID=0 \
	  | $(OC) delete -n $(NAMESPACE) --ignore-not-found -f -
	@$(MAKE) --no-print-directory gateway-stop

clean: down ## Also delete the collected evidence (the gateway stays: make openshell-uninstall)
	rm -rf $(EVIDENCE_DIR) $(PF_DIR) .build-ctx

test: ## Run the offline test suite (no cluster or sandbox needed; uses uv)
	cd agent && uv run --extra test pytest -q

lint: ## Lint the sandbox policy, and server-side validate the template and the Helm values
	$(OPENSHELL_PROVER) check --boundary $(POLICY) $(POLICY)
	$(OC) process -f openshift/template.yaml --param-file=$(CONFIG) --ignore-unknown-parameters \
	  -p MLFLOW_TRACKING_URI=https://example/mlflow -p REDACTED_EXPERIMENT_ID=1 -p BASELINE_EXPERIMENT_ID=2 \
	  | $(OC) apply --dry-run=server -n $(NAMESPACE) -f -
	$(HELM) template openshell oci://ghcr.io/nvidia/openshell/helm-chart --version $(OPENSHELL_VERSION) \
	  -n $(NAMESPACE) -f openshell/values-openshift.yaml --set agentSandbox.preflight.enabled=false >/dev/null \
	  && echo "helm values render OK"
