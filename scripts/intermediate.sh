#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "${1:?CA directory required}"
if [[ -s issuer.key && -s issuer.pem ]] &&
   openssl verify -CAfile rootCA.pem issuer.pem >/dev/null 2>&1 &&
   openssl x509 -in issuer.pem -checkend 8640000 -noout >/dev/null &&
   [[ "$(openssl x509 -in issuer.pem -pubkey -noout)" == "$(openssl pkey -in issuer.key -pubout)" ]]; then
  exit 0
fi
# Keep the trust anchor on the host. Restrict the delegated signer to local DNS names.
openssl req -new -newkey rsa:3072 -nodes -subj '/CN=Local development intermediate' \
  -keyout issuer.key.new -out issuer.csr
openssl x509 -req -in issuer.csr -CA rootCA.pem -CAkey rootCA-key.pem \
  -set_serial "0x$(openssl rand -hex 16)" -days 365 -sha256 -out issuer.pem.new \
  -extfile <(cat <<'EXT'
basicConstraints=critical,CA:TRUE,pathlen:0
keyUsage=critical,keyCertSign,cRLSign
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid,issuer
nameConstraints=critical,permitted;DNS:.k8s.localhost,excluded;IP:0.0.0.0/0.0.0.0,excluded;IP:0:0:0:0:0:0:0:0/0:0:0:0:0:0:0:0
EXT
)
openssl verify -CAfile rootCA.pem issuer.pem.new
mv issuer.key.new issuer.key
mv issuer.pem.new issuer.pem
