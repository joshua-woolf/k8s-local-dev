#!/usr/bin/env bash
set -euo pipefail

chart="$1"
version="$2"
context="$3"

# Helm installs CRDs from the chart's crds directory but skips updates to them.
helm show crds "${chart}" --version "${version}" |
  kubectl --context "${context}" apply --server-side --force-conflicts --filename=-
