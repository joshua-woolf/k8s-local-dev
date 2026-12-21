"""POST /orders creates a sample order. GET / returns the current count."""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import fulfilment
import login
import psycopg
from kafka import KafkaProducer
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from redis import Redis

env = os.environ
if "OTEL_EXPORTER_OTLP_ENDPOINT" in env:
    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
tracer = trace.get_tracer(__name__)
cache = Redis.from_url(env["REDIS_URL"]) if "REDIS_URL" in env else None
producer = KafkaProducer(bootstrap_servers=env["KAFKA_BOOTSTRAP_SERVERS"]) if "KAFKA_TOPIC" in env else None
key = env.get("KAFKA_TOPIC", env.get("OTEL_SERVICE_NAME", "orders")) + ":latest"


def orders(create):
    with psycopg.connect(env["DATABASE_URL"], connect_timeout=5) as db:
        db.execute("CREATE TABLE IF NOT EXISTS orders (id bigserial PRIMARY KEY)")
        if create:
            order = db.execute("INSERT INTO orders DEFAULT VALUES RETURNING id").fetchone()[0]
        count = db.execute("SELECT count(*) FROM orders").fetchone()[0]
    if create:
        if producer:
            producer.send(env["KAFKA_TOPIC"], json.dumps({"id": order}).encode()).get(timeout=10)
        if cache:
            cache.set(key, order)
        fulfilment.submit(order)
    return {"orders": count, "latestCached": int(cache.get(key) or 0) if cache else None}


class Handler(BaseHTTPRequestHandler):
    def log_request(self, code="-", size="-"):
        self.log_message("%s %s %s", self.command, self.path.split("?")[0], code)

    def reply(self, status, value):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())

    def do_GET(self):
        if self.path == "/healthz":
            ready = fulfilment.ready()
            return self.reply(200 if ready else 503, {"ready": ready})
        if "OIDC_ISSUER" in env and self.path not in ("/", "/orders"):
            return login.handle(self)
        if self.path not in ("/", "/orders"):
            return self.reply(404, {})
        with tracer.start_as_current_span("list orders"):
            self.reply(200, orders(False))

    def do_POST(self):
        if self.path != "/orders":
            return self.reply(404, {})
        if "OIDC_ISSUER" in env:
            claims = login.user(self)
            if not claims:
                return self.reply(401, {"login": "/login"})
            if not {"developers", "operators"}.intersection(claims.get("groups", [])):
                return self.reply(403, {"error": "Missing order role"})
        with tracer.start_as_current_span("create order"):
            self.reply(201, orders(True))


fulfilment.start()
ThreadingHTTPServer(("0.0.0.0", int(env["PORT"])), Handler).serve_forever()
