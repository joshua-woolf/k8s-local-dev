import json
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import Mock, patch

import apps
import data
import ops
import validate
from confluent_kafka import TopicPartition
from jsonschema import Draft7Validator


class PlatformTests(unittest.TestCase):
    def test_scaffold(self):
        source = Path("examples").resolve()
        with tempfile.TemporaryDirectory() as directory, chdir(directory):
            Path("examples").symlink_to(source, target_is_directory=True)
            apps.main("create", "invoices")
            config = ops.yaml.safe_load(Path("apps/invoices/app.yaml").read_text())
            self.assertEqual(config["name"], "invoices")
            self.assertEqual(config["dependencies"], {"postgres": True, "kafka": False, "valkey": False})
            self.assertTrue(Path("apps/invoices/main.py").exists())
            with self.assertRaises(FileExistsError):
                apps.main("create", "invoices")

    def test_names(self):
        self.assertEqual(apps.check_name("api-2"), "api-2")
        for bad in ("", "dashboard", "../orders", "root;", "foo-", "AA", "x" * 41):
            with self.assertRaises(SystemExit):
                apps.check_name(bad)

    def test_profile_is_explicit_or_cluster_recorded(self):
        with patch.object(ops, "profile", "core"):
            self.assertEqual(ops.features(), {"core", "mailpit"})
        with (
            patch.object(ops, "profile", "auto"),
            patch.object(ops, "get", return_value={"data": {"enabled": "valkey core"}}),
        ):
            self.assertEqual(ops.features(), {"core", "valkey"})

    def test_disable_scales_valkey_without_removing_data(self):
        with (
            patch.dict(ops.os.environ, SERVICE="valkey"),
            patch.object(ops, "features", return_value={"core", "valkey"}),
            patch.object(ops, "kube") as kube,
            patch.object(ops, "record") as record,
        ):
            ops.toggle(False)
            self.assertEqual(kube.call_count, 2)
            for call in kube.call_args_list:
                self.assertIn("scale", call.args)
                self.assertIn("--replicas=0", call.args)
            record.assert_called_once_with({"core"})

    def test_unready_reason(self):
        pod = {"status": {"containerStatuses": [{"state": {"waiting": {"reason": "ImagePullBackOff"}}}]}}
        self.assertEqual(ops.reason(pod), "ImagePullBackOff")

    def test_custom_schema_rejects_unknown_fields(self):
        schema = validate.normalise({"type": "object", "properties": {"replicas": {"type": "integer"}}})
        self.assertFalse(Draft7Validator(schema).is_valid({"repilcas": 1}))

    def test_kafka_seeks_current_record(self):
        client = Mock()
        tp = TopicPartition("test", 0)
        client.get_watermark_offsets.return_value = (0, 9)
        msg = Mock()
        msg.error.return_value = None
        msg.offset.return_value = 8
        client.poll.return_value = msg
        self.assertEqual(list(data.read_partition(client, tp, 8)), [msg])
        self.assertEqual(client.assign.call_args.args[0][0].offset, 8)

    def test_restore_rejects_corruption_before_connecting(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(ops.os.environ, CONFIRM="1"):
            folder = Path(directory)
            (folder / "manifest.json").write_text(json.dumps({"files": {"app.dump": "wrong"}}))
            (folder / "app.dump").write_bytes(b"test")
            with self.assertRaisesRegex(SystemExit, "checksums"):
                data.restore(folder, set())

    def test_binary_backup_fields(self):
        for value in (None, b"", bytes(range(256))):
            self.assertEqual(data.decode(data.encode(value)), value)
