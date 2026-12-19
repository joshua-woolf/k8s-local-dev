#!/usr/bin/env bash

set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ca_root="${repo_root}/.state/mkcert"

mkdir -p "${ca_root}"
chmod 700 "${repo_root}/.state" "${ca_root}"

if [[ -s "$ca_root/rootCA.pem" ]] && openssl x509 -in "$ca_root/rootCA.pem" -noout -text | grep 'pathlen:0' >/dev/null; then
  echo "Retiring this project's original root. Its path length forbids an intermediate."
  CAROOT="$ca_root" mkcert -uninstall
  mv "$ca_root" "$ca_root.retired-$(date +%Y%m%d-%H%M%S)"
fi
"$repo_root/scripts/init-ca.sh" "$ca_root"
"$repo_root/scripts/intermediate.sh" "$ca_root"
CAROOT="${ca_root}" mkcert -install
chmod 600 "${ca_root}/rootCA-key.pem"

echo "Trusted local CA: ${ca_root}/rootCA.pem"
