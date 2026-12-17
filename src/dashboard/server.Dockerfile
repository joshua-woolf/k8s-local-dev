FROM node:26.15.0-alpine@sha256:df75aada7d777a1df91caffb68473c444bd6c9704280d878e6d66b4f638a58d3

WORKDIR /app
COPY package*.json ./
RUN npm ci --omit=dev && npm cache clean --force
COPY server ./server

ENV NODE_ENV=production
ENV OTEL_SERVICE_NAME=dashboard
ENV OTEL_EXPORTER_OTLP_ENDPOINT=http://alloy.observability.svc.cluster.local:4318
ENV OTEL_TRACES_SAMPLER=parentbased_traceidratio
ENV OTEL_TRACES_SAMPLER_ARG=1
ENV OTEL_PROPAGATORS=tracecontext,baggage
ENV OTEL_METRICS_EXPORTER=otlp

USER node
EXPOSE 3000
CMD ["node", "--import", "./server/tracing.js", "server/server.js"]
