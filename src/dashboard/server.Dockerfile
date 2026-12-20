FROM oven/bun:1.4.5@sha256:3aa040e5445efa09d75bb428a64ba50db13e2b3ac9b6b0c7f145615f62b2ee18 AS base
WORKDIR /app
COPY package.json bun.lock ./

FROM base AS dependencies
RUN bun install --frozen-lockfile --production

FROM base AS build
RUN bun install --frozen-lockfile
COPY index.html vite.config.ts tsconfig.json api.ts ./
COPY client ./client
RUN bun --bun run build

FROM oven/bun:1.4.5-alpine@sha256:da816670775f4c2b4e990b6b1847cf5540dcdc721a42033dd331ce7a88ba6a3b AS bun
FROM alpine:3.25@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e AS runtime
RUN mkdir -p /runtime/etc/apk && cp -R /etc/apk/keys /etc/apk/repositories /runtime/etc/apk/ \
    && apk --root /runtime --initdb --no-cache --no-scripts add libstdc++ ca-certificates-bundle alpine-release

FROM scratch
COPY --from=runtime /runtime/ /
COPY --from=bun /usr/local/bin/bun /usr/local/bin/bun
WORKDIR /app
COPY --from=dependencies /app/node_modules ./node_modules
COPY --from=build /app/dist ./dist
COPY package.json api.ts ./
COPY server ./server

ENV BUN_RUNTIME_TRANSPILER_CACHE_PATH=0
ENV NODE_ENV=production
ENV OTEL_SERVICE_NAME=dashboard
ENV OTEL_EXPORTER_OTLP_ENDPOINT=http://alloy.observability.svc.cluster.local:4318
ENV OTEL_TRACES_SAMPLER=parentbased_traceidratio
ENV OTEL_TRACES_SAMPLER_ARG=1
ENV OTEL_PROPAGATORS=tracecontext,baggage
ENV OTEL_METRICS_EXPORTER=otlp

USER 10001:10001
EXPOSE 3000
CMD ["/usr/local/bin/bun", "server/server.ts"]
