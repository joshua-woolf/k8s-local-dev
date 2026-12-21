"""Host-protocol checks, repeatable fixtures and logical data transfers for small local clusters."""

import base64
import hashlib
import json
import os
import re
import secrets
import ssl
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

import addon_data
import psycopg
from apps import database, sql
from clickhouse_driver import Client
from confluent_kafka import Consumer, KafkaError, Producer, TopicPartition
from confluent_kafka.admin import AdminClient, NewTopic
from ops import context, features, secret
from redis import Redis

broker = {
    "bootstrap.servers": "kafka.k8s.localhost:9094",
    "broker.address.family": "v4",
    "socket.timeout.ms": 10000,
}
marker = "localdev-fixture"
root = Path(".state/backups")


def postgres():
    creds = secret("postgres-app")
    return psycopg.connect(
        host="postgres.k8s.localhost",
        user=creds["username"],
        password=creds["password"],
        dbname="app",
        connect_timeout=8,
    )


def cache():
    return Redis(
        host="valkey.k8s.localhost", password=secret("valkey-credentials")["password"], socket_timeout=10
    )


def clickhouse():
    creds = secret("clickhouse-credentials")
    return Client(
        "clickhouse.k8s.localhost",
        user=creds["username"],
        password=creds["password"],
        database="app",
        connect_timeout=8,
    )


def topic(name, partitions=1):
    admin = AdminClient(broker)
    if name not in admin.list_topics(timeout=15).topics:
        result = admin.create_topics([NewTopic(name, num_partitions=partitions, replication_factor=1)])
        result[name].result(timeout=15)


def kafka_consumer():
    return Consumer(
        {
            **broker,
            "group.id": "localdev-transfer",
            "enable.auto.commit": False,
            "enable.partition.eof": True,
            "allow.auto.create.topics": False,
        }
    )


def send(producer, name, value, **kwargs):
    delivered = []
    producer.produce(
        name, value, on_delivery=lambda error, message: delivered.append((error, message)), **kwargs
    )
    require(producer.flush(20) == 0 and delivered and not delivered[0][0], "Kafka delivery")
    return delivered[0][1].offset()


def read_partition(consumer, tp, start=None):
    low, high = consumer.get_watermark_offsets(tp, timeout=15)
    offset = low if start is None else start
    consumer.assign([TopicPartition(tp.topic, tp.partition, offset)])
    while offset < high:
        msg = consumer.poll(15)
        if msg is None:
            raise TimeoutError(f"Kafka stalled at {tp} offset {offset}")
        if msg.error():
            if msg.error().code() == KafkaError._PARTITION_EOF and msg.offset() >= high:
                break
            raise RuntimeError(msg.error())
        if msg.offset() < high:
            yield msg
        offset = msg.offset() + 1


def require(condition, what):
    if not condition:
        raise SystemExit(f"Check failed for {what}")


def check(mode, enabled):
    seed = mode == "seed"
    smoke = mode == "smoke"
    nonce = secrets.token_hex(12)
    with postgres() as db:
        if seed:
            db.execute("CREATE TABLE IF NOT EXISTS localdev_fixture (id int PRIMARY KEY)")
            db.execute("INSERT INTO localdev_fixture VALUES (42) ON CONFLICT DO NOTHING")
        query = "SELECT 42" if smoke else "SELECT id FROM localdev_fixture WHERE id=42"
        require(db.execute(query).fetchone() == (42,), "PostgreSQL")
    if "valkey" in enabled:
        client = cache()
        key = "localdev-smoke:" + nonce if smoke else marker
        if smoke:
            client.set(key, nonce, ex=60)
        elif seed:
            client.set(key, marker)
        require(client.get(key) == (nonce if smoke else marker).encode(), "Valkey")
    if "clickhouse" in enabled:
        ch = clickhouse()
        if seed:
            ch.execute("CREATE TABLE IF NOT EXISTS localdev_fixture (id UInt32) ENGINE=MergeTree ORDER BY id")
            ch.execute(
                "INSERT INTO localdev_fixture SELECT 42 WHERE NOT EXISTS (SELECT 1 FROM localdev_fixture WHERE id=42)"
            )
        query = "SELECT 42" if smoke else "SELECT id FROM localdev_fixture WHERE id=42 LIMIT 1"
        require(ch.execute(query) == [(42,)], "ClickHouse native")
        creds = secret("clickhouse-credentials")
        for address in ["https://clickhouse.k8s.localhost/", "http://clickhouse.k8s.localhost:8123/"]:
            request = Request(
                address,
                data=b"SELECT 42",
                headers={"X-ClickHouse-User": creds["username"], "X-ClickHouse-Key": creds["password"]},
            )
            tls = ssl.create_default_context(cafile=os.environ["CA_ROOT"] + "/rootCA.pem")
            with urlopen(request, context=tls, timeout=10) as response:
                require(response.read().strip() == b"42", address)
    if "kafka" in enabled:
        name = "localdev-smoke" if smoke else marker
        if smoke or seed:
            topic(name)
        value = (nonce if smoke else marker).encode()
        consumer = kafka_consumer()
        tp = TopicPartition(name, 0)
        offset = None
        if smoke or (seed and not consumer.get_watermark_offsets(tp, timeout=15)[1]):
            producer = Producer(broker)
            offset = send(producer, name, value, partition=0)
        require(any(m.value() == value for m in read_partition(consumer, tp, offset)), "Kafka")
        consumer.close()
    addon_data.check(mode, enabled)
    print(
        mode,
        "passed for",
        ", ".join(["PostgreSQL", *sorted(enabled & {"kafka", "valkey", "clickhouse", "garage", "nats"})]),
    )


def encode(value):
    return None if value is None else base64.b64encode(value).decode()


def decode(value):
    return None if value is None else base64.b64decode(value, validate=True)


def transfer(path, restore, pod, *cmd):
    args = ["kubectl", "--context", context, "-n", "data", "exec", "-i", pod, "--", *cmd]
    with path.open("rb" if restore else "xb") as stream:
        subprocess.run(
            args,
            check=True,
            stdin=stream if restore else subprocess.DEVNULL,
            stdout=None if restore else stream,
        )


def pg_names():
    names = sql("SELECT datname FROM pg_database WHERE datname ~ '^local_[a-z][a-z0-9_]*$'").splitlines()
    return ["app", *sorted(names)]


def backup(folder, enabled):
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name in pg_names():
        transfer(folder / (name + ".dump"), False, "postgres-1", "pg_dump", "-U", "postgres", "-Fc", name)
    if "valkey" in enabled:
        client = cache()
        with (folder / "valkey.jsonl").open("x") as out:
            for key in client.scan_iter():
                data = client.dump(key)
                ttl = client.pttl(key)
                if data and ttl != -2:
                    print(json.dumps([encode(key), encode(data), max(ttl, 0)]), file=out)
    if "clickhouse" in enabled:
        tables = clickhouse().execute(
            "SELECT name, create_table_query FROM system.tables WHERE database='app'"
        )
        (folder / "tables.json").write_text(json.dumps(tables))
        for name, _ in tables:
            if not re.fullmatch(r"[A-Za-z_]\w*", name):
                raise SystemExit(f"Unsupported table name {name}")
            transfer(
                folder / (name + ".native"),
                False,
                "statefulset/clickhouse",
                "sh",
                "-ec",
                'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --query "$1"',
                "sh",
                f"SELECT * FROM app.`{name}` FORMAT Native",
            )
    if "kafka" in enabled:
        consumer = kafka_consumer()
        topics = {}
        with (folder / "kafka.jsonl").open("x") as out:
            for name, info in sorted(consumer.list_topics(timeout=15).topics.items()):
                if name.startswith("__") or name == "localdev-smoke":
                    continue
                partitions = info.partitions
                topics[name] = len(partitions)
                for partition in partitions:
                    for m in read_partition(consumer, TopicPartition(name, partition)):
                        headers = [(k, encode(v)) for k, v in (m.headers() or [])]
                        print(
                            json.dumps(
                                [
                                    name,
                                    partition,
                                    encode(m.key()),
                                    encode(m.value()),
                                    headers,
                                    m.timestamp()[1],
                                ]
                            ),
                            file=out,
                        )
        consumer.close()
        (folder / "topics.json").write_text(json.dumps(topics))
    addon_data.transfer(folder, "backup", enabled)
    files = {f.name: digest(f) for f in folder.iterdir()}
    (folder / "manifest.json").write_text(json.dumps({"enabled": sorted(enabled), "files": files}, indent=2))
    print(f"Backup complete. Restore with make restore BACKUP={folder.name} CONFIRM=1")


def digest(file):
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def restore(folder, enabled):
    if os.getenv("CONFIRM") != "1":
        raise SystemExit("Restore writes data to empty destinations. Supply BACKUP=<id> CONFIRM=1")
    manifest = json.loads((folder / "manifest.json").read_text())
    require(
        {f.name: digest(f) for f in folder.iterdir() if f.name != "manifest.json"} == manifest["files"],
        "backup checksums",
    )
    needed = set(manifest["enabled"]) & {"valkey", "clickhouse", "kafka", "garage", "nats"}
    require(needed <= enabled, f"missing services {needed - enabled}")
    names = [f.stem for f in folder.glob("*.dump")]
    with postgres() as db:
        require(
            not db.execute(
                "SELECT 1 FROM pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema')"
            ).fetchone(),
            "app database must be empty",
        )
    require(not (set(pg_names()) & set(names) - {"app"}), "application databases must be absent")
    if "valkey" in needed:
        client = cache()
        require(client.dbsize() == 0, "Valkey must be empty")
    if "clickhouse" in needed:
        ch = clickhouse()
        require(not ch.execute("SHOW TABLES"), "ClickHouse app must be empty")
    if "kafka" in needed:
        topics = json.loads((folder / "topics.json").read_text())
        admin = AdminClient(broker)
        require(
            not set(topics).intersection(admin.list_topics(timeout=15).topics), "Kafka topics must be absent"
        )
    addon_data.transfer(folder, "preview", needed)
    for name in names:
        if name != "app":
            require(name.startswith("local_"), "database name")
            database(name[6:].replace("_", "-"))
        transfer(
            folder / (name + ".dump"),
            True,
            "postgres-1",
            "pg_restore",
            "-U",
            "postgres",
            "-d",
            name,
            "--single-transaction",
            "--no-owner",
            "--role",
            name,
        )
    if "valkey" in needed:
        with (folder / "valkey.jsonl").open() as rows:
            for line in rows:
                key, value, ttl = json.loads(line)
                client.restore(decode(key), ttl, decode(value))
    if "clickhouse" in needed:
        for name, ddl in json.loads((folder / "tables.json").read_text()):
            require(re.fullmatch(r"[A-Za-z_]\w*", name), "table name")
            ch.execute(ddl)
            transfer(
                folder / (name + ".native"),
                True,
                "statefulset/clickhouse",
                "sh",
                "-ec",
                'clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --query "$1"',
                "sh",
                f"INSERT INTO app.`{name}` FORMAT Native",
            )
    if "kafka" in needed:
        for name, count in topics.items():
            topic(name, count)
        producer = Producer(broker)
        with (folder / "kafka.jsonl").open() as rows:
            for line in rows:
                name, partition, key, value, headers, timestamp = json.loads(line)
                send(
                    producer,
                    name,
                    decode(value),
                    key=decode(key),
                    partition=partition,
                    timestamp=timestamp,
                    headers=[(k, decode(v)) for k, v in headers],
                )
    addon_data.transfer(folder, "restore", needed)
    print("Restore complete")


if __name__ == "__main__":
    os.umask(0o077)
    mode = sys.argv[1]
    enabled = features()
    if mode == "backup":
        backup(root / time.strftime("%Y%m%d-%H%M%S"), enabled)
    elif mode == "restore":
        name = os.getenv("BACKUP", "")
        require(re.fullmatch(r"\d{8}-\d{6}", name), "BACKUP=<timestamp>")
        restore(root / name, enabled)
    else:
        check(mode, enabled)
