FROM node:26.15.1-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS build

WORKDIR /app
COPY package*.json ./
RUN npm ci --omit=dev

FROM alpine:3.25@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e AS runtime
# Install just Node's runtime libraries, CA bundle and distribution metadata.
RUN mkdir -p /runtime/etc/apk && cp -R /etc/apk/keys /etc/apk/repositories /runtime/etc/apk/ \
    && apk --root /runtime --initdb --no-cache --no-scripts add libstdc++ ca-certificates-bundle alpine-release

FROM scratch
COPY --from=runtime /runtime/ /
COPY --from=build /usr/local/bin/node /usr/local/bin/node
WORKDIR /app
COPY --from=build /app/node_modules ./node_modules
COPY package.json .
COPY server ./server

ENV NODE_ENV=production
ENV OTEL_SERVICE_NAME=dashboard
ENV OTEL_EXPORTER_OTLP_ENDPOINT=http://alloy.observability.svc.cluster.local:4318
ENV OTEL_TRACES_SAMPLER=parentbased_traceidratio
ENV OTEL_TRACES_SAMPLER_ARG=1
ENV OTEL_PROPAGATORS=tracecontext,baggage
ENV OTEL_METRICS_EXPORTER=otlp

USER 10001:10001
EXPOSE 3000
CMD ["/usr/local/bin/node", "--import", "./server/tracing.js", "server/server.js"]
