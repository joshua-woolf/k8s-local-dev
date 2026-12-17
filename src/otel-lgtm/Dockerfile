FROM docker.io/grafana/grafana:13.4.0-ubuntu@sha256:65d9af843625316b85b9cb89aad4c70f12db7238630a1cc7e66a20fc94205855 AS grafana
FROM quay.io/prometheus/prometheus:v3.17.0@sha256:6f3b8b7ead4fb2d146b89503b5d244ee51dfa58316badee0fabbbca78c141438 AS prometheus
FROM docker.io/grafana/tempo:3.1.2@sha256:9864b014568ad47fb5e8aab0a7b177c93fd4c0de73d80b2d7375a17cf0b0a731 AS tempo
FROM docker.io/otel/opentelemetry-collector-contrib:0.167.0@sha256:f563e1c93442c64c14b6922c9ec92ef611b74af509987e17014e685d64f2b8d0 AS collector
FROM docker.io/grafana/otel-lgtm:0.43.0@sha256:6e5adca86c16a083ab3b0b64a2b023e0edf2ab4aafd2135482fabc2e0e443de2 AS lgtm

FROM lgtm

# Replace Grafana's server and frontend together, keeping LGTM's provisioning.
RUN rm -rf /otel-lgtm/grafana
COPY --from=grafana /usr/share/grafana/ /otel-lgtm/grafana/
COPY --from=lgtm /otel-lgtm/grafana/conf/provisioning/ /otel-lgtm/grafana/conf/provisioning/
RUN chgrp -R 0 /otel-lgtm/grafana && chmod -R g=u /otel-lgtm/grafana

COPY --from=prometheus /bin/prometheus /otel-lgtm/prometheus/prometheus
COPY --from=prometheus /bin/promtool /otel-lgtm/prometheus/promtool
COPY --from=tempo /tempo /otel-lgtm/tempo/tempo
COPY --from=collector /otelcol-contrib /otel-lgtm/otelcol-contrib/otelcol-contrib

ENV LGTM_VERSION=v0.43.0-local.1 \
    GRAFANA_VERSION=v13.4.0 \
    PROMETHEUS_VERSION=v3.17.0 \
    TEMPO_VERSION=v3.1.2 \
    OPENTELEMETRY_COLLECTOR_VERSION=v0.167.0
