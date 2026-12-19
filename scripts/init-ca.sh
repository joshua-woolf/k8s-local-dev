#!/usr/bin/env bash
# Prepare a root that permits exactly one intermediate. Never install it here.
set -euo pipefail
umask 077
dir="${1:?CA directory required}"
mkdir -p "$dir"
cd "$dir"
if [[ -e rootCA.pem || -e rootCA-key.pem ]]; then
  test -s rootCA.pem && test -s rootCA-key.pem || { echo "Incomplete root CA in $dir" >&2; exit 1; }
  if openssl x509 -in rootCA.pem -noout -text | grep 'pathlen:0' >/dev/null; then
    echo 'The old root cannot sign intermediates. Run make trust to migrate.' >&2
    exit 1
  fi
  openssl verify -CAfile rootCA.pem rootCA.pem
  exit 0
fi
openssl req -new -x509 -nodes -newkey rsa:3072 -days 3650 -sha256 \
  -subj "/CN=Local development root $(openssl rand -hex 6)" \
  -addext basicConstraints=critical,CA:TRUE,pathlen:1 \
  -addext keyUsage=critical,keyCertSign,cRLSign \
  -keyout rootCA-key.pem -out rootCA.pem
