#!/usr/bin/env bash
set -euo pipefail
# Keep the existing image gate. Surface all configuration findings, including
# upstream images which need a writable root. Block critical misconfigurations.
flags=(--severity "HIGH,CRITICAL" --ignore-unfixed --exit-code 1)
trivy fs --scanners vuln "${flags[@]}" --skip-dirs .state --skip-dirs .rendered --skip-dirs node_modules .
trivy image --scanners vuln "${flags[@]}" local/dashboard:ci
trivy image --scanners vuln "${flags[@]}" local/orders-api:ci
for target in manifests src examples/orders-api .rendered/application.yaml .rendered/dashboard.yaml .rendered/addon-*.yaml; do
  trivy config --skip-dirs node_modules --severity HIGH "$target"
  trivy config --skip-dirs node_modules --severity CRITICAL --exit-code 1 "$target"
done
