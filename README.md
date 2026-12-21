# Kubernetes Local Dev

A deliberately small, single-node Kubernetes development environment built on
[Kind](https://kind.sigs.k8s.io/). It provides local HTTPS ingress, an
observability backend, common data services, optional policy checks, and a small
dashboard without modifying host DNS settings.

## What runs

| Start command | Installed on a fresh node | Suggested Docker memory |
| --- | --- | --- |
| `make up-minimal` | Traefik, cert-manager, CloudNativePG, PostgreSQL and the dashboard | 4 GiB |
| `make up-core` | Minimal plus observability, pgAdmin and Mailpit | 8 GiB |
| `make up` | Core plus all data services, development apps and policy checks | 16 GiB |

The core profile contains:

- Traefik for standard Kubernetes `Ingress` resources
- cert-manager with a repository-local development CA
- Grafana Alloy for pod logs, annotated Prometheus metrics, and OTLP
- kube-state-metrics, node-exporter, and kubelet/cAdvisor metrics for Kubernetes workload state and resources
- `grafana/otel-lgtm` with Grafana, Loki, Tempo, Prometheus, and Pyroscope
- CloudNativePG with one PostgreSQL instance
- pgAdmin with the local PostgreSQL connection preconfigured
- Mailpit for test email
- The local service dashboard

The full profile additionally contains:

- A single-node ClickHouse StatefulSet
- A single combined Strimzi KRaft controller/broker
- Kafbat UI connected to the local Kafka broker
- A persistent single-node Valkey instance
- Valkey Admin connected to the local Valkey instance
- Garage for S3 storage, Web Admin and an object browser
- NATS with persistent JetStream and a Prometheus exporter
- Temporal and its workflow UI
- authentik for identity and OpenBao for secrets
- LiteLLM and its admin UI for model access
- Argo CD for GitOps and Hoppscotch for API testing
- Gatekeeper with warning-only policies for application namespaces

[Development services](docs/development-services.md) covers the authenticated
orders demo, application setup and encrypted Restic exports. The memory estimates above are
starting points. Measure your mix with `make resources`.

This is a disposable development environment. It is not a production topology:
databases have one replica, Gatekeeper does not enforce, and the LGTM container
is intended for development and testing.

## Host access

Names beneath `.localhost` resolve to loopback without Bind9, ExternalDNS, or
changes to macOS network configuration:

| Service | Address |
| --- | --- |
| Dashboard | `https://dashboard.k8s.localhost` |
| Grafana | `https://grafana.k8s.localhost` |
| pgAdmin | `https://pgadmin.k8s.localhost` |
| Mailpit | `https://mail.k8s.localhost` |
| Garage Web Admin | [Admin console](https://garage-admin.k8s.localhost/ui/) · run `make garage-token` to sign in |
| Garage objects | `https://objects.k8s.localhost` |
| S3 API | `https://s3.k8s.localhost` |
| Kafbat UI | `https://kafbat.k8s.localhost` |
| Valkey Admin | `https://valkey-ui.k8s.localhost` |
| PostgreSQL | `postgres.k8s.localhost:5432` |
| ClickHouse tools | [SQL console](https://clickhouse.k8s.localhost/play) · [Dashboard](https://clickhouse.k8s.localhost/dashboard) |
| Temporal | [Workflows](https://temporal.k8s.localhost) |
| authentik | [Admin](https://auth.k8s.localhost/if/admin/) · [User portal](https://auth.k8s.localhost/) |
| OpenBao | [Secrets](https://secrets.k8s.localhost/ui/) |
| LiteLLM | [Admin](https://ai.k8s.localhost/ui) |
| Argo CD | [Applications](https://argocd.k8s.localhost) |
| Hoppscotch | [API client](https://api-tools.k8s.localhost) · [Admin](https://api-tools.k8s.localhost/admin/) |
| ClickHouse HTTP | `https://clickhouse.k8s.localhost` or `clickhouse.k8s.localhost:8123` |
| ClickHouse native | `clickhouse.k8s.localhost:9000` |
| Kafka | `kafka.k8s.localhost:9094` |
| Valkey | `valkey.k8s.localhost:6379` |

For NATS monitoring run `make forward SERVICE=nats-monitor` and open
[the loopback monitor](http://127.0.0.1:8222/). Stop the forward with Ctrl-C.
For SMTP, NATS or Temporal gRPC, use `make forward SERVICE=mailpit`,
`make forward SERVICE=nats` or `make forward SERVICE=temporal` in a separate terminal.

Kind maps every listed permanent port to a fixed Traefik NodePort. Traefik uses normal
HTTP routing for the web applications and dedicated TCP entrypoints for each
data protocol. Every mapped port listens only on `127.0.0.1`.

## Prerequisites

Use [mise](https://mise.jdx.dev/) for the developer tools and Rancher Desktop
in Moby mode for Docker on macOS. Start Rancher Desktop before running
`make doctor`. Google Chrome is used for browser smoke tests. VS Code is
optional. The project leaves desktop apps, Git and the host's `openssl`,
`curl` and `shasum` commands to the system.

```sh
make setup
make doctor
```

`make setup` runs `mise install` using [mise.toml](mise.toml), then uses
uv to sync the locked Python packages into the generated `.state/venv`.
The operator uses mise's Python 3.14 interpreter, which has prebuilt
ClickHouse driver wheels on macOS and Linux. Changes to the tool or package
pins rebuild that virtual environment. No global mise configuration is required.

Make prepends the paths from `mise env --paths`, so the same commands work
without shell activation. For direct CLI use, activate mise in your shell
or run `mise exec -- kubectl version --client`. GitHub Actions reads the same tool
versions through [mise-action](https://github.com/jdx/mise-action).

## Quick start

Trust the dedicated repository CA. This is the only command that changes the
host trust store and macOS may ask for confirmation:

```sh
make trust
```

For a small cluster with PostgreSQL and no monitoring stack, run
`make up-minimal`. To include monitoring and pgAdmin, run the following.

```sh
make up-core
```

Or create the full cluster:

```sh
make up
```

Open `https://dashboard.k8s.localhost`. Run `make smoke` to
check the enabled services. Each setup target reconciles its own components.
Running a smaller profile on an existing node leaves extra components installed.
`make up` re-enables the full profile. It also starts previously suspended services.
Use `make enable SERVICE=<name>` to reconcile just one service.

The Makefile writes `.state/local-dev.kubeconfig` and leaves your global context
alone. For interactive kubectl or Helm commands in the current shell, run
`export KUBECONFIG="$PWD/.state/local-dev.kubeconfig"`. With a custom
`CLUSTER_NAME`, use `.state/<name>.kubeconfig`. Run `make cluster` once to
populate it for an existing Kind node. The host ports are shared across profiles,
so only one of these clusters can use them at a time.

### Add or suspend a service

```sh
make enable SERVICE=kafka
make enable SERVICE=valkey
make enable SERVICE=clickhouse
make enable SERVICE=mailpit
make enable SERVICE=garage
make enable SERVICE=nats
make disable SERVICE=clickhouse
```

Disabling ClickHouse or Valkey scales the workload and its companion UI, if
present, to zero. Kafka suspension pauses Strimzi reconciliation and removes
the broker PodSet while retaining the Kafka resource, node pool and PVC.
Re-enabling resumes reconciliation. Stop application writers before suspension.
Services and routes remain registered and may appear unavailable on the
dashboard. The `data/local-dev-features` ConfigMap tracks enabled modules.
Smoke tests, backups and credentials use this selection. To check a subset,
use `make smoke PROFILE=minimal` or `make smoke PROFILE=core`.

### Upgrading an existing cluster

If this checkout previously trusted the original mkcert root, run `make trust`
once before reconciling. The migration is described under TLS below.

`make up` updates the installed controllers, their CRDs, and the workloads on the
existing Kind node. Back up databases you want to keep before applying a major
upgrade. CloudNativePG upgrades existing PostgreSQL 18 volumes to PostgreSQL 19
in place while the database is offline. Kafka 4.4 uses KRaft metadata `4.4-IV2`.
Strimzi finalizes that metadata level after the broker is ready. See the
[CloudNativePG upgrade guide](https://cloudnative-pg.io/docs/1.31/postgres_upgrades/)
and [Strimzi upgrade guide](https://strimzi.io/docs/operators/1.4.0/deploying.html#proc-upgrade-kafka-kraft-str).

Kind sets the Kubernetes version and host port mappings when it creates the
node. For a new cluster, `make up` builds and caches the image pinned in
`kind.yaml` from official Kubernetes release artifacts and a pinned Kind base
image. To change the Kubernetes version or pick up changed port mappings, back
up any data you want to keep before recreating the cluster. The reset deletes
every PVC in that cluster.

```sh
make reset CONFIRM=1
make up
```

## Commands

| Command | Purpose |
| --- | --- |
| `make setup` | Install pinned mise tools and sync the operator environment |
| `make doctor` | Check tools, versions, Docker memory and port conflicts |
| `make up-minimal` | Start PostgreSQL and the HTTPS dashboard |
| `make health` | Report unhealthy pods, certificates and data controllers |
| `make diagnose` | Include warning events and recent logs from unhealthy pods |
| `make resources` | Compare live CPU and memory usage with requests and limits, plus available volume stats |
| `make diff` | Preview changes to active workload manifests and the dashboard chart using installed release values |
| `make versions` | Print pinned charts and node image plus installed releases and running images |
| `make check-updates` | Check charts, pinned image tags, dashboard packages and both Python dependency sets |
| `make seed` / `make verify-data` | Write repeatable fixtures or verify previously seeded data |
| `make backup` / `make restore BACKUP=<id> CONFIRM=1` | Transfer application data using a local backup |
| `make trust` | Generate the project CA and install it with mkcert |
| `make untrust` | Remove that CA from host trust stores |
| `make up-core` | Reconcile the lightweight profile |
| `make up` | Reconcile the full profile |
| `make dashboard` | Rebuild, load, and redeploy the dashboard |
| `make valkey-admin-image` | Build and load the preconfigured Valkey Admin image |
| `make load IMAGE=example/app:dev` | Load another local image into Kind |
| `make ports` | Print data-service host endpoints |
| `make credentials` | Print generated UI and data-service credentials |
| `make status` | Show nodes, Helm releases, pods, and ingresses |
| `make test` | Run operator tests, dashboard lint, type checks, unit tests and a production build |
| `make validate` | Render and schema-check every deployment input |
| `make smoke` | Test the running cluster and dashboard in Chrome |
| `make reset CONFIRM=1` | Delete the cluster and every local PVC |

Kind does not have a useful stop/start lifecycle. Leave the cluster running or
delete and recreate it. `make reset` does not remove the trusted CA; use
`make untrust` separately.

## TLS model

`make trust` creates a dedicated OpenSSL root in `.state/mkcert` and uses
mkcert to install its public certificate. The old mkcert root permits zero
intermediate CAs. On migration, the command uninstalls that project's old root
and archives the original files under `.state/mkcert.retired-<timestamp>`.
Keep these private. This trust change happens only when you run `make trust`.

`make up` sends cert-manager a one-year intermediate and the public chain.
The intermediate has a path length of zero and permits DNS names under
`.k8s.localhost`. The root private key stays on the host. The previous
`local-dev-ca` Secret is overwritten and its old apply annotation is removed.
Built-in Ingresses use the new `local-dev-intermediate` ClusterIssuer so they
get new leaf certificates. The original issuer name remains an alias. Update
custom Ingress annotations and redeploy them when migrating. Run `make tls`
or reconcile regularly to rotate the intermediate before it has fewer than
100 days left. After a root change, restart clients that cache trust settings.

Ingresses request certificates with:

```yaml
metadata:
  annotations:
    cert-manager.io/cluster-issuer: local-dev-intermediate
spec:
  tls:
    - hosts:
        - example.k8s.localhost
      secretName: example-tls
```

Never commit `.state/mkcert/rootCA-key.pem`. A copy of that key can impersonate
any site to a machine that trusts the CA.

Node clients do not always consult the macOS trust store. For a Node process,
set `NODE_EXTRA_CA_CERTS="$PWD/.state/mkcert/rootCA.pem"`.

cert-manager certificates cover the HTTPS endpoints on port 443. The dedicated
TCP entrypoints on 5432, 6379, 8123, 9000, and 9094 are passed through to their
services and are not TLS-terminated by cert-manager. They remain loopback-only.

## Observability

`make up` builds and loads the observability image from the pinned LGTM base.
`src/otel-lgtm/Dockerfile` uses upstream release images to update Grafana,
Prometheus, Tempo, and the OpenTelemetry Collector while keeping LGTM’s
startup scripts and provisioning. Bump the local image tag in the Makefile and
manifest when those build inputs change.

Alloy is the single collection path. It sends pod logs to Loki, receives OTLP
from local applications, and remote-writes Prometheus metrics into the LGTM
Prometheus instance. It scrapes Kubernetes state, kubelet/cAdvisor, platform
controllers, the LGTM components, and the native or exporter endpoint for each
data service. pgAdmin and Valkey Admin do not publish useful Prometheus
application metrics, so their CPU, memory, restarts, and logs come from
Kubernetes instead. Kafbat additionally publishes its Spring metrics.

Grafana provisions a `Local development` folder containing pinned community or
official dashboards for Kubernetes, Traefik, cert-manager, CloudNativePG,
ClickHouse, Strimzi Kafka, and Valkey. Small local dashboards remain for the
overview, the observability pipeline, Gatekeeper, and the admin/dashboard apps.
The vendored JSON, exact upstream revisions, local compatibility notes, and
checksums live in `manifests/observability/dashboards`, so recreating the cluster
is deterministic and does not require an internet connection at deploy time.

## Dashboard development

The [dashboard](src/dashboard) uses Bun for package management, unit tests
and the TypeScript Express server. Vite builds the React client with Tailwind
CSS, shadcn/ui and Lucide icons. The client and server share the API types
in [api.ts](src/dashboard/api.ts). Node remains a development dependency for
Playwright and other CLI tools. The production image runs Bun as a non-root
user and serves the compiled assets and API from the same origin.

For UI development, start a cluster with any profile, then run the following
from the repository root with mise activated.

```sh
cd src/dashboard
bun install --frozen-lockfile
NODE_EXTRA_CA_CERTS="$PWD/../../.state/mkcert/rootCA.pem" bun run dev
```

Open the loopback URL printed by Vite. It proxies `/api` to the running
HTTPS dashboard, including live updates and credential requests. Keep the
development server on loopback. Run `make dashboard` from the repository
root to deploy client or server changes to the cluster.

For a cluster-free check, run `make test` from the repository root, then
`cd src/dashboard && bun run test:ui`. Playwright starts the Bun server,
loads the production build in Chrome and intercepts the dashboard API
responses with test fixtures. Use `make smoke` to exercise a running cluster.

## Dashboard discovery and credentials

Kubernetes watches and a shared server-sent events stream refresh the service
list. Search by service, namespace or endpoint and filter by readiness.
**Web apps** opens the browser tools for ready services. **Available apps**
lists tools absent from smaller profiles. Copy the enable command and run it
from this checkout. Suspended resources keep their routes and appear under
**Not ready**. Only discovered resources contribute to readiness counts.
The dashboard shows readiness, TLS expiry and application failure reasons.
Core and full clusters also show node CPU, memory and /var disk usage from
Prometheus, refreshed every 20 seconds. Grafana Explore links open metrics,
logs and traces. The Live logs action follows the last 80 lines and new output
from application pods. Kubernetes log access is limited to `applications`.
The dashboard can list and watch cert-manager Certificates across namespaces.

Only services with a profile backed by a Kubernetes Secret show
`Reveal credentials`. Clicking the button fetches the credentials. Service discovery responses
and browser storage exclude credential values. The API uses a
fixed profile allowlist, disables response caching, and can `get` only
`postgres-app`, `clickhouse-credentials`, `pgadmin-credentials`, `garage-credentials`,
`nats-credentials`, `mailpit-credentials` and `valkey-credentials` in the `data` namespace. It cannot list Secrets or read a
Secret in another namespace.

Revealed fields and connection strings hide after 30 seconds or when you leave
the tab. Copied secrets stay in the system clipboard. Treat logs, diagnostics
and backup files as sensitive. The web API has no login. Only run trusted code
in this cluster because pods can also reach internal Services.

This convenience assumes the cluster dashboard remains loopback-only. Anyone
who can use `https://dashboard.k8s.localhost` from the host can reveal these
local development credentials.

Resources are opt-in. Add annotations such as:

```yaml
metadata:
  annotations:
    localdev.dashboard/enabled: "true"
    localdev.dashboard/name: Example API
    localdev.dashboard/category: Applications
    localdev.dashboard/description: Example service used during development
    localdev.dashboard/credentials: none
```

Annotated Ingresses become HTTPS links. Annotated Services receive cluster DNS
and port-forward instructions. A service that has permanent host access can
also provide `localdev.dashboard/host`, `localdev.dashboard/port`, and
`localdev.dashboard/protocol` annotations. Credential profiles are deliberately
code-defined rather than arbitrary Secret names; add a profile to the server
allowlist and the Role's `resourceNames` before referencing it from an
annotation.

## Deploy a local application

Try the included Python service on the full profile.

```sh
make app-deploy NAME=orders-api
curl -X POST https://orders-api.k8s.localhost/orders
curl https://orders-api.k8s.localhost/
make app-logs NAME=orders-api
```

Each POST inserts one PostgreSQL row, publishes the order ID to
`orders-api.events`, and caches the latest ID in Valkey. A NATS worker
stores an invoice in Garage, emails a signed link to Mailpit and publishes
a JetStream confirmation. Open the object browser and Mailpit from the dashboard.
Run `TEST_ORDERS=1 make smoke` after creating an order to check delivery.
Requests create OTLP traces. These demo writes are separate operations and can partially succeed.
The deployment appears in the dashboard automatically.

For your own app, start with the same example configured for PostgreSQL only.

```sh
make app-create NAME=invoices
# Edit apps/invoices/app.yaml, Dockerfile and source
make app-deploy NAME=invoices
make app-remove NAME=invoices
```

Use a unique lowercase DNS label up to 40 characters. A Dockerfile builds from
the app directory. Without one, Make loads an existing tagged local image.
The chart creates a Deployment and Service in `applications`. Its default
container user is 10001, port is 8080 and health endpoint is `/healthz`.
Set `ingress.enabled` to false to use the dashboard's port-forward command.
Override `resources`, `port`, and `healthPath` in the same file as needed.

| app.yaml switch | Runtime interface |
| --- | --- |
| `dependencies.postgres` | Dedicated database and login via `DATABASE_URL` |
| `dependencies.kafka` | `KAFKA_BOOTSTRAP_SERVERS` and a single-partition `KAFKA_TOPIC` named `<app>.events` |
| `dependencies.valkey` | `REDIS_URL` using the shared local Valkey login |
| `dependencies.smtp` | Mailpit via `SMTP_HOST` and `SMTP_PORT` |
| `dependencies.s3` | Garage bucket, AWS credentials and internal and public endpoints |
| `dependencies.nats` | NATS credentials and a dedicated JetStream subject prefix |
| `dependencies.temporal` | Frontend, namespace and worker task queue |
| `dependencies.oidc` | authentik client, issuer and HTTPS callback |
| `dependencies.openbao` | Read-only access to the app's KV path for 24 hours |
| `dependencies.ai` | LiteLLM URL, application key and model |
| `observability.enabled` | OTLP endpoint, protocol and service name when the monitoring stack is enabled |

Enable each dependency before deploying. See the [service guide](docs/development-services.md) for the exact variables. App removal retains credentials,
database and topic. Redeploy to reconnect. The sample assumes PostgreSQL is
enabled. Replace its code if your app does not use a database.

## Local application images

Use a real non-`latest` tag and load the image directly:

```sh
docker build -t example-api:dev-1 .
make load IMAGE=example-api:dev-1
```

Set `imagePullPolicy: IfNotPresent` in the workload. There is no local registry,
registry certificate, mirror, or image-cache synchronization loop.

## Data services

Display all generated local credentials:

```sh
make credentials
```

pgAdmin uses the generated login at `https://pgadmin.k8s.localhost`. The
`Local PostgreSQL` server is preloaded with the `app` database and retrieves its
password from CloudNativePG's `postgres-app` Secret. Kafbat requires no login in
this loopback-only setup and connects to Kafka through the internal listener.
Valkey Admin requires no separate UI login. A small image derivative adds the
`Local Valkey` connection at build time, while its server reads the generated
`valkey-credentials` Secret at runtime so the password is never included in
browser JavaScript. A fresh browser opens directly on the connected instance.

PostgreSQL clients connect to `postgres.k8s.localhost:5432`. ClickHouse clients
can use HTTPS on port 443, plain HTTP on 8123, or the native protocol on 9000.
The built-in ClickHouse dashboard first tries the default user. If it reports
an authentication error, enter the username and password from the ClickHouse
service card and select the search button to load the charts.
Kafka clients use `kafka.k8s.localhost:9094`. The single broker advertises that
same endpoint. Valkey clients use `valkey.k8s.localhost:6379`, the `default`
user, and the generated password printed by `make credentials`. The raw Valkey
connection is not TLS-encrypted and is deliberately bound to loopback only.

### Backup and restore

Stop writes, enable every service you want to include and run `make backup`.
It prints an ID under `.state/backups/`. Copy the entire directory somewhere
safe before deleting the checkout. To recover, bring up a fresh cluster with
the same services, then restore **before** deploying apps or seeding.

```sh
make restore BACKUP=20261219-153354 CONFIRM=1  # substitute your ID
make app-deploy NAME=orders-api
```

The local files are private, unencrypted logical exports. Use only your own
trusted backups. Checksums detect accidental damage. Restore checks destinations
before writing and fails if it finds conflicting data. There is no transaction
across services. After a partial restore use a fresh empty target.

- PostgreSQL exports the default app DB and generated `local_*` databases.
  Fresh clusters receive new logins and app connection Secrets.
- ClickHouse exports simple tables in `app` with DDL and Native data.
  Views, dictionaries and dependent schemas are outside this workflow.
- Valkey exports database zero with remaining TTLs at backup time.
- Kafka exports retained records, keys, headers, timestamps and partition counts.
  Internal topics, the smoke topic, consumer offsets and broker configuration
  are excluded. Replayed records receive new offsets.

- Garage exports the development bucket and provisioned app buckets, object
  bodies and common HTTP metadata. Restore generates fresh app keys.
- JetStream exports stream configuration and retained messages with headers.
  Consumers, delivery state, sequence numbers and timestamps are excluded.

The backup excludes monitoring history, UI state, captured email, platform databases
(including workflow and identity history), OpenBao state and Kubernetes objects.
Run restore before smoke tests create streams. The [Restic workflow](docs/development-services.md#encrypted-exports)
adds an encrypted copy outside the checkout.
`make seed` creates small fixtures for the enabled data stores. Use
`make verify-data` after a change to check them without reseeding.

Deleting the Kind cluster deletes all PVC data. Keep schema migrations and seed
steps reproducible rather than treating this cluster as a backup.

## Profiles and policy

The dashboard namespace carries `policy.localdev/enabled: "true"`. Gatekeeper
constraints match only namespaces with that label and currently warn about:

- Missing CPU or memory requests and limits
- Privileged containers
- Images without an explicit tag/digest, or images using `latest`

System, controller, observability, and data namespaces are excluded. Move a
constraint from `warn` to `deny` only after existing application workloads pass.

## Automated checks

`make validate` renders the local charts, all development modules and Argo CD and the platform, validates native
objects and CRDs against the pinned Kubernetes release, and checks custom
resources against the rendered operator schemas. Gatekeeper constraints are
matched to their templates and checked with a server-side dry run during full
smoke testing. The command also runs ShellCheck, Grafana checksums, Python
unit tests, ESLint, TypeScript checks, Bun unit tests and the Vite production build.

GitHub Actions validates pushes and pull requests and runs `make scan` on the repository, manifests, dashboard and orders images.
Main branch pushes and manual runs exercise a disposable node from minimal
through full. Weekly maintenance checks version drift and tests an upgrade
from the pinned baseline in `.github/workflows/integration.yml`. The CI root
is ephemeral. Browser checks bypass host trust in CI while curl and HTTP
database tests verify the generated chain explicitly.

## Troubleshooting

Check the overall state:

```sh
make health
make diagnose
export KUBECONFIG="$PWD/.state/local-dev.kubeconfig"
kubectl get certificate,certificaterequest -A
kubectl get events -A --sort-by=.lastTimestamp
```

If ports 80, 443, 5432, 6379, 8123, 9000, or 9094 are occupied, Kind cannot create
the node. Stop the conflicting process before retrying.

If an older checkout of this repository is still running, use that checkout's
legacy teardown before creating v2. The old setup changed the active network's
DNS servers and installed a different system CA. Teardown deletes the old Kind
cluster and all of its local data.
