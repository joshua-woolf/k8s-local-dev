#!/usr/bin/env bash
set -euo pipefail
features="$(.state/venv/bin/python scripts/ops.py features)"
features=" $features "
ca_file="${CA_ROOT:-.state/mkcert}/rootCA.pem"
enabled() { [[ "$features" == *" $1 "* ]]; }
k() { kubectl --context "${KUBE_CONTEXT:-kind-${CLUSTER_NAME:-local-dev}}" "$@"; }
ready() { k -n "$1" wait --for=condition=Ready "$2" --timeout=420s; }
rollout() { k -n "$1" rollout status "$2" --timeout=300s; }
https() {
  curl -fsS --retry 12 --retry-all-errors --retry-delay 2 --max-time 6 --cacert "$ca_file" "https://$1"
}
k wait --for=condition=Ready nodes --all --timeout=180s
rollout dashboard deployment/dashboard
ready dashboard certificate/dashboard-tls
ready data cluster/postgres
https dashboard.k8s.localhost/api/services | jq -e 'any(.[]; .name == "Dashboard" and .status == "ready")' >/dev/null
as=system:serviceaccount:dashboard:dashboard
test "$(k -n data auth can-i get secret/postgres-app --as="$as")" = yes
test "$(k -n data auth can-i list secrets --as="$as")" = no
test "$(k -n cert-manager auth can-i get secret/local-dev-ca --as="$as")" = no
test "$(k -n data auth can-i get pods --subresource=log --as="$as")" = no
test "$(k -n applications auth can-i get pods --subresource=log --as="$as")" = yes

jobs=(alloy cadvisor cert-manager cloudnative-pg grafana kube-state-metrics kubelet loki postgresql prometheus prometheus-node-exporter pyroscope tempo traefik)
for service in garage nats authentik temporal; do
  if enabled "$service"; then jobs+=("$service"); fi
done
for secret in authentik-private litellm-private openbao-credentials garage-private; do
  test "$(k -n data auth can-i get "secret/$secret" --as="$as")" = no
done
if enabled kafka; then
  ready data kafka/kafka
  rollout data deployment/kafbat
  ready data certificate/kafbat-tls
  https kafbat.k8s.localhost/actuator/health >/dev/null
  deadline=$((SECONDS + 90))
  until https kafbat.k8s.localhost/api/clusters | jq -e '.[0].status == "ONLINE"' >/dev/null; do
    if (( SECONDS >= deadline )); then echo "Kafka is offline in Kafbat" >&2; exit 1; fi
    sleep 3
  done
  jobs+=(kafka kafbat)
fi
if enabled valkey; then
  rollout data statefulset/valkey
  rollout data deployment/valkey-admin
  ready data certificate/valkey-admin-tls
  https valkey-ui.k8s.localhost/ >/dev/null
  test "$(k -n data auth can-i get secret/valkey-credentials --as="$as")" = yes
  jobs+=(valkey)
fi
if enabled clickhouse; then
  rollout data statefulset/clickhouse
  ready data certificate/clickhouse-http-tls
  jobs+=(clickhouse)
fi
if enabled policy; then
  jobs+=(gatekeeper)
  k apply --dry-run=server -f manifests/policies/constraints.yaml
fi
if enabled core; then
  rollout observability deployment/otel-lgtm
  rollout observability daemonset/alloy
  rollout data deployment/pgadmin
  ready observability certificate/grafana-tls
  ready data certificate/pgadmin-tls
  https pgadmin.k8s.localhost/misc/ping >/dev/null
  k -n data exec deployment/pgadmin -- test -r /run/secrets/postgres/password
  pg_host="$(k -n data exec deployment/pgadmin -- python3 -c "import sqlite3; db=sqlite3.connect('/var/lib/pgadmin/pgadmin4.db'); print(db.execute('select host from server where name = ?', ('Local PostgreSQL',)).fetchone()[0])")"
  test "$pg_host" = postgres-rw.data.svc.cluster.local
  https grafana.k8s.localhost/api/health >/dev/null
  dashboards="$(https 'grafana.k8s.localhost/api/search?tag=local-dev')"
  for uid in $(jq -r .uid manifests/observability/dashboards/*/*.json); do
    jq -e --arg uid "$uid" '[.[] | select(.uid == $uid)] | length == 1' <<<"$dashboards" >/dev/null
  done
  deadline=$((SECONDS + 120))
  until results="$(k -n observability exec deployment/otel-lgtm -- curl -fsSG http://127.0.0.1:9090/api/v1/query --data-urlencode 'query=up == 1')" &&
    missing="$(jq -r --args '($ARGS.positional - [.data.result[].metric.job]) | join(" ")' "${jobs[@]}" <<<"$results")" &&
    [[ -z "$missing" ]]; do
    if (( SECONDS >= deadline )); then
      echo "Missing Prometheus jobs ${missing:-all}" >&2
      exit 1
    fi
    sleep 3
  done
fi
echo "Cluster smoke tests passed ($features)"
