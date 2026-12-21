import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import addon_data
import addons
import apps
import connections
import engineering
import ops
import platform_services
import yaml


class AddonTests(unittest.TestCase):
    def test_provider_keys_are_never_reused_across_endpoints(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(ops.os.environ, {}, clear=True):
            ops.os.environ["AI_BASE_URL"] = "https://models.example.test/v1"
            with self.assertRaisesRegex(SystemExit, "together"):
                platform_services.model_settings({})
            key = Path(directory, "key")
            key.write_text("example-key")
            ops.os.environ.update(AI_MODEL="test", AI_KEY_FILE=str(key))
            remote = platform_services.model_settings({})
            self.assertEqual(remote["UPSTREAM_MODEL"], "openai/test")
            ops.os.environ.clear()
            self.assertEqual(platform_services.model_settings(remote), remote)
            ops.os.environ["OLLAMA_MODEL"] = "tiny"
            local = platform_services.model_settings(remote)
            self.assertNotEqual(local["UPSTREAM_KEY"], remote["UPSTREAM_KEY"])
            self.assertEqual(local["UPSTREAM_MODEL"], "ollama_chat/tiny")

    def test_only_full_includes_every_addon(self):
        self.assertEqual(ops.profiles["minimal"], set())
        self.assertEqual(ops.profiles["core"], {"core", "mailpit"})
        self.assertEqual(ops.profiles["full"] & addons.modules, addons.modules)
        self.assertEqual(
            set(connections.services.values()) - ops.optional, addons.modules - {"argocd", "hoppscotch"}
        )

    def test_full_reconciles_the_recorded_services_after_postgres(self):
        with patch.object(ops, "kube") as kube, patch.object(ops, "reconcile") as reconcile:
            ops.main("full")
            self.assertIn("cluster/postgres", kube.call_args.args)
            installed = {call.args[0] for call in reconcile.call_args_list}
            self.assertEqual(installed, ops.profiles["full"] - ops.profiles["core"] - {"policy"})

    def test_web_app_links_use_reserved_hosts_and_known_features(self):
        for app in addons.web_apps:
            self.assertIn(app["host"], apps.reserved)
            self.assertIn(app["feature"], ops.profiles["full"])
        self.assertEqual({app["feature"] for app in addons.web_apps}, ops.profiles["full"] - {"policy", "nats"})

    def test_operator_login_does_not_print_litellm_master_key(self):
        settings = {"UI_USERNAME": "admin", "UI_PASSWORD": "ui-only", "LITELLM_MASTER_KEY": "private"}
        with patch.object(addons, "secret", side_effect=[settings, {"key": "virtual"}]), patch("builtins.print") as output:
            addons.display({"litellm"}, "credentials")
            output.assert_any_call("litellm UI", "admin", "ui-only")
            self.assertNotIn("private", str(output.call_args_list))

    def test_disabled_dependencies_fail_before_provisioning(self):
        for key, name in connections.services.items():
            with self.subTest(dependency=key), self.assertRaisesRegex(SystemExit, "SERVICE=" + name):
                connections.check({key: True}, set(), True)
        for deps in [{"s3": "false"}, {"typo": True}, {"oidc": True}]:
            with self.assertRaises(SystemExit):
                connections.check(deps, addons.modules, False)
        connections.check({"postgres": True, "s3": False}, set(), False)

    def test_existing_credentials_are_never_regenerated(self):
        with (
            patch.object(addons, "get", return_value={"metadata": {}}),
            patch.object(addons, "secret", return_value={"password": "old"}),
            patch.object(addons, "save") as save,
        ):
            self.assertEqual(addons.ensure("test", {"password": "new"}), {"password": "old"})
            save.assert_not_called()

    def test_suspending_module_keeps_storage(self):
        with patch.object(addons, "kube") as kube:
            addons.suspend("garage")
            kube.assert_called_once_with(
                "-n", "data", "scale", "deployments", "-l", "localdev.module=garage", "--replicas=0"
            )

    def test_failed_deployment_does_not_record_success(self):
        with (
            patch.dict(ops.os.environ, SERVICE="temporal"),
            patch.object(ops, "profile", "auto"),
            patch.object(ops, "features", return_value=set()),
            patch.object(ops, "reconcile", side_effect=RuntimeError),
            patch.object(ops, "record") as record,
        ):
            with self.assertRaises(RuntimeError):
                ops.toggle(True)
            record.assert_not_called()

    def test_manifests_match_module_names_and_credential_allowlist(self):
        role = yaml.safe_load(Path("charts/dashboard/values.yaml").read_text())["credentials"]["secretNames"]
        for name in addons.modules - {"argocd"}:
            spec = yaml.safe_load((addons.directory / (name + ".yaml")).read_text())
            for workload in spec["workloads"].values():
                self.assertNotIn(":latest", workload["image"])
                if "credentials" in workload:
                    self.assertIn(workload["credentials"] + "-credentials", role)
                if "host" in workload:
                    self.assertIn(workload["host"], apps.reserved)
        for sensitive in ["openbao-credentials", "litellm-private", "authentik-private", "garage-private"]:
            self.assertNotIn(sensitive, role)

    def test_s3_conflicts_stop_restore(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(addon_data, "s3") as client:
            folder = Path(folder)
            (folder / "objects.json").write_text(json.dumps({"local-orders-api": []}))
            client.return_value.list_buckets.return_value = {"Buckets": [{"Name": "local-orders-api"}]}
            with self.assertRaisesRegex(SystemExit, "empty"):
                addon_data.recover_objects(folder, True)
            client.return_value.put_object.assert_not_called()

    def test_archive_checks_before_writing(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / "manifest.json").write_text('{"files": {}}')
            (folder / "extra").write_text("unexpected")
            with self.assertRaisesRegex(SystemExit, "checksums"):
                engineering.verify(folder)

    def test_collection_uses_public_app_hosts_only(self):
        from contextlib import chdir

        with (
            tempfile.TemporaryDirectory() as directory,
            chdir(directory),
            patch.object(engineering, "get") as get,
        ):
            Path(".state").mkdir()
            get.return_value = {
                "items": [
                    {"metadata": {"name": "orders-api"}, "spec": {"rules": [{"host": host}]}}
                    for host in ("orders-api.k8s.localhost", "external.test")
                ]
            }
            engineering.collection()
            items = json.loads(Path(".state/hoppscotch.json").read_text())
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["requests"][-1]["method"], "POST")


class StreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_stream_is_preserved_without_reading_sequence_zero(self):
        from contextlib import asynccontextmanager
        from unittest.mock import AsyncMock

        client = Mock()
        js = client.jetstream.return_value
        info = Mock()
        info.config.as_dict.return_value = {"name": "demo"}
        info.state.first_seq = info.state.last_seq = 0
        js.streams_info = AsyncMock(side_effect=[[info], []])

        @asynccontextmanager
        async def connection():
            yield client

        with tempfile.TemporaryDirectory() as directory, patch.object(addon_data, "broker", connection):
            await addon_data.transfer_streams(Path(directory), "backup")
            js.get_msg.assert_not_called()
            self.assertEqual(
                json.loads(Path(directory, "streams.jsonl").read_text()), {"config": {"name": "demo"}}
            )
