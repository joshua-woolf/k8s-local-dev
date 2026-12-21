SHELL := /bin/bash
.DEFAULT_GOAL := help
.NOTPARALLEL:

CLUSTER_NAME ?= local-dev
KUBE_CONTEXT ?= kind-$(CLUSTER_NAME)
KIND_NODE_IMAGE := $(shell awk '$$1 == "image:" { print $$2 }' kind.yaml)
KUBERNETES_VERSION := $(KIND_NODE_IMAGE:local/kindest-node:v%=%)
KIND_BASE_IMAGE := docker.io/kindest/base:v20260820-69b56db7@sha256:8098fa3cae05bc15d9c4b93a566d19e1f8e65a25e26ebeb993b6cb41142cf791
IMAGE ?=
CONFIRM ?=
DASHBOARD_IMAGE ?= local/dashboard
DASHBOARD_TAG ?= dev
LGTM_IMAGE := local/otel-lgtm:0.43.0-local.1
VALKEY_ADMIN_IMAGE ?= local/valkey-admin
VALKEY_ADMIN_TAG ?= 1.4.0-local.1
PLAYWRIGHT_CHANNEL ?= chrome

PROFILE ?= auto
CA_ROOT ?= $(CURDIR)/.state/mkcert
export AI_BASE_URL AI_MODEL AI_KEY_FILE
export OLLAMA_MODEL OLLAMA_BASE_URL ORDERS_DEMO SNAPSHOT SSO TEST_AI
export CLUSTER_NAME KUBE_CONTEXT CA_ROOT PROFILE SERVICE NAME BACKUP CONFIRM
export KUBECONFIG := $(CURDIR)/.state/$(CLUSTER_NAME).kubeconfig
export UV_CACHE_DIR := $(CURDIR)/.state/uv
export UV_PYTHON_DOWNLOADS := never
# Plain make also works when the calling shell has no mise activation hook.
MISE_PATH := $(shell command -v mise >/dev/null && mise env --paths | paste -sd : -)
ifneq ($(MISE_PATH),)
export PATH := $(MISE_PATH):$(PATH)
endif
PY := .state/venv/bin/python
OPS := $(PY) scripts/ops.py
.PHONY: help doctor cluster helm-core helm-full helm-minimal require-ca tls trust untrust core-resources minimal-resources valkey-admin-image full-resources dashboard-image dashboard up-core up-minimal up status ports credentials load test validate smoke reset enable disable health diagnose resources versions diff check-updates backup restore seed app-create app-deploy app-logs app-remove tools verify-data

.PHONY: setup
setup: ## Install the project CLIs and Python packages
	@command -v mise >/dev/null || { echo "Install mise first (https://mise.jdx.dev)"; exit 1; }
	mise install
	@$(MAKE) --no-print-directory tools

tools: .state/venv/.installed

.state/venv/.installed: scripts/requirements.txt mise.toml
	@command -v mise >/dev/null && command -v uv >/dev/null || { echo 'Run make setup first'; exit 1; }
	@interpreter="$$(mise which python)" && uv venv --clear --python "$$interpreter" .state/venv
	uv pip sync --python "$(PY)" $<
	@touch $@

help: ## Show available commands
	@awk 'BEGIN {FS = ":.*## "; printf "Usage: make <target>\n\n"} /^[a-zA-Z0-9_-]+:.*## / {printf "  %-20s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

doctor: tools ## Check tool versions, Docker capacity and host ports
	@$(OPS) doctor

cluster: tools ## Create the Kind cluster if it does not exist
	@if kind get clusters 2>/dev/null | grep -qx "$(CLUSTER_NAME)"; then \
		echo "Kind cluster $(CLUSTER_NAME) already exists"; \
		stale=0; \
		for mapping in "30080 80" "30443 443" "30543 5432" "30123 8123" "30900 9000" "30094 9094" "30379 6379"; do \
			container_port="$${mapping%% *}"; \
			host_port="$${mapping##* }"; \
			if ! docker port "$(CLUSTER_NAME)-control-plane" "$${container_port}/tcp" 2>/dev/null | grep -Eq "127\\.0\\.0\\.1:$${host_port}$$"; then \
				stale=1; \
			fi; \
		done; \
		if test "$$stale" -ne 0; then \
			echo "Kind host-port mappings are stale. Recreate with: make reset CONFIRM=1 && make up"; \
			exit 1; \
		fi; \
	else \
		if ! docker image inspect "$(KIND_NODE_IMAGE)" >/dev/null 2>&1; then \
			kind build node-image --type release --base-image "$(KIND_BASE_IMAGE)" \
				--image "$(KIND_NODE_IMAGE)" "v$(KUBERNETES_VERSION)" || exit 1; \
		fi; \
		kind create cluster --name "$(CLUSTER_NAME)" --config kind.yaml --kubeconfig "$(KUBECONFIG)" || exit 1; \
	fi
	@umask 077 && kind get kubeconfig --name "$(CLUSTER_NAME)" > "$(KUBECONFIG).new" && mv "$(KUBECONFIG).new" "$(KUBECONFIG)"
	@kubectl --context "$(KUBE_CONTEXT)" get nodes >/dev/null

helm-minimal:
	helmfile --kube-context "$(KUBE_CONTEXT)" --selector minimal=true sync

helm-core: ## Reconcile the lightweight platform controllers
	helmfile --kube-context "$(KUBE_CONTEXT)" --selector profile=core sync

helm-full: ## Reconcile all platform controllers
	helmfile --kube-context "$(KUBE_CONTEXT)" sync

require-ca:
	@test -s "$(CA_ROOT)/rootCA.pem" -a -s "$(CA_ROOT)/rootCA-key.pem" || { echo "Local CA not found. Run 'make trust' first."; exit 1; }
	@./scripts/init-ca.sh "$(CA_ROOT)"

tls: require-ca ## Synchronize the local CA and ClusterIssuer into the cluster
	@CLUSTER_NAME="$(CLUSTER_NAME)" KUBE_CONTEXT="$(KUBE_CONTEXT)" ./scripts/sync-ca.sh

trust: ## Generate and trust the dedicated local development CA
	@./scripts/trust-ca.sh
	@if kind get clusters 2>/dev/null | grep -qx "$(CLUSTER_NAME)" && \
		kubectl --context "$(KUBE_CONTEXT)" -n cert-manager get deployment cert-manager >/dev/null 2>&1; then \
		CLUSTER_NAME="$(CLUSTER_NAME)" KUBE_CONTEXT="$(KUBE_CONTEXT)" ./scripts/sync-ca.sh; \
	else \
		echo "CA is trusted. It will be synchronized on the next 'make up'."; \
	fi

untrust: ## Remove this repository's CA from the host trust stores
	@./scripts/untrust-ca.sh

minimal-resources: cluster
	@kubectl --context "$(KUBE_CONTEXT)" apply -f manifests/namespaces.yaml
	@kubectl --context "$(KUBE_CONTEXT)" apply -f manifests/postgres/postgres.yaml -f manifests/postgres/postgres-route.yaml

core-resources: minimal-resources ## Reconcile observability, Postgres and pgAdmin
	@docker build --provenance=false --tag "$(LGTM_IMAGE)" src/otel-lgtm
	@kind load docker-image "$(LGTM_IMAGE)" --name "$(CLUSTER_NAME)"
	@./scripts/sync-data-secrets.sh
	@./scripts/sync-grafana-dashboards.sh
	@$(OPS) observability
	@$(OPS) mailpit
	@kubectl --context "$(KUBE_CONTEXT)" apply -f manifests/postgres/pgadmin.yaml
	@kubectl --context "$(KUBE_CONTEXT)" -n data rollout status deployment/pgadmin --timeout=300s

valkey-admin-image: cluster ## Build and load Valkey Admin with the local instance preconfigured
	docker build --provenance=false --tag "$(VALKEY_ADMIN_IMAGE):$(VALKEY_ADMIN_TAG)" --file src/valkey-admin/Dockerfile src/valkey-admin
	kind load docker-image "$(VALKEY_ADMIN_IMAGE):$(VALKEY_ADMIN_TAG)" --name "$(CLUSTER_NAME)"

full-resources: core-resources valkey-admin-image ## Reconcile all data services, apps and policy
	@$(OPS) full
	@./scripts/sync-policies.sh

dashboard-image: cluster ## Build and load the dashboard image into Kind
	docker build --provenance=false --tag "$(DASHBOARD_IMAGE):$(DASHBOARD_TAG)" --file src/dashboard/server.Dockerfile src/dashboard
	kind load docker-image "$(DASHBOARD_IMAGE):$(DASHBOARD_TAG)" --name "$(CLUSTER_NAME)"

dashboard: dashboard-image ## Install or refresh the dashboard
	helm --kube-context "$(KUBE_CONTEXT)" upgrade dashboard charts/dashboard --install --rollback-on-failure --create-namespace --namespace dashboard --timeout 5m --wait \
		--set-string image.repository="$(DASHBOARD_IMAGE)" \
		--set-string image.tag="$(DASHBOARD_TAG)" \
		--set-string image.id="$$(docker image inspect -f '{{.Id}}' "$(DASHBOARD_IMAGE):$(DASHBOARD_TAG)")" \
		--set-string kubeContext="$(KUBE_CONTEXT)" --set-string profile="$(PROFILE)"
	@kubectl --context "$(KUBE_CONTEXT)" --namespace dashboard rollout status deployment/dashboard --timeout=180s

up-minimal: override PROFILE = minimal
up-minimal: doctor require-ca cluster helm-minimal tls minimal-resources dashboard ## Create a minimal cluster with PostgreSQL
	@$(OPS) record
	@kubectl --context "$(KUBE_CONTEXT)" -n data wait --for=condition=Ready cluster/postgres --timeout=420s
	@$(MAKE) --no-print-directory status

up-core: override PROFILE = core
up-core: doctor require-ca cluster helm-core tls core-resources dashboard ## Create the lightweight local cluster
	@$(OPS) record
	@kubectl --context "$(KUBE_CONTEXT)" -n data wait --for=condition=Ready cluster/postgres --timeout=420s
	@$(MAKE) --no-print-directory status

up: override PROFILE = full
up: doctor require-ca cluster helm-full tls full-resources dashboard ## Create the complete local cluster
	@$(OPS) record
	@kubectl --context "$(KUBE_CONTEXT)" -n data wait --for=condition=Ready cluster/postgres --timeout=420s
	@$(MAKE) --no-print-directory status

status: ## Show cluster nodes, releases, pods, and ingresses
	@kubectl --context "$(KUBE_CONTEXT)" get nodes
	@helm --kube-context "$(KUBE_CONTEXT)" list --all-namespaces
	@kubectl --context "$(KUBE_CONTEXT)" get pods --all-namespaces
	@kubectl --context "$(KUBE_CONTEXT)" get ingress --all-namespaces 2>/dev/null || true
	@kubectl --context "$(KUBE_CONTEXT)" get ingressroutetcp --all-namespaces 2>/dev/null || true

ports: tools ## Show enabled endpoints
	@$(OPS) ports

credentials: tools ## Print credentials for installed services
	@$(OPS) credentials

.PHONY: garage-token
garage-token: tools ## Issue a one-hour operator token for Garage Web Admin
	@kubectl --context "$(KUBE_CONTEXT)" -n data exec deploy/garage -- /garage admin-token create --quiet --expires-in 1h

.PHONY: forward
forward: tools ## Forward SMTP, NATS, nats-monitor or Temporal to loopback
	@$(OPS) forward

enable: tools ## Enable a data service or optional development tool
	@$(OPS) enable

disable: tools ## Suspend SERVICE without removing its data
	@$(OPS) disable

health: tools ## Explain cluster readiness
	@$(OPS) health

diagnose: tools ## Show events, unhealthy pods and recent logs
	@$(OPS) diagnose

resources: tools ## Compare workload usage with requests and limits
	@$(OPS) resources

versions: tools ## Show installed and pinned versions
	@$(OPS) versions

check-updates: tools ## Check chart, image and application dependencies
	@$(PY) scripts/updates.py

diff: tools ## Preview changes to deployed configuration
	@$(OPS) diff

backup: tools ## Export local application data
	@$(PY) scripts/data.py backup

restore: tools ## Restore BACKUP into empty destinations with CONFIRM=1
	@$(PY) scripts/data.py restore

seed: tools ## Insert repeatable development fixtures
	@$(PY) scripts/data.py seed

verify-data: tools ## Check previously seeded fixtures
	@$(PY) scripts/data.py verify

app-create: tools ## Scaffold an application using NAME
	@$(PY) scripts/apps.py create

app-deploy: tools ## Build, provision and deploy NAME
	@$(PY) scripts/apps.py deploy

app-logs: tools ## Follow logs for NAME
	@$(PY) scripts/apps.py logs

app-remove: tools ## Uninstall NAME, retaining data and credentials
	@$(PY) scripts/apps.py remove

load: ## Load IMAGE into the Kind cluster
	@test -n "$(IMAGE)" || { echo "Usage: make load IMAGE=example/app:dev"; exit 1; }
	kind load docker-image "$(IMAGE)" --name "$(CLUSTER_NAME)"

test: tools ## Run operator and dashboard tests
	@$(PY) -m unittest discover -s scripts -p 'test_*.py'
	cd src/dashboard && bun install --frozen-lockfile && bun run lint && bun run typecheck && bun test && bun run build

validate: tools ## Render and validate charts, manifests, scripts, and dashboard code
	@mkdir -p .rendered
	helm lint charts/dashboard
	helmfile template --kube-version "$(KUBERNETES_VERSION)" --include-crds > .rendered/platform.yaml
	helm template dashboard charts/dashboard --namespace dashboard --kube-version "$(KUBERNETES_VERSION)" > .rendered/dashboard.yaml
	helm lint charts/application -f examples/orders-api/app.yaml
	helm template orders-api charts/application -f examples/orders-api/app.yaml --set-string connectionVersion=lint --set dependencies.temporal=true,dependencies.oidc=true,dependencies.ai=true,dependencies.openbao=true > .rendered/application.yaml
	@$(PY) scripts/validate.py "$(KUBERNETES_VERSION)"
	@shellcheck scripts/*.sh
	@./scripts/verify-grafana-dashboards.sh
	@$(MAKE) --no-print-directory test

smoke: tools require-ca ## Test the selected profile with real clients and Chrome
	@./scripts/smoke-test.sh
	@$(PY) scripts/data.py smoke
	@cd src/dashboard && bun install --frozen-lockfile
	@features="$$($(OPS) features)" && cd src/dashboard && FEATURES="$$features" NODE_EXTRA_CA_CERTS="$(CA_ROOT)/rootCA.pem" \
		PLAYWRIGHT_CHANNEL="$(PLAYWRIGHT_CHANNEL)" bun run test:smoke
	@if test "$(TEST_ORDERS)" = 1 || test "$(ORDERS_DEMO)" = 1; then $(PY) scripts/addon_data.py; fi

reset: ## Delete the cluster and all local cluster data (requires CONFIRM=1)
	@test "$(CONFIRM)" = "1" || { echo "This deletes the cluster and every PVC. Re-run as: make reset CONFIRM=1"; exit 1; }
	kind delete cluster --name "$(CLUSTER_NAME)"

.PHONY: sso collection archive recover scan renovate-check orders-demo
sso: tools ## Toggle optional Grafana sign-in with authentik using SSO=on or off
	@$(PY) scripts/engineering.py sso

collection: tools ## Generate an importable Hoppscotch collection for installed apps
	@$(PY) scripts/engineering.py collection

archive: tools ## Encrypt a completed BACKUP=<id> in an initialized Restic repository
	@$(PY) scripts/engineering.py archive

recover: tools ## Recover a verified BACKUP=<id> from a Restic SNAPSHOT=<id>
	@$(PY) scripts/engineering.py recover

scan: validate ## Scan the working tree, rendered resources and application images
	docker build --provenance=false -t local/dashboard:ci -f src/dashboard/server.Dockerfile src/dashboard
	docker build --provenance=false -t local/orders-api:ci examples/orders-api
	bash scripts/scan.sh

renovate-check: ## Validate dependency automation locally without creating pull requests
	docker run --rm -v "$(CURDIR)/renovate.json:/tmp/renovate.json:ro" --entrypoint renovate-config-validator ghcr.io/renovatebot/renovate:45.30.3 --strict /tmp/renovate.json

orders-demo: tools ## Deploy the authenticated orders worker with every integration
	@$(MAKE) app-deploy NAME=orders-api ORDERS_DEMO=1

.PHONY: gitops-demo
gitops-demo: tools ## Sync a pinned public example into the isolated gitops-demo namespace
	@$(OPS) features | grep -qw argocd || { echo "First run make enable SERVICE=argocd"; exit 1; }
	kubectl --context "$(KUBE_CONTEXT)" apply -f examples/gitops/application.yaml
	kubectl --context "$(KUBE_CONTEXT)" -n argocd patch application local-demo --type merge -p '{"operation":{"sync":{"prune":false}}}'
	kubectl --context "$(KUBE_CONTEXT)" -n argocd wait --for=jsonpath='{.status.sync.status}'=Synced application/local-demo --timeout=180s
	kubectl --context "$(KUBE_CONTEXT)" -n argocd wait --for=jsonpath='{.status.health.status}'=Healthy application/local-demo --timeout=180s
