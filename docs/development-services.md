# Development services

Run `make up` to install all services in this table. Use `make up-minimal`
for PostgreSQL alone with the dashboard and HTTPS infrastructure. Core adds
monitoring, pgAdmin and Mailpit. A service can be added to an existing cluster
without changing Kind port mappings.

| Service name | Installed by | Workstation | Inside Kubernetes |
| --- | --- | --- | --- |
| mailpit | core | [Inbox](https://mail.k8s.localhost) | `mailpit.data:1025` |
| garage | full | [Web Admin](https://garage-admin.k8s.localhost/ui/), [Object browser](https://objects.k8s.localhost), [S3](https://s3.k8s.localhost) | `http://garage.data:3900` |
| nats | full | Forward port 4222 or [monitor](http://127.0.0.1:8222/) | `nats.data:4222` |
| temporal | full | [Workflows](https://temporal.k8s.localhost) | `temporal.data:7233` |
| authentik | full | [Admin](https://auth.k8s.localhost/if/admin/), [User portal](https://auth.k8s.localhost) | `http://authentik.data:9000` |
| openbao | full | [Secrets](https://secrets.k8s.localhost/ui/) | `http://openbao.data:8200` |
| litellm | full | [Admin](https://ai.k8s.localhost/ui), [Model API](https://ai.k8s.localhost/v1/models) | `http://litellm.data:4000/v1` |
| argocd | full | [GitOps](https://argocd.k8s.localhost) | `argocd-server.argocd` |
| hoppscotch | full | [API client](https://api-tools.k8s.localhost), [Admin](https://api-tools.k8s.localhost/admin/) | `hoppscotch.data` |

Use `make enable SERVICE=temporal` and `make disable SERVICE=temporal` with
any service name in the table. Stop application writers first. Disabling
scales workloads down and keeps volumes, routes, certificates, secrets and
databases. Argo CD leaves already deployed workloads running. Re-enable to
apply configuration changes. Use `PROFILE=auto` (the default) when toggling.
`make ports` prints links and loopback forwarding commands. Use
`make forward SERVICE=mailpit`, `nats` or `temporal` for host TCP clients on
1025, 4222 or 7233. Stop the forward with Ctrl-C.

Use `make forward SERVICE=nats-monitor` for the NATS server monitoring page.
It has no authentication and stays on loopback. For Garage Web Admin, run
`make garage-token` and paste the one-hour operator token into the sign-in form.
Use the object browser for file operations. The LiteLLM UI has a separate
admin password in `make credentials`. Applications use virtual keys.

Use this stack only with trusted workloads. The browser, workflow UI and
dashboard are accessible to local users. The object browser can read app
buckets. NATS uses a shared development account. `make credentials` prints
sensitive local credentials including operator accounts. Only the development
S3 key, SMTP inbox login and NATS login are added to dashboard credential access.
The development S3 key has read access to provisioned application buckets.
Keep the generated files in `.state` private.

## Authenticated orders demo

Run native Ollama on the Mac, then pull a small test model with
`ollama pull smollm2:135m`. The model is for testing connectivity.
Choose a larger model if you need useful output. Check that Rancher Desktop
can reach the host. Use `OLLAMA_BASE_URL` for a different trusted server.

```sh
make up OLLAMA_MODEL=smollm2:135m
make orders-demo
make credentials
ORDERS_DEMO=1 TEST_ORDERS=1 TEST_AI=1 make smoke
```

Use the bundled example without an `apps/orders-api` override. Sign in at
[orders login](https://orders-api.k8s.localhost/login) as `developer` or
`operator`. Check the groups at `/me`. POST `/orders` from that origin
with the session cookie. GET `/logout` removes the session. The Chrome test
performs this sequence, including unauthorized access and a bad callback.
The session lives in memory for at most 15 minutes. Counts and readiness
are public.

1. PostgreSQL records the order. Kafka receives its ID and Valkey caches it.
2. The API starts a Temporal workflow in `local-orders-api`. Its worker runs
   in the same example pod. The activity retries up to three times.
3. A NATS request goes to the invoice worker. LiteLLM calls Ollama to
   generate a short confirmation. The worker uploads the invoice to Garage,
   sends a 15-minute signed link to Mailpit and publishes a JetStream event.
4. Check the workflow history, inbox, object and Grafana's **Development
   services** dashboard. The smoke command waits for the workflow and verifies
   the resulting event, object and email.

The writes are separate. Retries can repeat an email after partial failure.
Use `make app-deploy NAME=orders-api` to return to the standard example.
It works without identity, workflow and AI services. `make app-create`
continues to scaffold a PostgreSQL-only app.

## App settings

Set boolean switches under `dependencies` in `app.yaml`. The provisioner
checks enabled services before building and writes connection settings to
the application's Kubernetes Secret outside Helm. It reserves service
hostnames and keeps resources when you remove the application.

| Switch | Runtime settings and ownership |
| --- | --- |
| `smtp` | `SMTP_HOST`, `SMTP_PORT`. Only the inbox and REST API use authentication. No outbound relay is configured. |
| `s3` | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION`, `AWS_ENDPOINT_URL_S3`, `S3_BUCKET`, `S3_PUBLIC_ENDPOINT`. Use path-style addressing, region `garage` and bucket `local-<app>`. Use the public endpoint when signing browser URLs. |
| `nats` | `NATS_URL`, `NATS_USER`, `NATS_PASSWORD`, `NATS_SUBJECT`. Each app gets a 64 MiB stream for `local.<app>.>`. The server limits file storage to 2 GiB. |
| `temporal` | `TEMPORAL_ADDRESS`, `TEMPORAL_NAMESPACE`, `TEMPORAL_TASK_QUEUE`. The default and per-app namespaces retain closed workflows for seven days. Startup migrates the dedicated PostgreSQL schemas. |
| `oidc` | `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_REDIRECT_URI`, `OIDC_INTERNAL_URL`. Enable ingress. Register the callback at `/callback`. Use the public issuer when validating tokens. |
| `openbao` | `BAO_ADDR`, `BAO_TOKEN`, `BAO_SECRET_PATH`. Write secrets through the operator UI in the `local` KV v2 mount at `<app>/<key>`. Redeploy to issue a fresh 24-hour read token. |
| `ai` | `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL`. Each application gets a virtual key for model alias `local`. The gateway keeps the master key. |

authentik creates the developers and operators groups and a local administrator.
`make sso SSO=on` adds optional Grafana sign-in while keeping local anonymous
access. `make sso SSO=off` removes it. Both restart LGTM.
OpenBao uses single-node Raft with a single unseal share and root token in
the same cluster for disposable testing. Run `make enable SERVICE=openbao`
after a restart to unseal it. Never store production secrets here.

LiteLLM remembers the last configured model and URL. Its default endpoint is
`http://host.rancher-desktop.internal:11434`. Use `make enable SERVICE=litellm`
with new overrides to change them. The gateway exports OTLP traces to Alloy
with message logging disabled. `TEST_AI=1 make smoke` runs a live completion.
Without the flag the gateway check only verifies model access.
For a trusted OpenAI-compatible service, pass `AI_BASE_URL=https://…/v1`,
`AI_MODEL` and `AI_KEY_FILE` together to `make enable SERVICE=litellm`.
The file should contain only the provider key. This switches the same model
alias to the remote provider. Subsequent prompts, including test prompts,
go to that provider and may incur charges. Set `OLLAMA_MODEL` explicitly to
switch back to native inference.

## Engineering tools

- Run `make gitops-demo` after `make up`. This syncs a
  pinned upstream example Helm chart with an Nginx image into `gitops-demo`.
  The project permits only Services and Deployments there. Inspect the app
  in Argo CD with the initial admin login from `make credentials`. Further sync
  is manual. Argo CD is separate from the Make-managed platform releases.
- Hoppscotch requires Mailpit. Open
  [initial setup](https://api-tools.k8s.localhost/admin/), configure email
  login with `mailpit.data:1025` and read the sign-in email locally.
  `make collection` writes `.state/hoppscotch.json` for import under Collections.
  The operator refreshes it on deployment. Use the browser extension or
  agent if an API restricts cross-origin requests.
- `make renovate-check` validates the repository configuration locally.
  The Renovate app or a separately authorized runner must be enabled on
  GitHub to create proposals. The configuration groups Temporal schema
  and server updates and disables automatic merging.
- `make scan` validates the repository and runs Trivy against the working
  tree, dashboard and orders images and configuration. Fixed high and
  critical vulnerabilities and critical configuration findings fail CI.
  High configuration findings are reported for review.

## Encrypted exports

Keep the Restic password file and repository outside the checkout, with a
separate copy of the password. Set `RESTIC_REPOSITORY` and
`RESTIC_PASSWORD_FILE` in your shell. Initialize a new repository once
with `restic init`. Stop writers before making the logical backup.

```sh
make backup
make archive BACKUP=20261221-120000
restic snapshots
restic check
make recover SNAPSHOT=01234567 BACKUP=20261221-120000
make restore BACKUP=20261221-120000 CONFIRM=1
make verify-data
```

Substitute the export and snapshot IDs. Recovery verifies the export in a
private staging folder and refuses to replace an existing local export.
Use a fresh checkout for that step. Restore to an empty cluster with the
same data services enabled before running smoke tests, seeding or deploying
applications. Verification expects fixtures seeded before backup.
Mailpit starts empty after recovery. Submit a new order before running
`TEST_ORDERS=1 make smoke`. The Temporal smoke check queues work before a
worker starts and deliberately fails one activity to verify retry behavior. The
[backup scope](../README.md#backup-and-restore) also applies to Restic.
The original local export remains unencrypted.
