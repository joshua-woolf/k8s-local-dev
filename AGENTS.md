# Working on the local Kubernetes stack

- Use the Makefile from the repository root. Check `CLUSTER_NAME`, `KUBE_CONTEXT` and the selected profile before any cluster mutation. Keep the developer's running cluster and data intact.
- Use the repository's mise tools. Change source charts, values, manifests and scripts. Regenerate lockfiles or derived configuration through the project tooling. Keep local credentials, CA material and rendered secrets out of Git and reports.
- For stack upgrades, run `make check-updates`. Check chart and image versions, CRDs, Kubernetes support, operator upgrade paths and dependencies in `src/dashboard`. Keep the Bun lockfile and container builds consistent.
- For the dashboard, preserve API and event stream contracts. Check service-account authentication, CA trust and error handling in the cluster. Keep dashboard code compatible with the selected profile.

## Verification

- Use `make test` for operator and dashboard checks. Run `make validate` for chart and manifest rendering, validation and tests.
- For runtime changes, use a disposable Kind cluster with an explicit name and matching context. Choose `make up-minimal`, `make up-core` or `make up` to exercise affected services. Check `make health` and `make smoke` for that same target.
- For stateful changes, seed fixtures with `make seed` on the previous version, upgrade in place and run `make verify-data`. Keep the same target throughout. A reset destroys the evidence. Report the exact profiles and services tested, including any skipped checks.
