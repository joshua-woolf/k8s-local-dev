FROM docker.io/library/node:26.15.0-bookworm-slim@sha256:4a5807762790d6e489c993634938788d597859e636be4c5219f4f3690119ba2f AS node

FROM node AS builder

WORKDIR /app

ADD --checksum=sha256:28dd1e52ecd9288419978e6b2be7f8dd0ac4aee4c7e1f712d6b10dda2460719c https://github.com/valkey-io/valkey-admin/archive/afc16e1a4b3505a755d5dd2c373b39e66d8465f8.tar.gz /tmp/valkey-admin.tar.gz
COPY preconfigured-local-connection.patch /tmp/preconfigured-local-connection.patch

RUN apt-get update \
    && apt-get install --yes --no-install-recommends patch \
    && rm -rf /var/lib/apt/lists/* \
    && tar --extract --gzip --file /tmp/valkey-admin.tar.gz --strip-components=1 \
    && patch --strip=1 < /tmp/preconfigured-local-connection.patch

ENV VITE_LOCAL_VALKEY_HOST=valkey.data.svc.cluster.local
ENV VITE_LOCAL_VALKEY_PORT=6379
ENV VITE_LOCAL_VALKEY_NAME="Local Valkey"

RUN npm ci
RUN npm run build:all

FROM docker.io/valkey/valkey-admin:1.4.0@sha256:44b6b7f69ec5586e7b19761b6844bced34cf46e2582f55fb3cc91dd1cd0e707e

LABEL org.opencontainers.image.source="https://github.com/valkey-io/valkey-admin"
LABEL org.opencontainers.image.version="1.4.0-local.1"

ENV NODE_VERSION=26.15.0
USER root
RUN apt-get update \
    && apt-get install --yes --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=builder /app/apps/server/dist /app/apps/server/dist
COPY --from=builder /app/apps/frontend/dist /app/apps/frontend/dist
USER node
