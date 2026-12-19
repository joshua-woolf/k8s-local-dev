#!/usr/bin/env bash

set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ca_root="${CA_ROOT:-${repo_root}/.state/mkcert}"
kube_context="${KUBE_CONTEXT:-kind-${CLUSTER_NAME:-local-dev}}"

if [[ ! -s "${ca_root}/rootCA.pem" || ! -s "${ca_root}/rootCA-key.pem" ]]; then
  echo "Local CA not found. Run 'make trust' first." >&2
  exit 1
fi

kubectl --context "${kube_context}" wait \
  --namespace cert-manager \
  --for=condition=Available deployment/cert-manager \
  --timeout=180s

"${repo_root}/scripts/intermediate.sh" "${ca_root}"
cat "${ca_root}/issuer.pem" "${ca_root}/rootCA.pem" > "${ca_root}/chain.pem"
kubectl --context "${kube_context}" create secret tls local-dev-ca \
  --namespace cert-manager \
  --cert="${ca_root}/chain.pem" \
  --key="${ca_root}/issuer.key" \
  --dry-run=client \
  --output=yaml | kubectl --context "${kube_context}" apply --server-side --force-conflicts -f -
# Remove the old client-side annotation, which could contain the former key.
kubectl --context "${kube_context}" -n cert-manager annotate secret local-dev-ca \
  kubectl.kubernetes.io/last-applied-configuration-

kubectl --context "${kube_context}" apply \
  --filename "${repo_root}/manifests/cert-manager/cluster-issuer.yaml"
kubectl --context "${kube_context}" wait \
  --for=condition=Ready clusterissuer/local-dev-ca clusterissuer/local-dev-intermediate \
  --timeout=120s
