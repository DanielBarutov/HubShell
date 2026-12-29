"""Server stage ordering and failure isolation without modifying a running stack."""

import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from client_release import COMPONENTS, IMAGE_ROOT
from client_update_cd import write_json
from server_deployment import (
    LIVE_FLAG,
    MIN_LIVE_FREE_BYTES,
    SLOT_BACKGROUND,
    SLOT_WEB,
    ComposeServer,
    MaintenanceBlocked,
    ensure_no_unfinished_migrations,
)


class ServerDeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        images = {
            f"HUBSHELL_{component}_IMAGE": f"{IMAGE_ROOT}/{name}@sha256:{'a' * 64}"
            for component, name in COMPONENTS.items()
        }
        self.server = ComposeServer(self.root, self.root / "secrets.env", self.root, images)
        self.actions = []
        self.config = {
            "name": "hubshell",
            "services": {
                name: {"image": images[key]}
                for name, key in {
                    "backend-http": "HUBSHELL_BACKEND_IMAGE",
                    "backend-grpc": "HUBSHELL_BACKEND_IMAGE",
                    "backend-migrate": "HUBSHELL_BACKEND_IMAGE",
                    "worker": "HUBSHELL_BACKEND_IMAGE",
                    "frontend": "HUBSHELL_FRONTEND_IMAGE",
                    "steam-guest-server": "HUBSHELL_STEAM_GUEST_IMAGE",
                }.items()
            },
        }
        self.config["services"]["postgres"] = {"image": "postgres:16"}
        self.config["services"]["redis"] = {"image": "redis:7"}
        self.server.run = self.compose_run
        self.server.backup = self.backup
        self.value = {"id": "deployment", "round_id": "round", "phase": "preparing"}

    def tearDown(self):
        self.temporary.cleanup()

    def compose_run(self, *args, **kwargs):
        self.actions.append(args)
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(self.config).encode())

    def backup(self, *args):
        self.actions.append(("backup", *args))

    def smoke(self):
        self.actions.append(("smoke",))

    def test_application_stop_backup_migration_and_smoke_are_ordered_without_infra_restart(self):
        self.server.update(self.value, self.smoke)
        names = [action[0] for action in self.actions]
        self.assertEqual(
            names,
            ["config", "pull", "stop", "backup", "backup", "run", "up", "exec", "exec", "smoke"],
        )
        stop = next(action for action in self.actions if action[0] == "stop")
        self.assertIn("worker", stop)
        self.assertNotIn("postgres", stop)
        self.assertNotIn("redis", stop)
        up = next(action for action in self.actions if action[0] == "up")
        self.assertIn("--no-deps", up)
        self.assertNotIn("down", names)
        self.assertTrue(json.loads((self.root / "server-stage.json").read_bytes())["ready"])

    def test_backup_failure_prevents_migration_and_deployment(self):
        def fail(*args):
            raise RuntimeError("restore verification failed")

        self.server.backup = fail
        with self.assertRaises(RuntimeError):
            self.server.update(self.value, self.smoke)
        self.assertFalse(any(action[0] in {"run", "up", "smoke"} for action in self.actions))
        self.assertFalse((self.root / "server-stage.json").exists())

    def test_wrong_project_mutable_image_or_build_prevents_any_change(self):
        for variant in ("project", "image", "build"):
            with self.subTest(variant=variant):
                original = json.loads(json.dumps(self.config))
                if variant == "project":
                    self.config["name"] = "production"
                elif variant == "image":
                    self.config["services"]["backend-http"]["image"] = "backend:latest"
                else:
                    self.config["services"]["backend-http"]["build"] = "."
                self.actions.clear()
                with self.assertRaises(ValueError):
                    self.server.update(self.value, self.smoke)
                self.assertEqual([action[0] for action in self.actions], ["config"])
                self.config = original

    def configure_idle_checks(self, counts):
        counts = iter(counts)

        def run(*args, **kwargs):
            response = self.compose_run(*args, **kwargs)
            if args[0] == "ps":
                response.stdout = b"backend-http\nbackend-grpc\nfrontend\nworker\n"
            elif args[:3] == ("exec", "-T", "postgres"):
                response.stdout = next(counts)
            return response

        self.server.run = run

    def test_active_games_prevent_stopping_the_server(self):
        self.configure_idle_checks([b"1\n"])
        with self.assertRaisesRegex(ValueError, "активные сессии"):
            self.server.update_idle(self.smoke)
        self.assertNotIn("stop", [action[0] for action in self.actions])

    def test_session_racing_shutdown_restores_previous_services(self):
        self.configure_idle_checks([b"0\n", b"1\n"])
        with self.assertRaisesRegex(ValueError, "активные сессии"):
            self.server.update_idle(self.smoke)
        self.assertEqual(
            self.actions[-1], ("start", "backend-grpc", "backend-http", "frontend", "worker")
        )
        self.assertNotIn("run", [action[0] for action in self.actions])
        self.assertFalse((self.root / "migration-started.json").exists())

    def test_idle_deploy_records_migration_and_readiness(self):
        self.configure_idle_checks([b"0\n", b"0\n"])
        self.server.update_idle(self.smoke)
        self.assertTrue((self.root / "migration-started.json").exists())
        self.assertTrue(json.loads((self.root / "server-stage.json").read_bytes())["ready"])

    def test_failed_migration_does_not_restart_old_services(self):
        self.configure_idle_checks([b"0\n", b"0\n"])
        run = self.server.run

        def fail_migration(*args, **kwargs):
            if args[0] == "run":
                raise RuntimeError("migration failed")
            return run(*args, **kwargs)

        self.server.run = fail_migration
        with self.assertRaisesRegex(RuntimeError, "migration failed"):
            self.server.update_idle(self.smoke)
        self.assertTrue((self.root / "migration-started.json").exists())
        self.assertNotIn("start", [action[0] for action in self.actions])
        self.assertFalse((self.root / "server-stage.json").exists())

    def test_failed_barrier_migration_requires_manual_review_before_retry(self):
        run = self.server.run

        def fail_health(*args, **kwargs):
            response = run(*args, **kwargs)
            if args[:3] == ("exec", "-T", "backend-grpc"):
                raise RuntimeError("grpc health failed")
            return response

        self.server.run = fail_health
        with self.assertRaisesRegex(RuntimeError, "grpc health failed"):
            self.server.update(self.value, self.smoke)
        self.assertTrue((self.root / "migration-started.json").exists())
        self.actions.clear()
        with self.assertRaisesRegex(
            MaintenanceBlocked, "Предыдущая миграция требует ручной проверки перед повтором."
        ):
            self.server.update(self.value, self.smoke)
        self.assertEqual([action[0] for action in self.actions], ["config"])

    def test_without_barrier_no_compose_command_runs(self):
        self.value["phase"] = "polling"
        with self.assertRaises(ValueError):
            self.server.update(self.value, self.smoke)
        self.assertEqual(self.actions, [])

    def test_verified_stage_report_resumes_with_smoke_only(self):
        self.server.update(self.value, self.smoke)
        report = json.loads((self.root / "server-stage.json").read_bytes())
        self.assertEqual(report["deployment_id"], self.value["id"])
        self.assertEqual(report["round_id"], self.value["round_id"])
        self.assertEqual(report["images"], self.server.images)
        self.assertTrue((self.root / "migration-started.json").exists())
        self.assertTrue(report["backup_restore_verified"])
        self.assertNotIn("live", report)
        self.actions.clear()
        self.server.update(self.value, self.smoke)
        self.assertEqual(self.actions, [("smoke",)])

    def test_mismatched_or_corrupt_stage_report_blocks_retry(self):
        self.server.update(self.value, self.smoke)
        stage = self.root / "server-stage.json"
        saved = json.loads(stage.read_bytes())
        for label, content in (
            ("other round", {**saved, "round_id": "other"}),
            ("other deployment", {**saved, "deployment_id": "other"}),
            ("other images", {**saved, "images": {}}),
            ("not ready", {**saved, "ready": False}),
            ("corrupt", "not json"),
        ):
            with self.subTest(label=label):
                stage.write_text(content if isinstance(content, str) else json.dumps(content))
                self.actions.clear()
                with self.assertRaisesRegex(
                    MaintenanceBlocked, "Ранее сохранённый отчёт не соответствует релизу."
                ):
                    self.server.update(self.value, self.smoke)
                self.assertEqual(self.actions, [])

    def test_unverified_or_live_stage_report_blocks_retry_before_compose(self):
        self.server.update(self.value, self.smoke)
        stage = self.root / "server-stage.json"
        saved = json.loads(stage.read_bytes())
        cases = [
            ("backup false", {**saved, "backup_restore_verified": False}),
            ("backup missing", {k: v for k, v in saved.items() if k != "backup_restore_verified"}),
            ("live", {**saved, "live": True}),
        ]
        for label, report in cases:
            with self.subTest(label=label):
                stage.write_text(json.dumps(report))
                self.actions.clear()
                with self.assertRaisesRegex(
                    MaintenanceBlocked, "Ранее сохранённый отчёт не соответствует релизу."
                ):
                    self.server.update(self.value, self.smoke)
                self.assertEqual(self.actions, [])

    def test_valid_normal_stage_report_closes_marker_in_root_and_child_job(self):
        images = self.server.images
        report = {"ready": True, "backup_restore_verified": True, "images": images}
        for label, directory in (("root", self.root), ("child", self.root / "earlier-job")):
            with self.subTest(label=label):
                self.tearDown()
                self.setUp()
                directory.mkdir(exist_ok=True)
                write_json(directory / "migration-started.json", {"images": self.server.images})
                write_json(directory / "server-stage.json", report)
                ensure_no_unfinished_migrations(self.root)
                self.server._ensure_no_unfinished_migration()
                self.assertEqual(self.actions, [])
                if label == "child":
                    self.configure_idle_checks([b"0\n", b"0\n"])
                    self.server.update_idle(self.smoke)
                    self.assertTrue((self.root / "server-stage.json").exists())

    def test_live_or_deep_stage_report_does_not_close_normal_marker(self):
        write_json(self.root / "migration-started.json", {"images": self.server.images})
        stage = self.root / "server-stage.json"
        cases = [
            (
                "live report",
                json.dumps({
                    "live": True, "ready": True,
                    "backup_restore_verified": True, "images": self.server.images,
                }).encode(),
            ),
            ("deep json", b"[" * 10000 + b"]" * 10000),
        ]
        for label, content in cases:
            with self.subTest(label=label):
                stage.write_bytes(content)
                for check in (
                    lambda: ensure_no_unfinished_migrations(self.root),
                    self.server._ensure_no_unfinished_migration,
                ):
                    with self.assertRaisesRegex(
                        MaintenanceBlocked, "Незавершённая миграция требует ручной проверки."
                    ):
                        check()

    def test_unhashable_live_stage_slot_blocks_without_type_error(self):
        marker = self.root / "live-migration-started.json"
        stage = self.root / "live-stage.json"
        marker.write_text("{}")
        for report in (
            {"live": True, "ready": True, "slot": []},
            {"live": True, "ready": True, "slot": {}},
            {"live": False, "ready": True, "slot": []},
        ):
            with self.subTest(report=report):
                write_json(stage, report)
                with self.assertRaisesRegex(MaintenanceBlocked, "Незавершённая миграция"):
                    ensure_no_unfinished_migrations(self.root)


class LiveFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "secrets.env").write_bytes(b"SECRET=value\n")
        self.images = {
            f"HUBSHELL_{component}_IMAGE": f"{IMAGE_ROOT}/{name}@sha256:{'a' * 64}"
            for component, name in COMPONENTS.items()
        }
        self.server = ComposeServer(
            self.root,
            self.root / "secrets.env",
            self.root,
            self.images,
            live=True,
            state_root=self.root / "live-state",
        )
        self.actions = []
        self.backup_kwargs = []
        self.compat = {
            "backendProtocol": 3,
            "databaseRevision": "20261227_120000_head",
            "v2Topics": ["v2.server.outbox", "v2.client.facts"],
        }
        self.idle_counts = iter([b"0\n", b"0\n"])
        services = {
            name: {"image": self.images[key]}
            for name, key in {
                "backend-http": "HUBSHELL_BACKEND_IMAGE",
                "backend-grpc": "HUBSHELL_BACKEND_IMAGE",
                "backend-migrate": "HUBSHELL_BACKEND_IMAGE",
                "frontend": "HUBSHELL_FRONTEND_IMAGE",
                "steam-guest-server": "HUBSHELL_STEAM_GUEST_IMAGE",
            }.items()
        }
        for slot in ("a", "b"):
            for role in SLOT_WEB + SLOT_BACKGROUND:
                key = {
                    "frontend": "HUBSHELL_FRONTEND_IMAGE",
                    "steam-guest-server": "HUBSHELL_STEAM_GUEST_IMAGE",
                    "steam-guest-worker": "HUBSHELL_STEAM_GUEST_IMAGE",
                }.get(role, "HUBSHELL_BACKEND_IMAGE")
                services[f"{role}-{slot}"] = {"image": self.images[key]}
        services["steam-guest-init"] = {"image": self.images["HUBSHELL_STEAM_GUEST_IMAGE"]}
        services["edge-proxy"] = {"image": "haproxy:3"}
        services["postgres"] = {"image": "postgres:16"}
        services["redis"] = {"image": "redis:7"}
        self.config = {
            "name": "hubshell",
            "services": services,
            "networks": {"live-admin": {"ipam": {"config": [{"subnet": "10.20.0.0/24"}]}}},
            "volumes": {},
        }
        self.running = sorted(
            name
            for name in services
            if name not in {"backend-migrate", "edge-proxy", "steam-guest-init"}
            and "-a" not in name and "-b" not in name
        )
        self.kafka_ready = True
        self.slot_images = {"a": self.images, "b": self.images}
        self.bad_image_role = None
        self.server.run = self.compose_run
        self.server.backup = self.backup
        self.server.docker_inspect_image = self.inspect_image
        self.server.proxy_control = self.proxy_control

    def proxy_stat_csv(self, rows):
        return "# pxname,svname,scur,status,weight\n" + "\n".join(rows) + "\n"

    def proxy_control(self, command):
        if command == "show stat":
            return self.proxy_stat_csv([
                f"{backend},slot-{slot},0,UP,{100 if slot == 'a' else 0}"
                for backend in ("http_slots", "frontend_slots", "grpc_slots", "steam_slots")
                for slot in ("a", "b")
            ])
        return ""

    def tearDown(self):
        self.temporary.cleanup()

    def smoke(self):
        self.actions.append(("smoke",))

    def backup(self, *args, **kwargs):
        self.actions.append(("backup", *args))
        self.backup_kwargs.append(kwargs)

    def inspect_image(self, container_id):
        service, slot = container_id.removeprefix("cid-").rsplit("-", 1)
        key = {
            "frontend": "HUBSHELL_FRONTEND_IMAGE",
            "steam-guest-server": "HUBSHELL_STEAM_GUEST_IMAGE",
            "steam-guest-worker": "HUBSHELL_STEAM_GUEST_IMAGE",
        }.get(service, "HUBSHELL_BACKEND_IMAGE")
        image = self.slot_images[slot][key]
        return image.replace("sha256:", "sha256:0") if self.bad_image_role == service else image

    def compose_run(self, *args, **kwargs):
        self.actions.append(args)
        stdout = b""
        if args[0] == "config":
            stdout = json.dumps(self.config).encode()
        elif args[:2] == ("ps", "-q"):
            stdout = f"cid-{args[2]}".encode()
        elif args[0] == "ps":
            stdout = " ".join(self.running).encode()
        elif args[:3] == ("exec", "-T", "postgres"):
            if args[-1].startswith("SELECT count(*)"):
                stdout = next(self.idle_counts)
            elif args[-1].startswith("SELECT version_num"):
                stdout = self.compat["databaseRevision"].encode() + b"\n"
        elif args[:3] == ("exec", "-T", "kafka"):
            group = args[-1]
            stdout = (
                f"GROUP           TOPIC\n{group}  v2.server.outbox\n".encode()
                if self.kafka_ready else b""
            )
        elif args[:4] == ("exec", "-T", "backend-http-a", "printenv"):
            stdout = b"release-1\n"
        return subprocess.CompletedProcess(args, 0, stdout=stdout)

    def prepare(self, counts=None, free=MIN_LIVE_FREE_BYTES + 1):
        if counts is not None:
            self.idle_counts = iter(counts)
        with (
            patch.dict(os.environ, {LIVE_FLAG: "1"}),
            patch("server_deployment.compute_compatibility", return_value=self.compat),
            patch("server_deployment.shutil.disk_usage", return_value=SimpleNamespace(free=free)),
        ):
            return self.server.prepare_live("release-1", self.smoke)

class LiveDeploymentTests(LiveFixture):
    def test_live_flag_guard_rejects_without_compose_commands(self):
        self.assertIn("compose.live.yml", self.server.command[-1])
        with patch.dict(os.environ, {LIVE_FLAG: ""}):
            with self.assertRaisesRegex(MaintenanceBlocked, "Live-деплой выключен"):
                self.server.prepare_live("release-1", self.smoke)
            with self.assertRaisesRegex(MaintenanceBlocked, "Live-деплой выключен"):
                self.server.proxy_switch("b")
        self.assertEqual(self.actions, [])

    def test_active_session_prevents_stopping_legacy_services(self):
        with self.assertRaisesRegex(MaintenanceBlocked, "активные сессии"):
            self.prepare(counts=[b"1\n"])
        self.assertNotIn("stop", [action[0] for action in self.actions])

    def test_racing_session_restores_legacy_and_skips_migration_marker(self):
        with self.assertRaisesRegex(MaintenanceBlocked, "активные сессии"):
            self.prepare(counts=[b"0\n", b"1\n"])
        self.assertEqual(
            self.actions[-1],
            ("start", "backend-grpc", "backend-http", "frontend", "steam-guest-server"),
        )
        self.assertFalse((self.root / "migration-started.json").exists())
        self.assertFalse((self.root / "live-migration-started.json").exists())
        self.assertNotIn("up", [action[0] for action in self.actions])

    def test_successful_preparation_orders_checks_and_writes_live_state(self):
        state = self.prepare(counts=[b"0\n", b"0\n"])
        self.assertEqual(
            [action[0] for action in self.actions],
            [
                "config", "ps", "pull", "exec", "stop", "exec", "backup", "backup",
                "run", "exec", "run", "run", "up", "exec", "ps", "ps", "ps", "ps",
                "exec", "exec", "exec", "exec", "smoke",
            ],
        )
        pull = self.actions[2]
        self.assertEqual(pull[-1], "backend-migrate")
        self.assertIn("backend-http", pull)
        stop = self.actions[4]
        self.assertNotIn("edge-proxy", stop)
        self.assertNotIn("postgres", stop)
        self.assertNotIn("backend-http-a", stop)
        self.assertEqual(self.actions[8], ("run", "--rm", "--no-deps", "backend-migrate"))
        self.assertIn("SELECT version_num FROM alembic_version", self.actions[9])
        self.assertEqual(self.actions[10], ("run", "--rm", "--no-deps", "steam-guest-init"))
        self.assertEqual(
            self.actions[11],
            (
                "run", "--rm", "--no-deps", "--user", "root", "--entrypoint", "sh", "edge-proxy",
                "-c", "printf '%s' 'a' > /etc/haproxy/live/active",
            ),
        )
        up = self.actions[12]
        self.assertEqual(up[0], "up")
        self.assertIn("--no-deps", up)
        self.assertEqual(
            list(up[up.index("edge-proxy") + 1 :]),
            [f"{role}-a" for role in SLOT_WEB + SLOT_BACKGROUND],
        )
        runs = [action for action in self.actions if action[0] == "run"]
        self.assertEqual(runs.count(("run", "--rm", "--no-deps", "steam-guest-init")), 1)
        self.assertNotIn("down", [action[0] for action in self.actions])
        self.assertFalse(any(str(arg).endswith("-b") for action in self.actions for arg in action))
        checks = self.actions[18:22]
        self.assertEqual(
            [check[2] for check in checks],
            ["backend-http-a", "backend-grpc-a", "frontend-a", "steam-guest-server-a"],
        )
        self.assertEqual(
            state,
            {
                "schemaVersion": 1,
                "slot": "a",
                "release_id": "release-1",
                "images": self.images,
                "env_sha256": hashlib.sha256(b"SECRET=value\n").hexdigest(),
                "config_sha256": self.server._config_sha256(self.config),
                "infra_images": {
                    "edge-proxy": "haproxy:3",
                    "postgres": "postgres:16",
                    "redis": "redis:7",
                },
                "topics": self.compat["v2Topics"],
                "db_revision": self.compat["databaseRevision"],
                "draining": None,
            },
        )
        self.assertEqual(json.loads((self.root / "live-state" / "live-state.json").read_bytes()), state)
        stage = json.loads((self.root / "live-stage.json").read_bytes())
        self.assertTrue(stage["live"] and stage["ready"])
        self.assertEqual(stage["slot"], "a")
        self.assertFalse((self.root / "server-stage.json").exists())
        self.assertEqual(
            json.loads((self.root / "live-migration-started.json").read_bytes()),
            {"images": self.images, "live": True},
        )
        self.assertFalse((self.root / "migration-started.json").exists())
        self.assertEqual(self.backup_kwargs, [{"directory": self.root / "live-backups"}] * 2)

    def test_live_config_requires_steam_guest_init_and_worker_images(self):
        for name in ("steam-guest-init", "steam-guest-worker-a"):
            with self.subTest(name=name):
                self.tearDown()
                self.setUp()
                del self.config["services"][name]
                with self.assertRaisesRegex(ValueError, "Resolved Compose images"):
                    self.prepare(counts=[b"0\n"])
                self.assertEqual([action[0] for action in self.actions], ["config"])
                self.config["services"][name] = {"image": "other:image"}
                self.actions.clear()
                with self.assertRaisesRegex(ValueError, "Resolved Compose images"):
                    self.prepare(counts=[b"0\n"])
                self.assertEqual([action[0] for action in self.actions], ["config"])

    def test_low_disk_space_refuses_before_any_mutation(self):
        with self.assertRaisesRegex(MaintenanceBlocked, "Недостаточно свободного места"):
            self.prepare(counts=[b"0\n"], free=MIN_LIVE_FREE_BYTES - 1)
        self.assertEqual([action[0] for action in self.actions], ["config", "ps"])

    def test_prepare_live_refuses_existing_state_running_slots_and_unfinished_migration(self):
        """
        Проверяет, что подготовка live-слота отклоняется до мутаций при уже
        подготовленном состоянии, работающем прокси/слотах, сервисах вне
        выбранного Compose и незавершённой миграции.
        """
        def existing_state():
            (self.root / "live-state").mkdir()
            (self.root / "live-state" / "live-state.json").write_text("{}")

        cases = [
            ("state", existing_state,
             "уже подготовлен", ["config"]),
            ("proxy", lambda: self.running.append("edge-proxy"),
             "уже работают", ["config", "ps"]),
            ("slot", lambda: self.running.append("backend-http-b"),
             "уже работают", ["config", "ps"]),
            ("foreign", lambda: self.running.append("rogue"),
             "вне выбранного Compose", ["config", "ps"]),
            ("migration", lambda: (self.root / "migration-started.json").write_text("{}"),
             "Незавершённая миграция", ["config"]),
            ("live migration", lambda: (self.root / "live-migration-started.json").write_text("{}"),
             "Незавершённая миграция", ["config"]),
        ]
        for label, change, message, commands in cases:
            with self.subTest(label=label):
                self.tearDown()
                self.setUp()
                change()
                with self.assertRaisesRegex(MaintenanceBlocked, message):
                    self.prepare(counts=[b"0\n"])
                self.assertEqual([action[0] for action in self.actions], commands)
                self.assertFalse((self.root / "live-stage.json").exists())

    def test_prepare_live_uses_isolated_backups_and_marker(self):
        old = self.root / "backups"
        old.mkdir()
        for database in ("gameclub", "steam_guest"):
            dump = old / f"{database}.dump"
            dump.write_bytes(b"old dump")
            write_json(old / f"{database}.json", {
                "database": database, "sha256": hashlib.sha256(b"old dump").hexdigest(),
                "bytes": len(b"old dump"), "restore_verified": True,
            })
        write_json(self.root / "server-stage.json", {"ready": True})
        original_run = self.server.run

        def run_with_dump(*args, **kwargs):
            if "pg_dump" in args:
                kwargs["stdout"].write(b"fresh dump")
                return subprocess.CompletedProcess(args, 0, stdout=b"")
            return original_run(*args, **kwargs)

        self.server.run = run_with_dump
        self.server.backup = lambda *args, **kwargs: ComposeServer.backup(self.server, *args, **kwargs)
        self.prepare(counts=[b"0\n", b"0\n"])
        live = self.root / "live-backups"
        for database in ("gameclub", "steam_guest"):
            self.assertEqual((live / f"{database}.dump").read_bytes(), b"fresh dump")
            marker = json.loads((live / f"{database}.json").read_bytes())
            self.assertTrue(marker["restore_verified"])
            self.assertEqual(marker["sha256"], hashlib.sha256(b"fresh dump").hexdigest())
            self.assertEqual((old / f"{database}.dump").read_bytes(), b"old dump")
        self.assertEqual(
            json.loads((self.root / "live-migration-started.json").read_bytes()),
            {"images": self.images, "live": True},
        )
        self.assertEqual(json.loads((self.root / "server-stage.json").read_bytes()), {"ready": True})
        self.assertEqual(json.loads((self.root / "live-stage.json").read_bytes()), {
            "release_id": "release-1", "images": self.images, "backup_restore_verified": True,
            "ready": True, "live": True, "slot": "a",
        })
        self.assertFalse((self.root / "migration-started.json").exists())

    def test_second_live_backup_failure_aborts_live_backups_and_retries_both(self):
        fail_second = [True]

        def backup(*args, **kwargs):
            if fail_second[0] and args[0] == "steam-guest-postgres":
                raise RuntimeError("second backup failed")
            ComposeServer.backup(self.server, *args, **kwargs)
            self.backup(*args, **kwargs)

        self.server.backup = backup
        with self.assertRaisesRegex(RuntimeError, "second backup failed"):
            self.prepare(counts=[b"0\n", b"0\n"])
        self.assertEqual(self.backup_kwargs, [{"directory": self.root / "live-backups"}])
        self.assertEqual(
            self.actions[-1],
            ("start", "backend-grpc", "backend-http", "frontend", "steam-guest-server"),
        )
        aborted = list(self.root.glob("live-backups-aborted-*"))
        self.assertEqual(len(aborted), 1)
        self.assertTrue((aborted[0] / "gameclub.json").exists())
        self.assertFalse((aborted[0] / "steam_guest.json").exists())
        self.assertFalse((self.root / "live-backups").exists())
        self.assertFalse((self.root / "live-migration-started.json").exists())
        self.assertFalse((self.root / "live-stage.json").exists())
        fail_second[0] = False
        self.actions.clear()
        self.backup_kwargs.clear()
        self.prepare(counts=[b"0\n", b"0\n"])
        self.assertEqual([a[1:] for a in self.actions if a[0] == "backup"], [
            ("postgres", "gameclub", "gameclub"),
            ("steam-guest-postgres", "steam_guest", "steam_guest"),
        ])
        self.assertEqual(self.backup_kwargs, [{"directory": self.root / "live-backups"}] * 2)
        self.assertTrue((self.root / "live-migration-started.json").exists())

    def test_stale_live_backups_block_prepare_before_any_mutation(self):
        stale = self.root / "live-backups"
        stale.mkdir()
        (stale / "gameclub.json").write_text("{}")
        with patch.object(Path, "rename", side_effect=OSError("rename denied")):
            with self.assertRaisesRegex(MaintenanceBlocked, "Не удалось подготовить каталог live-бэкапов"):
                self.prepare(counts=[b"0\n", b"0\n"])
        self.assertEqual([a[0] for a in self.actions], ["config", "ps"])
        self.assertTrue(stale.exists())
        self.assertFalse((self.root / "live-migration-started.json").exists())

    def test_failed_abort_rename_leaves_backups_for_next_prepare_cleanup(self):
        fail_second = [True]

        def backup(*args, **kwargs):
            if fail_second[0] and args[0] == "steam-guest-postgres":
                raise RuntimeError("second backup failed")
            ComposeServer.backup(self.server, *args, **kwargs)
            self.backup(*args, **kwargs)

        self.server.backup = backup
        with patch.object(Path, "rename", side_effect=OSError("rename denied")):
            with self.assertRaisesRegex(RuntimeError, "second backup failed"):
                self.prepare(counts=[b"0\n", b"0\n"])
        self.assertEqual(
            self.actions[-1],
            ("start", "backend-grpc", "backend-http", "frontend", "steam-guest-server"),
        )
        live = self.root / "live-backups"
        self.assertTrue((live / "gameclub.json").exists())
        self.assertFalse((live / "steam_guest.json").exists())
        self.assertEqual(list(self.root.glob("live-backups-aborted-*")), [])
        self.assertFalse((self.root / "live-migration-started.json").exists())

        fail_second[0] = False
        self.actions.clear()
        self.backup_kwargs.clear()
        renames = []
        original_rename = Path.rename

        def record_rename(target):
            renames.append((live, [a[0] for a in self.actions]))
            return original_rename(live, target)

        with patch.object(Path, "rename", side_effect=record_rename):
            self.prepare(counts=[b"0\n", b"0\n"])
        self.assertEqual(len(renames), 1)
        self.assertEqual(renames[0][0], live)
        self.assertEqual(renames[0][1], ["config", "ps"])
        self.assertNotIn("stop", renames[0][1])
        self.assertNotIn("backup", renames[0][1])
        aborted = list(self.root.glob("live-backups-aborted-*"))
        self.assertEqual(len(aborted), 1)
        self.assertTrue((aborted[0] / "gameclub.json").exists())
        self.assertFalse((aborted[0] / "steam_guest.json").exists())
        self.assertEqual([a[1:] for a in self.actions if a[0] == "backup"], [
            ("postgres", "gameclub", "gameclub"),
            ("steam-guest-postgres", "steam_guest", "steam_guest"),
        ])
        self.assertEqual(self.backup_kwargs, [{"directory": live}] * 2)
        for database in ("gameclub", "steam_guest"):
            self.assertTrue((live / f"{database}.json").exists())
        self.assertTrue((self.root / "live-migration-started.json").exists())

    def test_live_migration_marker_requires_live_stage_report(self):
        for label, report in (
            ("normal stage", {"ready": True, "live": False, "slot": "a"}),
            ("not ready", {"ready": False, "live": True, "slot": "a"}),
            ("bad slot", {"ready": True, "live": True, "slot": "c"}),
            ("list slot", {"ready": True, "live": True, "slot": []}),
            ("dict slot", {"ready": True, "live": True, "slot": {}}),
            ("malformed", "not json"),
        ):
            with self.subTest(label=label):
                self.tearDown()
                self.setUp()
                marker = self.root / "live-migration-started.json"
                stage = self.root / "live-stage.json"
                marker.write_text("{}")
                stage.write_text(json.dumps(report) if isinstance(report, dict) else report)
                with self.assertRaisesRegex(MaintenanceBlocked, "Незавершённая миграция"):
                    self.prepare(counts=[b"0\n"])
                self.assertEqual([action[0] for action in self.actions], ["config"])
        self.tearDown()
        self.setUp()
        marker = self.root / "live-migration-started.json"
        stage = self.root / "live-stage.json"
        marker.write_text("{}")
        write_json(stage, {
            "release_id": "release-1", "images": self.images,
            "ready": True, "live": True, "slot": "a",
        })
        self.prepare(counts=[b"0\n", b"0\n"])
        self.assertTrue((self.root / "live-state" / "live-state.json").exists())

    def test_prepare_live_cleans_new_slot_and_proxy_when_readiness_or_smoke_fails(self):
        """
        Проверяет, что сбой готовности или smoke-проверки при подготовке
        останавливает только новый слот вместе с прокси и не возвращает legacy.
        """
        slot_a = self.server._slot_services("a")
        for failure in ("readiness", "smoke"):
            with self.subTest(failure=failure):
                self.tearDown()
                self.setUp()
                if failure == "readiness":
                    blocked = MaintenanceBlocked("Новый слот не прошёл проверку готовности.")
                    with patch.object(self.server, "_slot_ready", side_effect=blocked):
                        with self.assertRaisesRegex(MaintenanceBlocked, "Новый слот не прошёл"):
                            self.prepare(counts=[b"0\n", b"0\n"])
                else:
                    with patch.object(self, "smoke", side_effect=RuntimeError("smoke failed")):
                        with self.assertRaisesRegex(RuntimeError, "smoke failed"):
                            self.prepare(counts=[b"0\n", b"0\n"])
                self.assertEqual(self.actions[-1], ("stop", "--timeout", "30", "edge-proxy", *slot_a))
                self.assertFalse(any(action[0] == "start" for action in self.actions))
                self.assertFalse((self.root / "live-state" / "live-state.json").exists())
                self.assertFalse((self.root / "live-stage.json").exists())

    def test_prepare_live_waits_for_confirmed_proxy_routes_before_smoke(self):
        default_control = self.server.proxy_control
        down = self.proxy_stat_csv([
            f"{backend},slot-{slot},0,DOWN,{100 if slot == 'a' else 0}"
            for backend in ("http_slots", "frontend_slots", "grpc_slots", "steam_slots")
            for slot in ("a", "b")
        ])
        stats_calls = []
        responses = iter([down, down, default_control("show stat")])
        self.server.proxy_control = lambda command: (
            (stats_calls.append(command), next(responses))[1] if command == "show stat" else ""
        )
        clock = [0.0]
        smoke_at = []
        with (
            patch("server_deployment.time.monotonic", side_effect=lambda: clock[0]),
            patch("server_deployment.time.sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)),
            patch.object(self, "smoke", side_effect=lambda: smoke_at.append(len(stats_calls))),
        ):
            self.prepare(counts=[b"0\n", b"0\n"])
        self.assertEqual(smoke_at, [3])
        self.assertTrue((self.root / "live-state" / "live-state.json").exists())
        self.assertTrue((self.root / "live-stage.json").exists())

    def test_prepare_live_aborts_without_smoke_when_proxy_routes_never_confirm(self):
        slot_a = self.server._slot_services("a")
        down = self.proxy_stat_csv([
            f"{backend},slot-{slot},0,DOWN,{100 if slot == 'a' else 0}"
            for backend in ("http_slots", "frontend_slots", "grpc_slots", "steam_slots")
            for slot in ("a", "b")
        ])
        self.server.proxy_control = lambda command: down if command == "show stat" else ""
        clock = [0.0]
        with (
            patch("server_deployment.time.monotonic", side_effect=lambda: clock[0]),
            patch("server_deployment.time.sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)) as sleep,
        ):
            with self.assertRaisesRegex(MaintenanceBlocked, "Маршруты live-прокси не подтверждены"):
                self.prepare(counts=[b"0\n", b"0\n"])
        self.assertGreater(sleep.call_count, 0)
        self.assertNotIn(("smoke",), self.actions)
        self.assertEqual(self.actions[-1], ("stop", "--timeout", "30", "edge-proxy", *slot_a))
        self.assertFalse((self.root / "live-state" / "live-state.json").exists())
        self.assertFalse((self.root / "live-stage.json").exists())

    def test_proxy_switch_sets_weights_and_verifies_routes_before_activating(self):
        commands = []
        csv = self.proxy_stat_csv([
            f"{backend},slot-{slot},0,UP,{100 if slot == 'b' else 0}"
            for backend in ("http_slots", "frontend_slots", "grpc_slots", "steam_slots")
            for slot in ("a", "b")
        ])
        self.server.proxy_control = lambda command: (commands.append(command), csv if command == "show stat" else "")[1]
        with patch.dict(os.environ, {LIVE_FLAG: "1"}):
            self.server.proxy_switch("b")
        self.assertEqual(
            commands,
            [
                command
                for backend in ("http_slots", "frontend_slots", "grpc_slots", "steam_slots")
                for command in (
                    f"set server {backend}/slot-b weight 100",
                    f"set server {backend}/slot-a weight 0",
                )
            ] + ["show stat"],
        )
        self.assertEqual(
            self.actions[-1],
            ("exec", "-T", "--user", "root", "edge-proxy", "sh", "-c", "printf '%s' 'b' > /etc/haproxy/live/active"),
        )

    def test_proxy_switch_rejects_bad_response_or_unconfirmed_routes(self):
        valid = lambda: self.proxy_stat_csv([
            f"{backend},slot-{slot},0,UP,{100 if slot == 'b' else 0}"
            for backend in ("http_slots", "frontend_slots", "grpc_slots", "steam_slots")
            for slot in ("a", "b")
        ])
        with patch.dict(os.environ, {LIVE_FLAG: "1"}):
            self.server.proxy_control = (
                lambda command: "No such server" if "steam_slots/slot-a" in command else ""
            )
            with self.assertRaisesRegex(MaintenanceBlocked, "Прокси отклонил переключение"):
                self.server.proxy_switch("b")
            self.assertEqual(self.actions, [])
            for label, stats in (
                ("header only", "# pxname,svname,scur,status,weight\n"),
                ("missing slot", self.proxy_stat_csv([
                    f"{backend},slot-a,0,UP,0" for backend in ("http_slots", "frontend_slots", "grpc_slots")
                ])),
                ("bad weight", self.proxy_stat_csv([
                    f"{backend},slot-{slot},0,UP,{0 if slot == 'b' else 100}"
                    for backend in ("http_slots", "frontend_slots", "grpc_slots", "steam_slots")
                    for slot in ("a", "b")
                ])),
                ("down target", self.proxy_stat_csv([
                    f"{backend},slot-{slot},0,"
                    f"{'DOWN' if backend == 'grpc_slots' and slot == 'b' else 'UP'},"
                    f"{100 if slot == 'b' else 0}"
                    for backend in ("http_slots", "frontend_slots", "grpc_slots", "steam_slots")
                    for slot in ("a", "b")
                ])),
                ("no status", "# pxname,svname,scur,weight\n"
                 "\n".join(f"{backend},slot-{slot},0,{100 if slot == 'b' else 0}"
                           for backend in ("http_slots", "frontend_slots", "grpc_slots", "steam_slots")
                           for slot in ("a", "b")) + "\n"),
            ):
                with self.subTest(label=label):
                    self.server.proxy_control = lambda command, stats=stats: (
                        stats if command == "show stat" else ""
                    )
                    with self.assertRaisesRegex(MaintenanceBlocked, "Маршруты live-прокси не подтверждены"):
                        self.server.proxy_switch("b")
                    self.assertEqual(self.actions, [])
            uweight = valid().replace("status,weight", "status,uweight")
            self.server.proxy_control = lambda command: uweight if command == "show stat" else ""
            self.server.proxy_switch("b")
            self.assertEqual(len(self.actions), 1)

    def test_proxy_active_sessions_parses_csv_and_rejects_broken_stats(self):
        valid = lambda: self.proxy_stat_csv([
            "http_slots,slot-a,3,UP,100",
            "http_slots,slot-b,0,UP,0",
            "frontend_slots,slot-a,2,UP,100",
            "frontend_slots,slot-b,0,UP,0",
            "grpc_slots,slot-b,4,UP,0",
            "grpc_slots,slot-a,0,UP,100",
            "steam_slots,slot-a,0,UP,100",
            "steam_slots,slot-b,1,UP,0",
            "other,slot-a,99,UP,0",
        ])
        with patch.dict(os.environ, {LIVE_FLAG: "1"}):
            self.server.proxy_control = lambda command: valid()
            self.assertEqual(self.server.proxy_active_sessions("a"), 5)
            for label, stats in (
                ("header only", "# pxname,svname,scur,status,weight\n"),
                ("missing backend", self.proxy_stat_csv([
                    "http_slots,slot-a,3,UP,100", "frontend_slots,slot-a,2,UP,100",
                    "grpc_slots,slot-a,0,UP,100",
                ])),
                ("duplicate", self.proxy_stat_csv([
                    "http_slots,slot-a,3,UP,100", "http_slots,slot-a,1,UP,100",
                    "frontend_slots,slot-a,2,UP,100", "grpc_slots,slot-a,0,UP,100",
                    "steam_slots,slot-a,0,UP,100",
                ])),
                ("broken header", "# pxname,svname\nhttp_slots,slot-a\n"),
                ("non-numeric", self.proxy_stat_csv([
                    "http_slots,slot-a,abc,UP,100", "frontend_slots,slot-a,2,UP,100",
                    "grpc_slots,slot-a,0,UP,100", "steam_slots,slot-a,0,UP,100",
                ])),
                ("negative", self.proxy_stat_csv([
                    "http_slots,slot-a,-3,UP,100", "frontend_slots,slot-a,2,UP,100",
                    "grpc_slots,slot-a,0,UP,100", "steam_slots,slot-a,0,UP,100",
                ])),
                ("empty scur", self.proxy_stat_csv([
                    "http_slots,slot-a,,UP,100", "frontend_slots,slot-a,2,UP,100",
                    "grpc_slots,slot-a,0,UP,100", "steam_slots,slot-a,0,UP,100",
                ])),
            ):
                with self.subTest(label=label):
                    self.server.proxy_control = lambda command, stats=stats: stats
                    with self.assertRaisesRegex(MaintenanceBlocked, "проверить соединения"):
                        self.server.proxy_active_sessions("a")
            self.actions.clear()
            for label, stats in (
                ("header only", "# pxname,svname,scur,status,weight\n"),
                ("empty scur", self.proxy_stat_csv([
                    "http_slots,slot-b,,UP,0", "frontend_slots,slot-b,0,UP,0",
                    "grpc_slots,slot-b,0,UP,0", "steam_slots,slot-b,0,UP,0",
                ])),
            ):
                with self.subTest(label=label):
                    self.actions.clear()
                    self.server.proxy_control = lambda command, stats=stats: stats
                    state = {"slot": "a", "draining": {"slot": "b"}}
                    with self.assertRaisesRegex(MaintenanceBlocked, "проверить соединения"):
                        self.server._release_drained_slot(state)
                    self.assertFalse(any(a[0] == "stop" for a in self.actions))
                    self.assertEqual(state["draining"], {"slot": "b"})


class LiveSwitchTests(LiveFixture):
    S1 = "11111111-1111-4111-8111-111111111111"
    S2 = "22222222-2222-4222-8222-222222222222"
    S3 = "33333333-3333-4333-8333-333333333333"
    S4 = "44444444-4444-4444-8444-444444444444"
    BACKENDS = ("http_slots", "frontend_slots", "grpc_slots", "steam_slots")

    def setUp(self):
        super().setUp()
        self.new_images = {k: v.replace("a" * 64, "b" * 64) for k, v in self.images.items()}
        mapping = dict(zip(self.images.values(), self.new_images.values()))
        for item in self.config["services"].values():
            item["image"] = mapping.get(item["image"], item["image"])
        self.server.images, self.server.environment = self.new_images, dict(os.environ, **self.new_images)
        self.slot_images = {"a": self.images, "b": self.new_images}
        self.state = {
            "schemaVersion": 1, "slot": "a", "release_id": "release-1", "images": self.images,
            "env_sha256": self.server._env_sha256(),
            "config_sha256": self.server._config_sha256(self.config),
            "infra_images": self.server._infra_images(self.config),
            "topics": list(self.compat["v2Topics"]), "db_revision": self.compat["databaseRevision"],
            "draining": None,
        }
        self.active_ids, self.statuses, self.actual_release = [], {}, "release-1"
        self.proxy_commands, self.proxy_stats, self.proxy_down_backend = [], 0, None
        self.proxy_weights = {
            (backend, f"slot-{slot}"): 100 if slot == "a" else 0
            for backend in self.BACKENDS for slot in ("a", "b")
        }
        self.proxy_error = None
        self.missing_background = None
        self.running = sorted(["edge-proxy", "postgres", "redis", *self.server._slot_services("a")])
        self.server.proxy_control, self.server.run = self.proxy_control, self.switch_run
        self.write_state(self.state)

    def write_state(self, state):
        self.server.state_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        write_json(self.server._live_state_path, state)

    def write_operation(self, phase, release="release-2", **extra):
        write_json(self.server._operation_path, {
            "release_id": release, "from_slot": "a", "from_release_id": "release-1",
            "to_slot": "b", "phase": phase, "sessions": None,
            "from_images": self.images, "to_images": self.new_images, **extra,
        })

    def operation(self):
        return json.loads(self.server._operation_path.read_bytes())

    def proxy_control(self, command):
        self.proxy_commands.append(command)
        if command == "show stat":
            return "# pxname,svname,scur,status,weight\n" + "\n".join(
                f"{backend},{server},{self.proxy_stats},"
                f"{'DOWN' if backend == self.proxy_down_backend and server == 'slot-b' else 'UP'},"
                f"{self.proxy_weights[backend, server]}"
                for backend in self.BACKENDS for server in ("slot-a", "slot-b")
            ) + "\n"
        if command.startswith("set server "):
            target = command.split()[2]
            backend, server = target.split("/")
            if self.proxy_error and self.proxy_error in command:
                return "No such server"
            self.proxy_weights[backend, server] = int(command.split()[-1])
        return ""

    def switch_run(self, *args, **kwargs):
        response = self.compose_run(*args, **kwargs)
        if args[0] == "ps" and "--status" in args:
            names = set(self.running)
            if self.missing_background:
                names.discard(self.missing_background)
            response.stdout = " ".join(sorted(names)).encode()
        elif args[:3] == ("exec", "-T", "postgres"):
            query = args[-1]
            if query.startswith("SELECT id FROM gaming_sessions"):
                response.stdout = "".join(f"{item}\n" for item in self.active_ids).encode()
            elif query.startswith("SELECT id || ':' || status"):
                response.stdout = "".join(f"{item}:{self.statuses[item]}\n" for item in self.active_ids if item in self.statuses).encode()
            elif query.startswith("SELECT version_num"):
                response.stdout = self.compat["databaseRevision"].encode() + b"\n"
        elif args[:3] == ("exec", "-T", "kafka"):
            group = args[-1]
            response.stdout = (
                f"GROUP           TOPIC\n{group}  v2.server.outbox\n".encode()
                if self.kafka_ready else b""
            )
        elif args[:4] == ("exec", "-T", "backend-http-a", "printenv"):
            response.stdout = self.actual_release.encode() + b"\n"
        elif args[:4] == ("exec", "-T", "backend-http-b", "printenv"):
            response.stdout = b"release-2\n"
        elif args[0] in {"up", "stop", "start"}:
            names = set(args) & self.config["services"].keys()
            self.running = sorted((set(self.running) - names) if args[0] == "stop" else (set(self.running) | names))
        return response

    def activate_b(self):
        self.running = sorted([*self.running, *self.server._slot_services("b", SLOT_BACKGROUND)])
        for backend in self.BACKENDS:
            self.proxy_weights[backend, "slot-b"] = 100
            self.proxy_weights[backend, "slot-a"] = 0

    def smoke(self):
        self.actions.append(("smoke",))

    def fail_smoke(self):
        self.actions.append(("smoke",))
        raise RuntimeError("smoke failed")

    def switch(self, release_id="release-2", smoke=None, free=MIN_LIVE_FREE_BYTES + 1):
        with (
            patch.dict(os.environ, {LIVE_FLAG: "1"}),
            patch("server_deployment.compute_compatibility", return_value=self.compat),
            patch("server_deployment.shutil.disk_usage", return_value=SimpleNamespace(free=free)),
        ):
            return self.server.update_live(release_id, smoke or self.smoke)

    def mutations(self):
        return [a for a in self.actions if a[0] in {"pull", "stop", "up", "backup", "down", "run"}] + [
            c for c in self.proxy_commands if c.startswith("set server")
        ]

    def weights(self, slot):
        other = "b" if slot == "a" else "a"
        return [c for b in self.BACKENDS for c in (
            f"set server {b}/slot-{slot} weight 100", f"set server {b}/slot-{other} weight 0")]

    def test_happy_path_orders_web_switch_background_and_commit(self):
        self.active_ids = [self.S1, self.S2]
        state = self.switch()
        actions, names = self.actions, [a[0] for a in self.actions]
        self.assertEqual([a for a in actions if a[0] == "pull"], [("pull", *self.server._slot_services("b"))])
        self.assertEqual([a[1:] for a in actions if a[0] == "backup"], [
            ("postgres", "gameclub", "gameclub"), ("steam-guest-postgres", "steam_guest", "steam_guest")])
        ups = [a for a in actions if a[0] == "up"]
        self.assertEqual(ups[0], ("up", "-d", "--no-deps", "--pull", "never", "--wait", "--wait-timeout", "180",
                                  *self.server._slot_services("b", SLOT_WEB)))
        self.assertEqual(ups[1], ("up", "-d", "--no-deps", "--pull", "never",
                                  *self.server._slot_services("b", SLOT_BACKGROUND)))
        self.assertIn("scheduler-b", ups[1])
        self.assertIn("steam-guest-worker-b", ups[1])
        sets = [c for c in self.proxy_commands if c.startswith("set server")]
        self.assertEqual(self.proxy_commands[0], "show stat")
        self.assertEqual(sets[:8], self.weights("b"))
        self.assertIn(("exec", "-T", "--user", "root", "edge-proxy", "sh", "-c", "printf '%s' 'b' > /etc/haproxy/live/active"), actions)
        stops = [a for a in actions if a[0] == "stop"]
        self.assertEqual(stops[0], ("stop", "--timeout", "120", *self.server._slot_services("a", SLOT_BACKGROUND)))
        self.assertFalse(any("backend-http-a" in a for a in stops))
        self.assertEqual(names[-1], "ps")
        self.assertIn("smoke", names)
        self.assertNotIn("down", names)
        self.assertNotIn("pg_restore", [str(arg) for a in actions for arg in a])
        self.assertEqual(state, {**self.state, "slot": "b", "release_id": "release-2", "images": self.new_images,
                                 "draining": {"slot": "a", "release_id": "release-1", "images": self.images}})
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), state)
        self.assertEqual(self.operation()["from_images"], self.images)
        self.assertEqual(self.operation()["to_images"], self.new_images)
        stage = json.loads((self.root / "live-stage.json").read_bytes())
        self.assertTrue(stage["live"] and stage["ready"] and stage["backup_restore_verified"])
        self.assertEqual((stage["slot"], self.operation()["phase"]), ("b", "completed"))

    def test_preflight_refusals_do_not_mutate(self):
        def normal_stage_with_live_marker():
            (self.root / "live-migration-started.json").write_text("{}")
            write_json(self.root / "server-stage.json", {"ready": True, "live": False, "slot": "a"})

        cases = [
            ("env", lambda: (self.root / "secrets.env").write_bytes(b"SECRET=other\n"), "Файл секретов изменился", 0),
            ("infra", lambda: self.config["services"]["postgres"].update(image="postgres:17"), "Инфраструктура Compose изменилась", 0),
            ("topics", lambda: self.compat.update(v2Topics=["v2.other"]), "V2-топики изменились", 0),
            ("target_revision", lambda: self.compat.update(databaseRevision="20260101_head"), "Требуется миграция БД", 0),
            ("db_revision", lambda: setattr(self.server, "_db_revision", lambda: "20260101_head"), "Ревизия БД изменилась", 0),
            ("release_id", lambda: setattr(self, "actual_release", "release-0"), "Фактическая версия работающего слота", 0),
            ("migration", lambda: (self.root / "migration-started.json").write_text("{}"), "Незавершённая миграция", 0),
            ("live migration", normal_stage_with_live_marker, "Незавершённая миграция", 0),
            ("disk", lambda: None, "Недостаточно свободного места", MIN_LIVE_FREE_BYTES - 1),
        ]
        for label, change, message, free in cases:
            with self.subTest(label=label):
                self.tearDown()
                self.setUp()
                change()
                with self.assertRaisesRegex(MaintenanceBlocked, message):
                    self.switch(free=free or MIN_LIVE_FREE_BYTES + 1)
                self.assertEqual(self.mutations(), [])

    def test_missing_proxy_active_web_slot_or_foreign_service_blocks_switch(self):
        """
        Проверяет, что отсутствие прокси или активного веб-слота, а также
        сервис вне Compose блокируют live-переключение до любых мутаций.
        """
        cases = [
            ("proxy", lambda: self.running.remove("edge-proxy"), "Live-прокси или веб-слот"),
            ("web", lambda: self.running.remove("backend-http-a"), "Live-прокси или веб-слот"),
            ("foreign", lambda: self.running.append("rogue"), "вне выбранного Compose"),
        ]
        for label, change, message in cases:
            with self.subTest(label=label):
                self.tearDown()
                self.setUp()
                change()
                with self.assertRaisesRegex(MaintenanceBlocked, message):
                    self.switch()
                self.assertEqual(self.mutations(), [])

    def test_invalid_draining_state_blocks_switch(self):
        """
        Проверяет, что некорректный или равный активному слот в draining
        блокирует переключение до остановки сервисов и смены маршрутов.
        """
        states = (
            {"slot": "a", "release_id": "release-0"},
            {"slot": "c", "release_id": "release-0"},
            "b",
        )
        for draining in states:
            with self.subTest(draining=draining):
                self.tearDown()
                self.setUp()
                self.write_state({**self.state, "draining": draining})
                with self.assertRaisesRegex(MaintenanceBlocked, "Некорректное состояние освобождающегося слота"):
                    self.switch()
                self.assertEqual(self.mutations(), [])

    def test_corrupted_draining_state_blocks_before_switch_with_b_running(self):
        for draining in ({}, {"slot": []}, "b"):
            with self.subTest(draining=draining):
                self.tearDown()
                self.setUp()
                self.activate_b()
                self.write_operation("old_background_stopped")
                self.proxy_stats = 3
                self.write_state({**self.state, "draining": draining})
                with self.assertRaisesRegex(
                    MaintenanceBlocked, "Некорректное состояние освобождающегося слота"
                ):
                    self.switch()
                self.assertEqual(self.mutations(), [])

    def test_draining_slot_blocks_until_connections_close_then_releases(self):
        self.state["draining"] = {"slot": "b", "release_id": "release-0", "images": self.images}
        self.write_state(self.state)
        self.proxy_stats = 3
        with self.assertRaisesRegex(MaintenanceBlocked, "Старый слот ещё обслуживает"):
            self.switch()
        self.assertEqual(self.mutations(), [])
        self.proxy_stats = 0
        self.actions.clear()
        state = self.switch()
        names = [a[0] for a in self.actions]
        self.assertEqual(next(a for a in self.actions if a[0] == "stop"),
                         ("stop", "--timeout", "120", *self.server._slot_services("b")))
        self.assertLess(names.index("stop"), names.index("pull"))
        self.assertIn("show stat", self.proxy_commands)
        self.assertEqual((state["slot"], state["draining"]["slot"]), ("b", "a"))

    def test_invalid_draining_proxy_stats_blocks_switch(self):
        self.state["draining"] = {"slot": "b", "release_id": "release-0", "images": self.images}
        self.write_state(self.state)
        self.proxy_stats = -3
        with self.assertRaisesRegex(MaintenanceBlocked, "проверить соединения"):
            self.switch()
        self.assertEqual(self.mutations(), [])

    def test_readiness_failure_stops_target_web_and_retry_completes(self):
        failure = MaintenanceBlocked("Новый слот не прошёл проверку готовности.")
        with patch.object(self.server, "_slot_ready", side_effect=failure):
            with self.assertRaisesRegex(MaintenanceBlocked, "Новый слот не прошёл"):
                self.switch()
        self.assertEqual(self.actions[-1],
                         ("stop", "--timeout", "30", *self.server._slot_services("b", SLOT_WEB)))
        self.assertEqual(self.proxy_commands, [])
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes())["slot"], "a")
        self.assertEqual(self.operation()["phase"], "failed_ready")
        self.assertFalse(any("backend-http-a" in a for a in self.actions if a[0] == "stop"))
        self.actions.clear()
        self.assertEqual((self.switch()["slot"], self.operation()["phase"]), ("b", "completed"))

    def test_post_switch_failures_rollback_routes_and_background(self):
        for failure in ("smoke", "session"):
            with self.subTest(failure=failure):
                self.tearDown()
                self.setUp()
                self.active_ids, self.statuses = [self.S1], {self.S1: "running"}
                smoke = self.fail_smoke if failure == "smoke" else self.smoke
                sessions = ([{self.S1}, {self.S2}] if failure == "session" else None)
                with patch.object(self.server, "_active_session_ids",
                                  wraps=self.server._active_session_ids, side_effect=sessions):
                    with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
                        self.switch(smoke=smoke)
                sets = [c for c in self.proxy_commands if c.startswith("set server")]
                self.assertEqual(sets[:8], self.weights("b"))
                self.assertEqual(sets[8:16], self.weights("a"))
                stops = [a for a in self.actions if a[0] == "stop"]
                ups = [a for a in self.actions if a[0] == "up"]
                self.assertEqual(stops[-1],
                                 ("stop", "--timeout", "30", *self.server._slot_services("b", SLOT_BACKGROUND)))
                self.assertEqual([a for a in self.actions if a[0] == "start"],
                                 [("start", *self.server._slot_services("a", SLOT_BACKGROUND))])
                self.assertFalse(any(
                    set(self.server._slot_services("a", SLOT_BACKGROUND)).issubset(a)
                    for a in ups
                ))
                self.assertFalse(any("backend-http-b" in a for a in stops))
                state = json.loads(self.server._live_state_path.read_bytes())
                self.assertEqual((state["slot"], state["release_id"]), ("a", "release-1"))
                self.assertEqual(state["draining"],
                                 {"slot": "b", "release_id": "release-2", "images": self.new_images})
                self.assertEqual(self.operation()["phase"], "rolled_back")
                self.assertEqual(len([a for a in self.actions if a[0] == "backup"]), 2)
                self.assertNotIn("pg_restore", [str(arg) for a in self.actions for arg in a])

    def test_completed_session_allows_switch_other_status_rolls_back(self):
        for status in ("completed", "running", None):
            with self.subTest(status=status):
                self.tearDown()
                self.setUp()
                statuses = {} if status is None else {self.S1: status}
                with (
                    patch.object(self.server, "_active_session_ids", side_effect=[{self.S1, self.S2}, {self.S2, self.S3}]),
                    patch.object(self.server, "_session_statuses", return_value=statuses),
                ):
                    if status == "completed":
                        self.assertEqual((self.switch()["slot"], self.operation()["phase"]), ("b", "completed"))
                    else:
                        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения"):
                            self.switch()
                        self.assertEqual(json.loads(self.server._live_state_path.read_bytes())["slot"], "a")
                        self.assertIn("set server http_slots/slot-a weight 100", self.proxy_commands)

    def test_mixed_completed_and_lost_sessions_trigger_rollback(self):
        """
        Проверяет, что при нескольких сессиях до переключения исчезновение хотя
        бы одной из них, кроме явно completed, вызывает откат, а новые сессии
        после переключения этому не мешают.
        """
        with (
            patch.object(self.server, "_active_session_ids",
                         side_effect=[{self.S1, self.S2, self.S3}, {self.S3, self.S4}]),
            patch.object(self.server, "_session_statuses", return_value={self.S1: "completed"}),
        ):
            with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
                self.switch()
        state = json.loads(self.server._live_state_path.read_bytes())
        self.assertEqual((state["slot"], state["release_id"]), ("a", "release-1"))
        self.assertEqual(state["draining"],
                         {"slot": "b", "release_id": "release-2", "images": self.new_images})
        self.assertIn("set server http_slots/slot-a weight 100", self.proxy_commands)

    def test_keyboard_interrupt_resumes_without_repeating_mutations(self):
        def interrupt():
            self.actions.append(("smoke",))
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.switch(smoke=interrupt)
        self.assertEqual(self.operation()["phase"], "background_started")
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes())["slot"], "a")
        self.actions.clear()
        self.proxy_commands.clear()
        self.assertEqual(self.switch()["slot"], "b")
        self.assertEqual(self.operation()["phase"], "completed")
        self.assertEqual(self.mutations(), [])

    def test_operation_guards_and_commit_idempotency(self):
        with self.assertRaisesRegex(MaintenanceBlocked, "Этот выпуск уже активен"):
            self.switch("release-1")
        self.write_operation("switched", "release-3")
        with self.assertRaisesRegex(MaintenanceBlocked, "Незавершённая live-операция другого выпуска"):
            self.switch()
        self.write_operation("committing", from_slot="b", to_slot="a")
        with self.assertRaisesRegex(MaintenanceBlocked, "Незавершённая live-операция другого выпуска"):
            self.switch()
        self.write_operation("unknown")
        with self.assertRaisesRegex(MaintenanceBlocked, "Незавершённая live-операция другого выпуска"):
            self.switch()
        self.activate_b()
        self.write_operation("prepare")
        with self.assertRaisesRegex(MaintenanceBlocked, "Параллельный live-деплой уже запущен"):
            self.switch()
        self.assertEqual(self.mutations(), [])
        self.actions.clear()
        self.write_state({**self.state, "slot": "b", "release_id": "release-2", "images": self.new_images,
                          "draining": {"slot": "a", "release_id": "release-1", "images": self.images}})
        self.write_operation("committing", sessions=[self.S1])
        self.active_ids = [self.S1]
        self.assertEqual((self.switch()["slot"], self.operation()["phase"]), ("b", "completed"))
        self.assertEqual(self.mutations(), [])

    def test_malformed_session_queries_are_rejected(self):
        bad = subprocess.CompletedProcess((), 0, stdout=b"not-a-uuid\n")
        with patch.object(self.server, "run", return_value=bad), self.assertRaisesRegex(
            MaintenanceBlocked, "Не удалось получить список активных сессий"
        ):
            self.server._active_session_ids()
        with patch.object(self.server, "run", return_value=subprocess.CompletedProcess(
            (), 0, stdout=b"broken\n"
        )), self.assertRaisesRegex(MaintenanceBlocked, "Не удалось проверить сохранность сессий"):
            self.server._session_statuses({self.S1})

    def test_slot_ready_accepts_stdout_and_requires_ready_body(self):
        def ok_with_output(*args, **kwargs):
            self.actions.append(args)
            if args[:2] == ("ps", "-q"):
                stdout = f"cid-{args[2]}".encode()
            elif args[:3] == ("exec", "-T", "backend-http-b") and "printenv" in args:
                stdout = b"release-2\n"
            else:
                stdout = b'{"status":"ok"}\n'
            return subprocess.CompletedProcess(args, 0, stdout=stdout)

        with patch.object(self.server, "run", side_effect=ok_with_output):
            self.server._slot_ready("b", "release-2")
        readiness = next(a for a in self.actions if a[:4] == ("exec", "-T", "backend-http-b", "python"))
        self.assertIn("assert d.get('status')=='ready'", readiness[-1])

        def not_ready(*args, **kwargs):
            response = self.switch_run(*args, **kwargs)
            if args[:4] == ("exec", "-T", "backend-http-b", "python"):
                raise subprocess.CalledProcessError(1, args, output=b'{"status":"not_ready"}')
            return response

        with patch.object(self.server, "run", side_effect=not_ready):
            with self.assertRaisesRegex(MaintenanceBlocked, "Новый слот не прошёл проверку готовности"):
                self.switch()
        self.assertEqual(self.actions[-1],
                         ("stop", "--timeout", "30", *self.server._slot_services("b", SLOT_WEB)))
        self.assertEqual(self.operation()["phase"], "failed_ready")
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes())["slot"], "a")

    def test_proxy_switch_failure_rolls_back_routes_without_stopping_target_web(self):
        self.proxy_error = "steam_slots/slot-a weight 0"
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch()
        sets = [c for c in self.proxy_commands if c.startswith("set server")]
        self.assertEqual(sets[:8], self.weights("b"))
        self.assertEqual(sets[8:16], self.weights("a"))
        self.assertEqual(self.proxy_weights["http_slots", "slot-a"], 100)
        self.assertNotIn(
            ("exec", "-T", "--user", "root", "edge-proxy", "sh", "-c", "printf '%s' 'b' > /etc/haproxy/live/active"),
            self.actions,
        )
        self.assertEqual([a for a in self.actions if a[0] == "start"],
                         [("start", *self.server._slot_services("a", SLOT_BACKGROUND))])
        self.assertEqual([a for a in self.actions if a[0] == "stop"][-1],
                         ("stop", "--timeout", "30", *self.server._slot_services("b", SLOT_BACKGROUND)))
        self.assertFalse(any("backend-http-b" in a for a in self.actions if a[0] == "stop"))
        self.assertEqual(self.operation()["phase"], "rolled_back")
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes())["slot"], "a")

    def test_partial_proxy_switch_and_failed_restore_keep_rolling_back_for_retry(self):
        original = self.server.proxy_control
        restoring = {"active": False}

        def control(command):
            if command == "set server http_slots/slot-b weight 100":
                return "No such server"
            response = original(command)
            if command == "show stat" and restoring["active"]:
                restoring["active"] = False
                return response.replace("slot-a,0,UP,100", "slot-a,0,DOWN,100")
            if command.startswith("set server") and "slot-a weight 100" in command:
                restoring["active"] = True
            return response

        with patch.object(self.server, "proxy_control", side_effect=control):
            with self.assertRaisesRegex(MaintenanceBlocked, "Маршруты live-прокси не подтверждены"):
                self.switch()
        self.assertEqual(self.operation()["phase"], "rolling_back")
        self.assertFalse(any(a[0] == "stop" for a in self.actions))
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), self.state)
        self.actions.clear()
        self.proxy_commands.clear()
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch()
        sets = [c for c in self.proxy_commands if c.startswith("set server")]
        self.assertEqual(sets[-8:], self.weights("a"))
        self.assertFalse(any("backend-http-b" in a for a in self.actions if a[0] == "stop"))
        self.assertEqual([a for a in self.actions if a[0] == "start"],
                         [("start", *self.server._slot_services("a", SLOT_BACKGROUND))])
        self.assertEqual([a for a in self.actions if a[0] == "stop"][-1],
                         ("stop", "--timeout", "30", *self.server._slot_services("b", SLOT_BACKGROUND)))
        self.assertEqual(self.operation()["phase"], "rolled_back")
        state = json.loads(self.server._live_state_path.read_bytes())
        self.assertEqual((state["slot"], state["release_id"]), ("a", "release-1"))
        self.assertEqual(state["draining"],
                         {"slot": "b", "release_id": "release-2", "images": self.new_images})
        self.assertNotIn("smoke", [a[0] for a in self.actions])

    def test_incomplete_background_startup_rolls_back(self):
        self.missing_background = "scheduler-b"
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch()
        sets = [c for c in self.proxy_commands if c.startswith("set server")]
        self.assertEqual(sets[:8], self.weights("b"))
        self.assertEqual(sets[8:16], self.weights("a"))
        self.assertEqual([a for a in self.actions if a[0] == "start"],
                         [("start", *self.server._slot_services("a", SLOT_BACKGROUND))])
        self.assertEqual([a for a in self.actions if a[0] == "stop"][-1],
                         ("stop", "--timeout", "30", *self.server._slot_services("b", SLOT_BACKGROUND)))
        state = json.loads(self.server._live_state_path.read_bytes())
        self.assertEqual((state["slot"], state["release_id"]), ("a", "release-1"))
        self.assertEqual(state["draining"],
                         {"slot": "b", "release_id": "release-2", "images": self.new_images})
        self.assertEqual(self.operation()["phase"], "rolled_back")

    def test_resume_after_background_up_crash_completes(self):
        self.write_operation("old_background_stopped", from_images=self.images)
        self.running = sorted([*self.running, *self.server._slot_services("b", SLOT_BACKGROUND)])
        for backend in self.BACKENDS:
            self.proxy_weights[backend, "slot-b"] = 100
            self.proxy_weights[backend, "slot-a"] = 0
        state = self.switch()
        self.assertEqual((state["slot"], self.operation()["phase"]), ("b", "completed"))
        self.assertNotIn("pull", [a[0] for a in self.actions])
        self.assertEqual(state["draining"],
                         {"slot": "a", "release_id": "release-1", "images": self.images})

    def test_old_background_stopped_resume_without_old_web_or_images(self):
        self.write_operation("old_background_stopped", from_images=self.images, to_images=self.new_images)
        self.activate_b()
        self.running = sorted(set(self.running) - set(self.server._slot_services("a", SLOT_WEB)))
        state = self.switch("release-2", free=MIN_LIVE_FREE_BYTES - 1)
        self.assertEqual(state, {
            **self.state, "slot": "b", "release_id": "release-2", "images": self.new_images,
            "draining": {"slot": "a", "release_id": "release-1", "images": self.images},
        })
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), state)
        self.assertEqual(self.operation()["phase"], "completed")
        stage = json.loads((self.root / "live-stage.json").read_bytes())
        self.assertEqual((stage["slot"], stage["release_id"], stage["live"], stage["ready"]),
                         ("b", "release-2", True, True))
        self.assertEqual([a for a in self.actions if a[0] == "up"], [
            ("up", "-d", "--no-deps", "--pull", "never",
             *self.server._slot_services("b", SLOT_BACKGROUND)),
        ])
        self.assertEqual([c for c in self.proxy_commands if c.startswith("set server")], [])
        self.assertEqual([a[0] for a in self.actions if a[0] in {"pull", "backup", "stop", "down"}], [])
        self.assertFalse(any(a[:4] == ("exec", "-T", "backend-http-a", "printenv") for a in self.actions))
        self.assertFalse(any(a[:2] == ("ps", "-q") and a[2].endswith("-a") for a in self.actions))
        self.assertEqual([a for a in self.actions if a[0] == "smoke"], [("smoke",)])

    def test_old_background_stopped_resume_rolls_back_when_target_not_ready(self):
        self.write_operation("old_background_stopped", from_images=self.images, to_images=self.new_images)
        self.activate_b()
        self.proxy_down_backend = "grpc_slots"
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch("release-2")
        self.assertEqual([c for c in self.proxy_commands if c.startswith("set server")],
                         self.weights("a"))
        state = json.loads(self.server._live_state_path.read_bytes())
        self.assertEqual((state["slot"], state["release_id"]), ("a", "release-1"))
        self.assertEqual(state["draining"],
                         {"slot": "b", "release_id": "release-2", "images": self.new_images})
        self.assertEqual(self.operation()["phase"], "rolled_back")
        self.assertFalse((self.root / "live-stage.json").exists())
        self.assertEqual([a for a in self.actions if a[0] == "up"], [
            ("up", "-d", "--no-deps", "--pull", "never",
             *self.server._slot_services("b", SLOT_BACKGROUND)),
        ])
        self.assertEqual([a[0] for a in self.actions if a[0] in {"pull", "backup"}], [])

    def test_background_started_reentry_with_down_target_rolls_back(self):
        self.write_operation("background_started", from_images=self.images)
        self.running = sorted([*self.running, *self.server._slot_services("b", SLOT_BACKGROUND)])
        for backend in self.BACKENDS:
            self.proxy_weights[backend, "slot-b"] = 100
            self.proxy_weights[backend, "slot-a"] = 0
        self.proxy_down_backend = "grpc_slots"
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch()
        sets = [c for c in self.proxy_commands if c.startswith("set server")]
        self.assertEqual(sets, self.weights("a"))
        self.assertEqual([a for a in self.actions if a[0] == "start"],
                         [("start", *self.server._slot_services("a", SLOT_BACKGROUND))])
        self.assertFalse(any("backend-http-b" in a for a in self.actions if a[0] == "stop"))
        state = json.loads(self.server._live_state_path.read_bytes())
        self.assertEqual((state["slot"], state["release_id"]), ("a", "release-1"))
        self.assertEqual(state["draining"],
                         {"slot": "b", "release_id": "release-2", "images": self.new_images})
        self.assertEqual(self.operation()["phase"], "rolled_back")

    def test_committing_reentry_with_down_target_rolls_back_live(self):
        self.activate_b()
        self.proxy_down_backend = "grpc_slots"
        self.write_state({**self.state, "slot": "b", "release_id": "release-2",
                          "images": self.new_images,
                          "draining": {"slot": "a", "release_id": "release-1", "images": self.images}})
        self.write_operation("committing", sessions=[self.S1])
        self.active_ids = [self.S1]
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch()
        for backend in self.BACKENDS:
            self.assertEqual(self.proxy_weights[backend, "slot-a"], 100)
            self.assertEqual(self.proxy_weights[backend, "slot-b"], 0)
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), {
            **self.state,
            "slot": "a", "release_id": "release-1", "images": self.images,
            "draining": {"slot": "b", "release_id": "release-2", "images": self.new_images},
        })
        self.assertEqual(self.operation()["phase"], "rolled_back")
        self.assertFalse((self.root / "live-stage.json").exists())

    def test_committing_resume_with_stopped_old_web_completes(self):
        self.write_operation(
            "committing", from_images=self.images, to_images=self.new_images, sessions=[self.S1],
        )
        self.active_ids = [self.S1]
        self.activate_b()
        self.running = sorted(["edge-proxy", "postgres", "redis", *self.server._slot_services("b")])
        state = self.switch()
        self.assertEqual(state, {
            **self.state, "slot": "b", "release_id": "release-2", "images": self.new_images,
            "draining": {"slot": "a", "release_id": "release-1", "images": self.images},
        })
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), state)
        self.assertEqual(self.operation()["phase"], "completed")
        stage = json.loads((self.root / "live-stage.json").read_bytes())
        self.assertEqual((stage["slot"], stage["release_id"], stage["live"], stage["ready"]),
                         ("b", "release-2", True, True))
        self.assertEqual(self.mutations(), [])
        self.assertEqual([a for a in self.actions if a[0] == "smoke"], [("smoke",)])
        self.assertFalse(any(a[:4] == ("exec", "-T", "backend-http-a", "printenv") for a in self.actions))
        self.assertFalse(any(a[:2] == ("ps", "-q") and a[2].endswith("-a") for a in self.actions))

    def test_committing_resume_with_down_target_rolls_back(self):
        self.write_operation(
            "committing", from_images=self.images, to_images=self.new_images, sessions=[self.S1],
        )
        self.active_ids = [self.S1]
        self.activate_b()
        self.proxy_down_backend = "grpc_slots"
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch()
        self.assertEqual([c for c in self.proxy_commands if c.startswith("set server")],
                         self.weights("a"))
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), {
            **self.state, "slot": "a", "release_id": "release-1", "images": self.images,
            "draining": {"slot": "b", "release_id": "release-2", "images": self.new_images},
        })
        self.assertEqual(self.operation()["phase"], "rolled_back")
        self.assertFalse((self.root / "live-stage.json").exists())
        self.assertEqual([a[0] for a in self.actions if a[0] in {"pull", "up", "backup"}], [])

    def test_committing_rollback_with_down_old_slot_keeps_routes_and_resumes(self):
        self.write_operation(
            "committing", from_images=self.images, to_images=self.new_images, sessions=[self.S1],
        )
        self.active_ids = [self.S1]
        self.activate_b()
        original = self.server.proxy_control

        def old_down(command):
            response = original(command)
            if command == "show stat":
                response = "\n".join(
                    line.replace(",UP,", ",DOWN,") if ",slot-a," in line else line
                    for line in response.splitlines()
                ) + "\n"
            return response

        with patch.object(self.server, "proxy_control", side_effect=old_down):
            with self.assertRaisesRegex(MaintenanceBlocked, "Предыдущий слот не готов к откату"):
                self.switch(smoke=self.fail_smoke)
        self.assertEqual([c for c in self.proxy_commands if c.startswith("set server")], [])
        for backend in self.BACKENDS:
            self.assertEqual((self.proxy_weights[backend, "slot-a"], self.proxy_weights[backend, "slot-b"]),
                             (0, 100))
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), self.state)
        self.assertEqual(self.operation()["phase"], "rolling_back")
        self.assertEqual([a for a in self.actions if a[0] in {"stop", "start"}], [])
        self.actions.clear()

        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch()
        self.assertEqual([c for c in self.proxy_commands if c.startswith("set server")], self.weights("a"))
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), {
            **self.state,
            "slot": "a", "release_id": "release-1", "images": self.images,
            "draining": {"slot": "b", "release_id": "release-2", "images": self.new_images},
        })
        self.assertEqual(self.operation()["phase"], "rolled_back")
        self.assertNotIn("smoke", [a[0] for a in self.actions])

    def test_committing_resume_with_low_disk_completes_without_mutations(self):
        self.write_operation(
            "committing", from_images=self.images, to_images=self.new_images, sessions=[self.S1],
        )
        self.active_ids = [self.S1]
        self.activate_b()
        self.running = sorted(["edge-proxy", "postgres", "redis", *self.server._slot_services("b")])
        state = self.switch(free=MIN_LIVE_FREE_BYTES - 1)
        self.assertEqual(state, {
            **self.state, "slot": "b", "release_id": "release-2", "images": self.new_images,
            "draining": {"slot": "a", "release_id": "release-1", "images": self.images},
        })
        self.assertEqual(self.operation()["phase"], "completed")
        self.assertEqual(self.mutations(), [])
        stage = json.loads((self.root / "live-stage.json").read_bytes())
        self.assertEqual((stage["slot"], stage["release_id"], stage["live"], stage["ready"]),
                         ("b", "release-2", True, True))

    def test_background_started_resume_with_low_disk_completes_without_mutations(self):
        self.write_operation("background_started", from_images=self.images)
        self.running = sorted([*self.running, *self.server._slot_services("b", SLOT_BACKGROUND)])
        for backend in self.BACKENDS:
            self.proxy_weights[backend, "slot-b"] = 100
            self.proxy_weights[backend, "slot-a"] = 0
        state = self.switch(free=MIN_LIVE_FREE_BYTES - 1)
        self.assertEqual(state, {
            **self.state, "slot": "b", "release_id": "release-2", "images": self.new_images,
            "draining": {"slot": "a", "release_id": "release-1", "images": self.images},
        })
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), state)
        self.assertEqual(self.operation()["phase"], "completed")
        self.assertEqual(self.mutations(), [])
        stage = json.loads((self.root / "live-stage.json").read_bytes())
        self.assertEqual((stage["slot"], stage["release_id"], stage["live"], stage["ready"]),
                         ("b", "release-2", True, True))

    def test_committing_reentry_with_unlink_failure_restores_traffic_and_retries(self):
        self.activate_b()
        self.proxy_down_backend = "grpc_slots"
        self.write_state({**self.state, "slot": "b", "release_id": "release-2",
                          "images": self.new_images,
                          "draining": {"slot": "a", "release_id": "release-1", "images": self.images}})
        self.write_operation("committing", sessions=[self.S1])
        self.active_ids = [self.S1]
        stage = self.root / "live-stage.json"
        write_json(stage, {
            "release_id": "release-2", "images": self.new_images,
            "ready": True, "live": True, "slot": "b",
        })
        original_unlink = Path.unlink
        blocked = [True]

        def unlink_stage(path, *args, **kwargs):
            if blocked[0] and path == stage:
                raise PermissionError(13, "Permission denied", str(path))
            return original_unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", unlink_stage):
            with self.assertRaisesRegex(MaintenanceBlocked, "Не удалось аннулировать live-отчёт"):
                self.switch()
        for backend in self.BACKENDS:
            self.assertEqual(self.proxy_weights[backend, "slot-a"], 100)
            self.assertEqual(self.proxy_weights[backend, "slot-b"], 0)
        self.assertEqual([a for a in self.actions if a[0] == "start"],
                         [("start", *self.server._slot_services("a", SLOT_BACKGROUND))])
        self.assertEqual([a for a in self.actions if a[0] == "stop"][-1],
                         ("stop", "--timeout", "30", *self.server._slot_services("b", SLOT_BACKGROUND)))
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), {
            **self.state,
            "draining": {"slot": "b", "release_id": "release-2", "images": self.new_images},
        })
        self.assertEqual(self.operation()["phase"], "rolling_back")
        self.assertTrue(stage.exists())
        self.actions.clear()
        self.proxy_commands.clear()
        blocked[0] = False
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch("release-2", self.smoke)
        self.assertEqual(self.operation()["phase"], "rolled_back")
        self.assertFalse(stage.exists())
        for backend in self.BACKENDS:
            self.assertEqual(self.proxy_weights[backend, "slot-a"], 100)
            self.assertEqual(self.proxy_weights[backend, "slot-b"], 0)
        self.assertNotIn("smoke", [a[0] for a in self.actions])

    def test_committing_rollback_annuls_corrupt_live_stage(self):
        self.activate_b()
        self.proxy_down_backend = "grpc_slots"
        self.write_state({**self.state, "slot": "b", "release_id": "release-2",
                          "images": self.new_images,
                          "draining": {"slot": "a", "release_id": "release-1", "images": self.images}})
        self.write_operation("committing", sessions=[self.S1])
        self.active_ids = [self.S1]
        stage = self.root / "live-stage.json"
        stage.write_text("{")
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch()
        for backend in self.BACKENDS:
            self.assertEqual(self.proxy_weights[backend, "slot-a"], 100)
            self.assertEqual(self.proxy_weights[backend, "slot-b"], 0)
        self.assertEqual([a for a in self.actions if a[0] == "start"],
                         [("start", *self.server._slot_services("a", SLOT_BACKGROUND))])
        self.assertEqual([a for a in self.actions if a[0] == "stop"][-1],
                         ("stop", "--timeout", "30", *self.server._slot_services("b", SLOT_BACKGROUND)))
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), {
            **self.state,
            "slot": "a", "release_id": "release-1", "images": self.images,
            "draining": {"slot": "b", "release_id": "release-2", "images": self.new_images},
        })
        self.assertFalse(stage.exists())
        self.assertEqual(self.operation()["phase"], "rolled_back")

    def test_committing_rollback_keeps_other_release_live_stage(self):
        self.activate_b()
        self.proxy_down_backend = "grpc_slots"
        self.write_state({**self.state, "slot": "b", "release_id": "release-2",
                          "images": self.new_images,
                          "draining": {"slot": "a", "release_id": "release-1", "images": self.images}})
        self.write_operation("committing", sessions=[self.S1])
        self.active_ids = [self.S1]
        stage = self.root / "live-stage.json"
        foreign_stage = {"release_id": "release-1", "images": self.images,
                         "ready": True, "live": True, "slot": "a"}
        write_json(stage, foreign_stage)
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch()
        for backend in self.BACKENDS:
            self.assertEqual(self.proxy_weights[backend, "slot-a"], 100)
            self.assertEqual(self.proxy_weights[backend, "slot-b"], 0)
        self.assertEqual(json.loads(stage.read_bytes()), foreign_stage)
        self.assertEqual(self.operation()["phase"], "rolled_back")

    def test_committing_rollback_with_corrupt_stage_and_unlink_failure_retries(self):
        self.activate_b()
        self.proxy_down_backend = "grpc_slots"
        self.write_state({**self.state, "slot": "b", "release_id": "release-2",
                          "images": self.new_images,
                          "draining": {"slot": "a", "release_id": "release-1", "images": self.images}})
        self.write_operation("committing", sessions=[self.S1])
        self.active_ids = [self.S1]
        stage = self.root / "live-stage.json"
        stage.write_text("{")
        original_unlink = Path.unlink
        blocked = [True]

        def unlink_stage(path, *args, **kwargs):
            if blocked[0] and path == stage:
                raise PermissionError(13, "Permission denied", str(path))
            return original_unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", unlink_stage):
            with self.assertRaisesRegex(MaintenanceBlocked, "Не удалось аннулировать live-отчёт"):
                self.switch()
        for backend in self.BACKENDS:
            self.assertEqual(self.proxy_weights[backend, "slot-a"], 100)
            self.assertEqual(self.proxy_weights[backend, "slot-b"], 0)
        self.assertEqual([a for a in self.actions if a[0] == "start"],
                         [("start", *self.server._slot_services("a", SLOT_BACKGROUND))])
        self.assertEqual([a for a in self.actions if a[0] == "stop"][-1],
                         ("stop", "--timeout", "30", *self.server._slot_services("b", SLOT_BACKGROUND)))
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), {
            **self.state,
            "slot": "a", "release_id": "release-1", "images": self.images,
            "draining": {"slot": "b", "release_id": "release-2", "images": self.new_images},
        })
        self.assertEqual(self.operation()["phase"], "rolling_back")
        self.assertEqual(stage.read_text(), "{")
        self.actions.clear()
        self.proxy_commands.clear()
        blocked[0] = False
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch("release-2", self.smoke)
        self.assertEqual(self.operation()["phase"], "rolled_back")
        self.assertFalse(stage.exists())
        for backend in self.BACKENDS:
            self.assertEqual(self.proxy_weights[backend, "slot-a"], 100)
            self.assertEqual(self.proxy_weights[backend, "slot-b"], 0)
        self.assertNotIn("smoke", [a[0] for a in self.actions])

    def test_background_started_reentry_with_missing_worker_or_kafka_rolls_back(self):
        for failure in ("missing_background", "kafka"):
            with self.subTest(failure=failure):
                self.tearDown()
                self.setUp()
                self.write_operation("background_started", from_images=self.images)
                self.activate_b()
                if failure == "missing_background":
                    self.missing_background = "scheduler-b"
                    background_ready = [None]
                else:
                    self.kafka_ready = False
                    background_ready = [MaintenanceBlocked("Фоновые обработчики нового слота не готовы."), None]
                with (
                    patch.object(self.server, "_background_ready", side_effect=background_ready),
                    patch("server_deployment.BACKGROUND_READY_TIMEOUT_SECONDS", 0),
                    patch("server_deployment.time.sleep"),
                ):
                    with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
                        self.switch()
                self.assertEqual(self.operation()["phase"], "rolled_back")
                state = json.loads(self.server._live_state_path.read_bytes())
                self.assertEqual((state["slot"], state["release_id"]), ("a", "release-1"))
                self.assertEqual(state["draining"],
                                 {"slot": "b", "release_id": "release-2", "images": self.new_images})
                self.assertFalse((self.root / "live-stage.json").exists())
                self.assertIn("smoke", [a[0] for a in self.actions])

    def test_up_wait_failure_stops_target_web_without_switching_routes(self):
        original_run = self.server.run

        def fail_up(*args, **kwargs):
            if args[0] == "up" and "--wait" in args:
                raise subprocess.CalledProcessError(1, args)
            return original_run(*args, **kwargs)

        with patch.object(self.server, "run", side_effect=fail_up):
            with self.assertRaisesRegex(MaintenanceBlocked, "Новый слот не прошёл проверку готовности"):
                self.switch()
        self.assertEqual(self.actions[-1],
                         ("stop", "--timeout", "30", *self.server._slot_services("b", SLOT_WEB)))
        self.assertEqual(self.proxy_commands, [])
        self.assertEqual(self.operation()["phase"], "failed_ready")
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), self.state)
        self.assertFalse((self.root / "live-stage.json").exists())
        self.assertNotIn("smoke", [a[0] for a in self.actions])

    def test_live_migration_marker_allows_switch_with_live_stage_report(self):
        (self.root / "live-migration-started.json").write_text("{}")
        write_json(self.root / "live-stage.json", {
            "release_id": "release-1", "images": self.images,
            "ready": True, "live": True, "slot": "a",
        })
        state = self.switch()
        self.assertEqual((state["slot"], self.operation()["phase"]), ("b", "completed"))

    def test_incomplete_normal_stage_report_in_other_job_blocks_all_modes(self):
        good = {
            "ready": True,
            "backup_restore_verified": True,
            "images": self.images,
        }
        cases = [
            ("corrupt", b"not json"),
            ("not ready", {**good, "ready": False}),
            ("backup not verified", {**good, "backup_restore_verified": False}),
            ("other images", {**good, "images": self.new_images}),
            ("no images", {"ready": True, "backup_restore_verified": True}),
        ]
        for label, report in cases:
            with self.subTest(label=label):
                self.tearDown()
                self.setUp()
                other = self.server.state_root / "earlier-job"
                other.mkdir(parents=True)
                write_json(other / "migration-started.json", {"images": self.images})
                (other / "server-stage.json").write_bytes(
                    report if isinstance(report, bytes) else json.dumps(report).encode()
                )
                checks = (
                    lambda: ensure_no_unfinished_migrations(self.server.state_root),
                    lambda: self.server._ensure_no_unfinished_migration(),
                    lambda: self.server.prepare_live("release-1", self.smoke),
                    self.switch,
                )
                with patch.dict(os.environ, {LIVE_FLAG: "1"}):
                    for check in checks:
                        with self.assertRaisesRegex(
                            MaintenanceBlocked, "Незавершённая миграция требует ручной проверки."
                        ):
                            check()
                self.assertEqual(self.mutations(), [])

    def test_earlier_job_live_migration_marker_blocks_and_live_stage_unblocks(self):
        for label, stage in (
            ("no stage", None),
            ("normal stage", ("server-stage.json", {"ready": True, "live": True, "slot": "a"})),
        ):
            with self.subTest(label=label):
                self.tearDown()
                self.setUp()
                earlier = self.server.state_root / "earlier-job"
                earlier.mkdir(parents=True)
                (earlier / "live-migration-started.json").write_text("{}")
                if stage:
                    write_json(earlier / stage[0], stage[1])
                calls = (
                    lambda: self.server.prepare_live("release-1", self.smoke),
                    self.switch,
                    lambda: self.server.finalize_prepared_live("release-1", self.smoke),
                )
                with patch.dict(os.environ, {LIVE_FLAG: "1"}):
                    for call in calls:
                        with self.assertRaisesRegex(MaintenanceBlocked, "Незавершённая миграция"):
                            call()
                self.assertEqual(self.mutations(), [])
        self.tearDown()
        self.setUp()
        earlier = self.server.state_root / "earlier-job"
        earlier.mkdir(parents=True)
        (earlier / "live-migration-started.json").write_text("{}")
        write_json(earlier / "live-stage.json", {"live": True, "ready": True, "slot": "a"})
        with patch.dict(os.environ, {LIVE_FLAG: "1"}):
            with self.assertRaisesRegex(MaintenanceBlocked, "Live-слот уже подготовлен"):
                self.server.prepare_live("release-1", self.smoke)
            with self.assertRaisesRegex(MaintenanceBlocked, "Этот выпуск уже активен"):
                self.switch("release-1")
            self.server.images, self.server.environment = self.images, dict(os.environ, **self.images)
            self.assertEqual(self.server.finalize_prepared_live("release-1", self.smoke), self.state)

    def test_finalize_prepared_live_writes_stage_without_mutations(self):
        self.server.images, self.server.environment = self.images, dict(os.environ, **self.images)
        with patch.dict(os.environ, {LIVE_FLAG: "1"}):
            state = self.server.finalize_prepared_live("release-1", self.smoke)
        self.assertEqual(state, self.state)
        self.assertEqual(self.mutations(), [])
        self.assertEqual(self.proxy_commands, ["show stat"])
        self.assertIn(("smoke",), self.actions)
        self.assertEqual(json.loads((self.root / "live-stage.json").read_bytes()), {
            "release_id": "release-1", "images": self.images,
            "backup_restore_verified": True, "ready": True, "live": True, "slot": "a",
        })
        self.assertFalse((self.root / "migration-started.json").exists())
        self.assertFalse((self.root / "live-migration-started.json").exists())
        self.assertFalse(self.server._operation_path.exists())

    def test_finalize_prepared_live_rejects_unready_slot_or_bad_smoke(self):
        for failure in ("readiness", "smoke"):
            with self.subTest(failure=failure):
                self.tearDown()
                self.setUp()
                self.server.images, self.server.environment = self.images, dict(os.environ, **self.images)
                with patch.dict(os.environ, {LIVE_FLAG: "1"}):
                    if failure == "readiness":
                        self.actual_release = "release-0"
                        with self.assertRaisesRegex(
                            MaintenanceBlocked, "Новый слот не прошёл проверку готовности"
                        ):
                            self.server.finalize_prepared_live("release-1", self.smoke)
                    else:
                        with self.assertRaisesRegex(RuntimeError, "smoke failed"):
                            self.server.finalize_prepared_live("release-1", self.fail_smoke)
                self.assertEqual(self.mutations(), [])
                self.assertFalse((self.root / "live-stage.json").exists())

    def test_finalize_prepared_live_allows_current_marker_but_blocks_others(self):
        self.server.images, self.server.environment = self.images, dict(os.environ, **self.images)
        marker = self.root / "live-migration-started.json"
        marker.write_text("{}")
        other = self.root / "other-job"
        other.mkdir()
        (other / "live-migration-started.json").write_text("{}")
        with patch.dict(os.environ, {LIVE_FLAG: "1"}):
            with self.assertRaisesRegex(MaintenanceBlocked, "Незавершённая миграция"):
                self.server.finalize_prepared_live("release-1", self.smoke)
            self.assertFalse((self.root / "live-stage.json").exists())
            (other / "live-migration-started.json").unlink()
            normal = self.root / "migration-started.json"
            normal.write_text("{}")
            with self.assertRaisesRegex(MaintenanceBlocked, "Незавершённая миграция"):
                self.server.finalize_prepared_live("release-1", self.smoke)
            normal.unlink()
            state = self.server.finalize_prepared_live("release-1", self.smoke)
            self.assertEqual(state, self.state)
            self.assertEqual(self.mutations(), [])
            self.assertEqual(json.loads((self.root / "live-stage.json").read_bytes())["slot"], "a")
            ensure_no_unfinished_migrations(self.root)

    def test_committed_rollback_resumes_from_new_state_and_annuls_target_stage(self):
        self.write_state({**self.state, "slot": "b", "release_id": "release-2",
                          "images": self.new_images,
                          "draining": {"slot": "a", "release_id": "release-1", "images": self.images}})
        self.write_operation("rolling_back", from_images=self.images, to_images=self.new_images)
        self.activate_b()
        write_json(self.root / "live-stage.json", {
            "release_id": "release-2", "images": self.new_images,
            "ready": True, "live": True, "slot": "b",
        })
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch("release-2")
        for backend in self.BACKENDS:
            self.assertEqual(self.proxy_weights[backend, "slot-a"], 100)
            self.assertEqual(self.proxy_weights[backend, "slot-b"], 0)
        state = json.loads(self.server._live_state_path.read_bytes())
        self.assertEqual((state["slot"], state["release_id"], state["images"]),
                         ("a", "release-1", self.images))
        self.assertEqual(state["draining"],
                         {"slot": "b", "release_id": "release-2", "images": self.new_images})
        self.assertIn(("stop", "--timeout", "30", *self.server._slot_services("b", SLOT_BACKGROUND)),
                      self.actions)
        self.assertIn(("start", *self.server._slot_services("a", SLOT_BACKGROUND)), self.actions)
        self.assertFalse((self.root / "live-stage.json").exists())
        self.assertEqual(self.operation()["phase"], "rolled_back")
        self.assertNotIn("smoke", [a[0] for a in self.actions])
        self.assertFalse(any(a[0] in {"pull", "backup", "up"} for a in self.actions))

    def test_committed_rollback_resumes_from_restored_state_idempotently(self):
        self.write_state({**self.state, "draining": {
            "slot": "b", "release_id": "release-2", "images": self.new_images,
        }})
        self.write_operation("rolling_back", from_images=self.images, to_images=self.new_images)
        self.running = sorted([*self.running, *self.server._slot_services("b", SLOT_BACKGROUND)])
        foreign_stage = {"release_id": "release-1", "ready": True, "live": True, "slot": "a"}
        write_json(self.root / "live-stage.json", foreign_stage)
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch("release-2")
        for backend in self.BACKENDS:
            self.assertEqual(self.proxy_weights[backend, "slot-a"], 100)
            self.assertEqual(self.proxy_weights[backend, "slot-b"], 0)
        self.assertIn(("stop", "--timeout", "30", *self.server._slot_services("b", SLOT_BACKGROUND)),
                      self.actions)
        self.assertIn(("start", *self.server._slot_services("a", SLOT_BACKGROUND)), self.actions)
        state = json.loads(self.server._live_state_path.read_bytes())
        self.assertEqual((state["slot"], state["release_id"], state["images"]),
                         ("a", "release-1", self.images))
        self.assertEqual(state["draining"],
                         {"slot": "b", "release_id": "release-2", "images": self.new_images})
        self.assertEqual(json.loads((self.root / "live-stage.json").read_bytes()), foreign_stage)
        self.assertEqual(self.operation()["phase"], "rolled_back")
        self.assertNotIn("smoke", [a[0] for a in self.actions])
        self.assertFalse(any(a[0] in {"pull", "backup", "up"} for a in self.actions))

    def test_resume_after_state_commit_does_not_overwrite_draining(self):
        draining = {"slot": "a", "release_id": "release-1", "images": self.images}
        self.write_state({**self.state, "slot": "b", "release_id": "release-2",
                          "images": self.new_images, "draining": draining})
        self.write_operation("committing", from_images=self.images)
        self.activate_b()
        state = self.switch("release-2")
        self.assertEqual((state["slot"], state["release_id"], state["draining"]),
                         ("b", "release-2", draining))
        self.assertEqual(self.operation()["phase"], "completed")
        self.assertEqual(json.loads((self.root / "live-stage.json").read_bytes())["slot"], "b")
        self.assertEqual(self.mutations(), [])

    def test_interrupted_rollback_resumes_without_forward_branch(self):
        original_run = self.server.run

        def interrupt_rollback(*args, **kwargs):
            phase = self.operation()["phase"] if self.server._operation_path.exists() else None
            if args[0] == "stop" and phase == "rolling_back":
                raise KeyboardInterrupt
            return original_run(*args, **kwargs)

        with patch.object(self.server, "run", side_effect=interrupt_rollback):
            with self.assertRaises(KeyboardInterrupt):
                self.switch(smoke=self.fail_smoke)
        self.assertEqual(self.operation()["phase"], "rolling_back")
        self.assertEqual(self.proxy_weights["http_slots", "slot-a"], 100)
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes())["slot"], "a")
        self.actions.clear()
        self.proxy_commands.clear()
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch()
        sets = [c for c in self.proxy_commands if c.startswith("set server")]
        self.assertEqual(sets[-8:], self.weights("a"))
        self.assertIn("show stat", self.proxy_commands)
        self.assertIn(("stop", "--timeout", "30", *self.server._slot_services("b", SLOT_BACKGROUND)),
                      self.actions)
        self.assertIn(("start", *self.server._slot_services("a", SLOT_BACKGROUND)), self.actions)
        self.assertEqual(self.operation()["phase"], "rolled_back")
        self.assertNotIn("smoke", [a[0] for a in self.actions])
        self.assertFalse(any(a[0] in {"pull", "backup", "up"} for a in self.actions))
        self.assertFalse((self.root / "live-stage.json").exists())
        state = json.loads(self.server._live_state_path.read_bytes())
        self.assertEqual((state["slot"], state["release_id"]), ("a", "release-1"))
        self.assertEqual(state["draining"],
                         {"slot": "b", "release_id": "release-2", "images": self.new_images})

    def test_switching_interruption_rolls_back_without_stopping_target_web(self):
        original_switch = self.server.proxy_switch

        def interrupt_after_weights(slot):
            original_switch(slot)
            self.proxy_down_backend = "http_slots"
            raise KeyboardInterrupt

        with patch.object(self.server, "proxy_switch", side_effect=interrupt_after_weights):
            with self.assertRaises(KeyboardInterrupt):
                self.switch()
        self.assertEqual(self.operation()["phase"], "switching")
        stats = self.server.proxy_control("show stat")
        self.assertIn("http_slots,slot-a,0,UP,0", stats)
        self.assertIn("http_slots,slot-b,0,DOWN,100", stats)
        self.assertIn("grpc_slots,slot-b,0,UP,100", stats)
        self.assertEqual(
            set(self.running),
            {"edge-proxy", "postgres", "redis"}
            | set(self.server._slot_services("a"))
            | set(self.server._slot_services("b", SLOT_WEB)),
        )
        self.assertNotIn("smoke", [a[0] for a in self.actions])
        self.actions.clear()
        self.proxy_commands.clear()
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch()
        for backend in self.BACKENDS:
            self.assertEqual(self.proxy_weights[backend, "slot-a"], 100)
            self.assertEqual(self.proxy_weights[backend, "slot-b"], 0)
        self.assertEqual(self.proxy_commands[0], "show stat")
        self.assertFalse(any("backend-http-b" in a for a in self.actions if a[0] == "stop"))
        self.assertIn(("start", *self.server._slot_services("a", SLOT_BACKGROUND)), self.actions)
        self.assertNotIn("smoke", [a[0] for a in self.actions])
        self.assertFalse((self.root / "live-stage.json").exists())
        state = json.loads(self.server._live_state_path.read_bytes())
        self.assertEqual((state["slot"], state["release_id"]), ("a", "release-1"))
        self.assertEqual(state["draining"],
                         {"slot": "b", "release_id": "release-2", "images": self.new_images})
        self.assertEqual(self.operation()["phase"], "rolled_back")

    def test_down_target_backend_blocks_before_weight_changes(self):
        self.proxy_down_backend = "grpc_slots"
        with self.assertRaisesRegex(MaintenanceBlocked, "Маршруты live-прокси не подтверждены"):
            self.switch()
        self.assertEqual(self.proxy_commands, ["show stat"])
        self.assertEqual(self.actions[-1],
                         ("stop", "--timeout", "30", *self.server._slot_services("b", SLOT_WEB)))
        self.assertEqual(self.operation()["phase"], "failed_ready")
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), self.state)
        self.assertNotIn("smoke", [a[0] for a in self.actions])
        self.assertFalse((self.root / "live-stage.json").exists())

    def test_rollback_waits_for_old_background_handlers_before_state_restore(self):
        self.missing_background = "v2-client-facts-a"
        with self.assertRaisesRegex(MaintenanceBlocked, "Обработчики предыдущего слота не готовы"):
            self.switch(smoke=self.fail_smoke)
        self.assertEqual(self.operation()["phase"], "rolling_back")
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), self.state)
        self.assertEqual(self.proxy_weights["http_slots", "slot-a"], 100)
        self.assertEqual([a for a in self.actions if a[0] == "start"],
                         [("start", *self.server._slot_services("a", SLOT_BACKGROUND))])
        self.missing_background = None
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch()
        self.assertEqual(self.operation()["phase"], "rolled_back")
        state = json.loads(self.server._live_state_path.read_bytes())
        self.assertEqual((state["slot"], state["release_id"]), ("a", "release-1"))
        self.assertEqual(state["draining"],
                         {"slot": "b", "release_id": "release-2", "images": self.new_images})

    def test_rollback_waits_for_old_kafka_groups_before_state_restore(self):
        self.kafka_ready = False
        with (
            patch("server_deployment.BACKGROUND_READY_TIMEOUT_SECONDS", 0),
            patch("server_deployment.time.sleep"),
        ):
            with self.assertRaisesRegex(MaintenanceBlocked, "Обработчики предыдущего слота не готовы"):
                self.switch(smoke=self.fail_smoke)
        self.assertEqual(self.operation()["phase"], "rolling_back")
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), self.state)
        self.assertEqual(self.proxy_weights["http_slots", "slot-a"], 100)
        self.kafka_ready = True
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch()
        self.assertEqual(self.operation()["phase"], "rolled_back")
        state = json.loads(self.server._live_state_path.read_bytes())
        self.assertEqual((state["slot"], state["release_id"]), ("a", "release-1"))
        self.assertEqual(state["draining"],
                         {"slot": "b", "release_id": "release-2", "images": self.new_images})

    def test_rollback_rechecks_old_handlers_after_kafka_before_state_restore(self):
        self.write_state({**self.state, "slot": "b", "release_id": "release-2",
                          "images": self.new_images,
                          "draining": {"slot": "a", "release_id": "release-1", "images": self.images}})
        self.write_operation("rolling_back", from_images=self.images, to_images=self.new_images)
        self.activate_b()
        stage_report = {"release_id": "release-2", "images": self.new_images,
                        "ready": True, "live": True, "slot": "b"}
        write_json(self.root / "live-stage.json", stage_report)
        original_run = self.server.run
        started = [False]
        polls = [0]

        def drop_scheduler_after_start(*args, **kwargs):
            response = original_run(*args, **kwargs)
            if args[0] == "start":
                started[0] = True
            if started[0] and args[0] == "ps" and "--status" in args:
                polls[0] += 1
                if polls[0] == 2:
                    names = set(response.stdout.decode().split()) - {"scheduler-a"}
                    response.stdout = " ".join(sorted(names)).encode()
            return response

        with patch.object(self.server, "run", side_effect=drop_scheduler_after_start):
            with self.assertRaisesRegex(
                MaintenanceBlocked, "Обработчики предыдущего слота не готовы; повтор отката безопасен"
            ):
                self.switch("release-2")
        self.assertEqual(polls, [2])
        self.assertEqual(self.operation()["phase"], "rolling_back")
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), {
            **self.state, "slot": "b", "release_id": "release-2", "images": self.new_images,
            "draining": {"slot": "a", "release_id": "release-1", "images": self.images},
        })
        self.assertEqual(json.loads((self.root / "live-stage.json").read_bytes()), stage_report)
        self.assertEqual([c for c in self.proxy_commands if c.startswith("set server")],
                         self.weights("a"))
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch("release-2")
        self.assertEqual(self.operation()["phase"], "rolled_back")
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), {
            **self.state, "slot": "a", "release_id": "release-1", "images": self.images,
            "draining": {"slot": "b", "release_id": "release-2", "images": self.new_images},
        })
        self.assertFalse((self.root / "live-stage.json").exists())

    def test_verify_live_alive_rechecks_background_after_kafka_before_commit(self):
        self.write_operation("background_started")
        self.activate_b()
        stage_report = {"release_id": "release-2", "images": self.new_images,
                        "ready": True, "live": True, "slot": "b"}
        write_json(self.root / "live-stage.json", stage_report)
        original_run, original_ready = self.server.run, self.server._background_ready
        ps_calls, ready_calls, ps_at_ready = [0], [0], []
        kafka_done, dropped = [False], [False]

        def run_with_late_worker_loss(*args, **kwargs):
            response = original_run(*args, **kwargs)
            if args[0] == "ps" and "--status" in args:
                ps_calls[0] += 1
                if kafka_done[0] and not dropped[0]:
                    dropped[0] = True
                    names = set(response.stdout.decode().split()) - {"scheduler-b"}
                    response.stdout = " ".join(sorted(names)).encode()
            return response

        def ready(*args, **kwargs):
            if not dropped[0]:
                ready_calls[0] += 1
                ps_at_ready.append(ps_calls[0])
            original_ready(*args, **kwargs)
            kafka_done[0] = True

        with (
            patch.object(self.server, "run", side_effect=run_with_late_worker_loss),
            patch.object(self.server, "_background_ready", side_effect=ready),
        ):
            with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
                self.switch()
        # Two ps before Kafka: the update_live preflight and the first check in _verify_live_alive.
        self.assertEqual((dropped, ready_calls, ps_at_ready), ([True], [1], [2]))
        self.assertEqual(self.operation()["phase"], "rolled_back")
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), {
            **self.state,
            "slot": "a", "release_id": "release-1", "images": self.images,
            "draining": {"slot": "b", "release_id": "release-2", "images": self.new_images},
        })
        self.assertEqual([c for c in self.proxy_commands if c.startswith("set server")],
                         self.weights("a"))
        self.assertFalse((self.root / "live-stage.json").exists())

    def test_smoke_late_worker_loss_rolls_back_before_live_stage(self):
        self.write_operation("background_started")
        self.activate_b()
        stage_report = {"release_id": "release-2", "images": self.new_images,
                        "ready": True, "live": True, "slot": "b"}
        write_json(self.root / "live-stage.json", stage_report)

        def drop_b_during_smoke():
            self.smoke()
            self.running = sorted(set(self.running) - {"scheduler-b"})

        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch(smoke=drop_b_during_smoke)
        self.assertEqual(self.operation()["phase"], "rolled_back")
        state = json.loads(self.server._live_state_path.read_bytes())
        self.assertEqual((state["slot"], state["release_id"], state["images"]),
                         ("a", "release-1", self.images))
        self.assertEqual(state["draining"],
                         {"slot": "b", "release_id": "release-2", "images": self.new_images})
        self.assertEqual([c for c in self.proxy_commands if c.startswith("set server")],
                         self.weights("a"))
        self.assertFalse((self.root / "live-stage.json").exists())

    def test_committing_reentry_worker_loss_during_session_query_rolls_back(self):
        self.activate_b()
        self.write_state({**self.state, "slot": "b", "release_id": "release-2",
                          "images": self.new_images,
                          "draining": {"slot": "a", "release_id": "release-1", "images": self.images}})
        self.write_operation("committing", from_images=self.images, to_images=self.new_images,
                             sessions=[self.S1])
        self.active_ids = [self.S1]
        stage_report = {"release_id": "release-2", "images": self.new_images,
                        "ready": True, "live": True, "slot": "b"}
        write_json(self.root / "live-stage.json", stage_report)
        original_active = self.server._active_session_ids

        def drop_b_during_sessions(*args, **kwargs):
            self.running = sorted(set(self.running) - {"scheduler-b"})
            return original_active(*args, **kwargs)

        with patch.object(self.server, "_active_session_ids", side_effect=drop_b_during_sessions):
            with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
                self.switch()
        self.assertEqual(self.operation()["phase"], "rolled_back")
        state = json.loads(self.server._live_state_path.read_bytes())
        self.assertEqual((state["slot"], state["release_id"], state["images"]),
                         ("a", "release-1", self.images))
        self.assertEqual(state["draining"],
                         {"slot": "b", "release_id": "release-2", "images": self.new_images})
        self.assertEqual([c for c in self.proxy_commands if c.startswith("set server")],
                         self.weights("a"))
        self.assertFalse((self.root / "live-stage.json").exists())

    def test_rollback_verifies_original_release_and_images_before_switch(self):
        for mismatch in ("release", "image"):
            with self.subTest(mismatch=mismatch):
                self.tearDown()
                self.setUp()
                self.write_operation("background_started")
                self.activate_b()
                self.proxy_down_backend = "grpc_slots"
                stage_report = {"release_id": "release-2", "images": self.new_images,
                                "ready": True, "live": True, "slot": "b"}
                write_json(self.root / "live-stage.json", stage_report)
                if mismatch == "release":
                    self.actual_release = "release-0"
                else:
                    self.slot_images["a"] = self.new_images
                with self.assertRaisesRegex(
                    MaintenanceBlocked,
                    "Исходный слот не соответствует ожидаемому релизу; откат не переключил маршруты",
                ):
                    self.switch()
                self.assertEqual(self.operation()["phase"], "rolling_back")
                self.assertEqual([c for c in self.proxy_commands if c.startswith("set server")], [])
                self.assertEqual((self.proxy_weights["http_slots", "slot-a"],
                                  self.proxy_weights["http_slots", "slot-b"]), (0, 100))
                self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), self.state)
                self.assertEqual(json.loads((self.root / "live-stage.json").read_bytes()), stage_report)
                self.assertEqual([a[0] for a in self.actions if a[0] in {"start", "stop"}], [])
                self.actual_release = "release-1"
                self.slot_images["a"] = self.images
                with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
                    self.switch()
                self.assertEqual(self.operation()["phase"], "rolled_back")
                self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), {
                    **self.state,
                    "slot": "a", "release_id": "release-1", "images": self.images,
                    "draining": {"slot": "b", "release_id": "release-2", "images": self.new_images},
                })
                self.assertFalse((self.root / "live-stage.json").exists())

    def test_rollback_verifies_routes_after_kafka_before_state_restore(self):
        self.write_operation("rolling_back")
        self.write_state({**self.state, "slot": "b", "release_id": "release-2",
                          "images": self.new_images,
                          "draining": {"slot": "a", "release_id": "release-1", "images": self.images}})
        self.activate_b()
        stage_report = {"release_id": "release-2", "images": self.new_images,
                        "ready": True, "live": True, "slot": "b"}
        write_json(self.root / "live-stage.json", stage_report)
        original_control, original_run = self.server.proxy_control, self.server.run
        kafka_down = [False]

        def control(command):
            response = original_control(command)
            if command == "show stat" and kafka_down[0]:
                response = "\n".join(
                    line.replace("grpc_slots,slot-a,0,UP,", "grpc_slots,slot-a,0,DOWN,")
                    for line in response.splitlines()
                ) + "\n"
            return response

        def run_flip(*args, **kwargs):
            response = original_run(*args, **kwargs)
            if args[:3] == ("exec", "-T", "kafka"):
                kafka_down[0] = True
            return response

        with (
            patch.object(self.server, "proxy_control", side_effect=control),
            patch.object(self.server, "run", side_effect=run_flip),
        ):
            with self.assertRaisesRegex(MaintenanceBlocked, "Маршруты предыдущего слота не подтверждены"):
                self.switch("release-2")
        self.assertEqual(self.operation()["phase"], "rolling_back")
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), {
            **self.state, "slot": "b", "release_id": "release-2", "images": self.new_images,
            "draining": {"slot": "a", "release_id": "release-1", "images": self.images},
        })
        self.assertEqual(json.loads((self.root / "live-stage.json").read_bytes()), stage_report)
        self.assertEqual([c for c in self.proxy_commands if c.startswith("set server")],
                         self.weights("a"))
        with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
            self.switch("release-2")
        self.assertEqual(self.operation()["phase"], "rolled_back")
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), {
            **self.state,
            "slot": "a", "release_id": "release-1", "images": self.images,
            "draining": {"slot": "b", "release_id": "release-2", "images": self.new_images},
        })
        self.assertFalse((self.root / "live-stage.json").exists())

    def test_unready_consumer_group_rolls_back(self):
        unready = MaintenanceBlocked("Фоновые обработчики нового слота не готовы.")
        with (
            patch.object(self.server, "_background_ready", side_effect=[unready, None]),
            patch("server_deployment.BACKGROUND_READY_TIMEOUT_SECONDS", 0),
            patch("server_deployment.time.sleep") as sleep,
        ):
            with self.assertRaisesRegex(MaintenanceBlocked, "После переключения произошёл сбой"):
                self.switch()
        sleep.assert_not_called()
        sets = [c for c in self.proxy_commands if c.startswith("set server")]
        self.assertEqual(sets[:8], self.weights("b"))
        self.assertEqual(sets[8:16], self.weights("a"))
        self.assertEqual([a for a in self.actions if a[0] == "start"],
                         [("start", *self.server._slot_services("a", SLOT_BACKGROUND))])
        self.assertEqual([a for a in self.actions if a[0] == "stop"][-1],
                         ("stop", "--timeout", "30", *self.server._slot_services("b", SLOT_BACKGROUND)))
        state = json.loads(self.server._live_state_path.read_bytes())
        self.assertEqual((state["slot"], state["release_id"]), ("a", "release-1"))
        self.assertEqual(state["draining"],
                         {"slot": "b", "release_id": "release-2", "images": self.new_images})
        self.assertEqual(self.operation()["phase"], "rolled_back")

    def test_background_readiness_polls_until_consumer_groups_join(self):
        original_run = self.server.run
        unready = [1]

        def one_group_unready_once(*args, **kwargs):
            response = original_run(*args, **kwargs)
            if (
                args[:3] == ("exec", "-T", "kafka")
                and args[-1] == "confirmed_analytics"
                and unready[0]
            ):
                unready[0] -= 1
                response.stdout = b"GROUP           TOPIC\nconfirmed_analytics has no active members\n"
            return response

        with (
            patch.object(self.server, "run", side_effect=one_group_unready_once),
            patch("server_deployment.BACKGROUND_READY_TIMEOUT_SECONDS", 3),
            patch("server_deployment.time.sleep") as sleep,
        ):
            state = self.switch()
        self.assertEqual((state["slot"], self.operation()["phase"]), ("b", "completed"))
        self.assertEqual(sleep.call_count, 1)
        self.assertFalse(any(a[0] == "start" for a in self.actions))

    def test_background_ready_checks_both_groups_stderr_and_command_errors(self):
        self.assertTrue(self.server._background_ready_once(1))
        with patch("server_deployment.BACKGROUND_READY_TIMEOUT_SECONDS", 1):
            self.server._background_ready()
        for response in (
            subprocess.CompletedProcess((), 0, stdout=b"client_session_facts\nconfirmed_analytics\n",
                                        stderr=b"has no active members"),
            subprocess.CompletedProcess((), 1, stdout=b"", stderr=b"broker down"),
        ):
            with self.subTest(response=response):
                with patch.object(self.server, "run", return_value=response):
                    self.assertFalse(self.server._background_ready_once(1))
        with patch.object(self.server, "run",
                          side_effect=subprocess.CalledProcessError(1, "kafka-consumer-groups.sh")):
            self.assertFalse(self.server._background_ready_once(1))
        with patch.object(self.server, "run", return_value=subprocess.CompletedProcess((), 0, stdout=b"")):
            with patch("server_deployment.BACKGROUND_READY_TIMEOUT_SECONDS", 0):
                with self.assertRaisesRegex(MaintenanceBlocked, "Фоновые обработчики"):
                    self.server._background_ready()

    def test_kafka_readiness_timeout_respects_remaining_budget(self):
        clock = [1000.0]
        timeouts = []

        def hang(*args, **kwargs):
            timeout = kwargs["timeout"]
            timeouts.append(timeout)
            clock[0] += timeout
            raise subprocess.TimeoutExpired(args, timeout)

        with (
            patch("server_deployment.BACKGROUND_READY_TIMEOUT_SECONDS", 30),
            patch("server_deployment.time.monotonic", side_effect=lambda: clock[0]),
            patch("server_deployment.time.sleep") as sleep,
            patch.object(self.server, "run", side_effect=hang),
        ):
            with self.assertRaisesRegex(MaintenanceBlocked, "Фоновые обработчики нового слота не готовы"):
                self.server._background_ready()
        self.assertEqual(timeouts, [30])
        self.assertLessEqual(timeouts[0], 30)
        self.assertNotEqual(timeouts[0], 900)
        sleep.assert_not_called()

    def test_effective_config_change_blocks_before_mutations(self):
        self.config["services"]["backend-http-a"]["environment"] = {"MODE": "other"}
        with self.assertRaisesRegex(MaintenanceBlocked, "Эффективная конфигурация Compose изменилась"):
            self.switch()
        self.assertEqual(self.mutations(), [])

    def test_compose_network_and_volume_changes_block_before_mutations(self):
        cases = [
            ("network", lambda: self.config["networks"]["live-admin"]["ipam"]["config"][0]
             .update(subnet="10.99.0.0/24")),
            ("volume", lambda: self.config["volumes"].update(data={})),
        ]
        for label, change in cases:
            with self.subTest(label=label):
                self.tearDown()
                self.setUp()
                change()
                with self.assertRaisesRegex(MaintenanceBlocked,
                                            "Эффективная конфигурация Compose изменилась"):
                    self.switch()
                self.assertEqual(self.mutations(), [])

    def test_active_slot_image_mismatch_blocks_before_mutations(self):
        self.bad_image_role = "backend-grpc"
        with self.assertRaisesRegex(MaintenanceBlocked, "Образы работающего слота не совпадают"):
            self.switch()
        self.assertEqual(self.mutations(), [])

    def test_target_slot_image_mismatch_fails_readiness(self):
        def bad_target_image(container_id):
            image = self.inspect_image(container_id)
            return image.replace("sha256:", "sha256:0") if container_id == "cid-backend-grpc-b" else image

        with patch.object(self.server, "docker_inspect_image", side_effect=bad_target_image):
            with self.assertRaisesRegex(MaintenanceBlocked, "Новый слот не прошёл проверку готовности"):
                self.switch()
        self.assertEqual(self.actions[-1],
                         ("stop", "--timeout", "30", *self.server._slot_services("b", SLOT_WEB)))
        self.assertEqual(self.operation()["phase"], "failed_ready")
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes())["slot"], "a")


class MaintenanceLiveTests(LiveFixture):
    def setUp(self):
        super().setUp()
        self.previous_images = self.images
        self.images = {
            key: value.replace("sha256:", "sha256:1") for key, value in self.previous_images.items()
        }
        self.server.images = self.images
        self.server.environment = dict(os.environ, **self.images)
        inverse = {value: key for key, value in self.previous_images.items()}
        for item in self.config["services"].values():
            if item.get("image") in inverse:
                item["image"] = self.images[inverse[item["image"]]]
        self.slot_images = {"a": self.images, "b": self.images}
        self.previous_state = {
            "schemaVersion": 1,
            "slot": "b",
            "release_id": "old-release",
            "images": self.previous_images,
            "env_sha256": hashlib.sha256(b"SECRET=value\n").hexdigest(),
            "config_sha256": self.server._config_sha256(self.config),
            "infra_images": {
                "edge-proxy": "haproxy:3", "postgres": "postgres:16", "redis": "redis:7",
            },
            "topics": ["v2.server.outbox", "v2.client.facts"],
            "db_revision": "20261227_120000_head",
            "draining": None,
        }
        self.compat = {
            "backendProtocol": 3,
            "databaseRevision": "20261229_010700_head",
            "v2Topics": ["v2.server.outbox", "v2.client.facts", "v2.new.topic"],
        }
        self.server._live_state_path.parent.mkdir(parents=True, exist_ok=True)
        write_json(self.server._live_state_path, self.previous_state)
        self.server._live_backups.mkdir(parents=True, exist_ok=True)
        (self.server._live_backups / "old.dump").write_bytes(b"old")
        self.running = sorted(
            {"edge-proxy", "postgres", "redis"}
            | set(self.server._slot_services("a"))
            | set(self.server._slot_services("b"))
        )

    def compose_run(self, *args, **kwargs):
        result = super().compose_run(*args, **kwargs)
        if args[:4] == ("exec", "-T", "backend-http-a", "printenv"):
            return subprocess.CompletedProcess(args, 0, stdout=b"release-2\n")
        return result

    def maintain(self, counts=None, free=MIN_LIVE_FREE_BYTES + 1):
        if counts is not None:
            self.idle_counts = iter(counts)
        with (
            patch.dict(os.environ, {LIVE_FLAG: "1"}),
            patch("server_deployment.compute_compatibility", return_value=self.compat),
            patch("server_deployment.shutil.disk_usage", return_value=SimpleNamespace(free=free)),
        ):
            return self.server.maintenance_live("release-2", self.smoke)

    def test_happy_path_orders_checks_backups_migration_up_and_writes_state(self):
        state = self.maintain()
        self.assertEqual(
            [action[0] for action in self.actions],
            [
                "config", "exec", "ps", "stop", "exec", "backup", "backup", "run", "exec",
                "run", "run", "up", "exec", "ps", "ps", "ps", "ps", "exec", "exec", "exec",
                "exec", "exec", "exec", "smoke",
            ],
        )
        services = ("edge-proxy", *self.server._slot_services("a"), *self.server._slot_services("b"))
        self.assertEqual(self.actions[3], ("stop", "--timeout", "30", *services))
        self.assertEqual(self.actions[1][-1], "SELECT count(*) FROM gaming_sessions WHERE status = 'active'")
        self.assertEqual(self.actions[4][-1], "SELECT count(*) FROM gaming_sessions WHERE status = 'active'")
        self.assertEqual(self.backup_kwargs, [{"directory": self.server._live_backups}] * 2)
        self.assertEqual(
            self.actions[7], ("run", "--rm", "--no-deps", "backend-migrate")
        )
        self.assertIn("SELECT version_num FROM alembic_version", self.actions[8])
        self.assertEqual(self.actions[9], ("run", "--rm", "--no-deps", "steam-guest-init"))
        self.assertEqual(
            self.actions[10],
            ("run", "--rm", "--no-deps", "--user", "root", "--entrypoint", "sh", "edge-proxy",
             "-c", "printf '%s' 'a' > /etc/haproxy/live/active"),
        )
        self.assertEqual(
            list(self.actions[11][self.actions[11].index("edge-proxy") + 1 :]),
            [f"{role}-a" for role in SLOT_WEB + SLOT_BACKGROUND],
        )
        self.assertEqual(
            json.loads((self.root / "live-migration-started.json").read_bytes()),
            {"images": self.images, "live": True},
        )
        self.assertTrue(list(self.root.glob("live-backups-aborted-*")))
        self.assertEqual(
            state,
            {
                "schemaVersion": 1,
                "slot": "a",
                "release_id": "release-2",
                "images": self.images,
                "env_sha256": hashlib.sha256(b"SECRET=value\n").hexdigest(),
                "config_sha256": self.server._config_sha256(self.config),
                "infra_images": self.previous_state["infra_images"],
                "topics": self.compat["v2Topics"],
                "db_revision": self.compat["databaseRevision"],
                "draining": None,
            },
        )
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), state)
        self.assertEqual(
            json.loads((self.root / "live-stage.json").read_bytes()),
            {
                "release_id": "release-2", "images": self.images, "backup_restore_verified": True,
                "ready": True, "live": True, "slot": "a",
            },
        )
        self.assertEqual(
            json.loads(self.server._operation_path.read_bytes()),
            {
                "release_id": "release-2",
                "from_slot": "b",
                "from_release_id": "old-release",
                "from_images": self.previous_images,
                "to_slot": "a",
                "to_images": self.images,
                "phase": "completed",
                "sessions": None,
            },
        )

    def test_active_session_blocks_before_mutations(self):
        with self.assertRaisesRegex(MaintenanceBlocked, "активные сессии"):
            self.maintain(counts=[b"1\n"])
        self.assertEqual([action[0] for action in self.actions], ["config", "exec"])
        self.assertFalse((self.root / "live-migration-started.json").exists())
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), self.previous_state)

    def test_racing_session_restores_running_services_without_backups_or_marker(self):
        with self.assertRaisesRegex(MaintenanceBlocked, "активные сессии"):
            self.maintain(counts=[b"0\n", b"1\n"])
        self.assertEqual(
            self.actions[-1],
            ("start", "edge-proxy", *self.server._slot_services("a"), *self.server._slot_services("b")),
        )
        self.assertNotIn("backup", [action[0] for action in self.actions])
        self.assertFalse((self.root / "live-migration-started.json").exists())

    def test_error_before_marker_restores_running_services(self):
        with patch.object(self.server, "backup", side_effect=RuntimeError("backup failed")):
            with self.assertRaisesRegex(RuntimeError, "backup failed"):
                self.maintain()
        self.assertEqual(
            self.actions[-1],
            ("start", "edge-proxy", *self.server._slot_services("a"), *self.server._slot_services("b")),
        )
        self.assertFalse((self.root / "live-migration-started.json").exists())
        self.assertNotIn("backend-migrate", [arg for action in self.actions for arg in action])

    def test_error_after_marker_stops_new_services_and_blocks_retry(self):
        with patch.object(self, "smoke", side_effect=RuntimeError("smoke failed")):
            with self.assertRaisesRegex(RuntimeError, "smoke failed"):
                self.maintain()
        self.assertEqual(
            self.actions[-1],
            ("stop", "--timeout", "30", "edge-proxy", *self.server._slot_services("a")),
        )
        self.assertNotIn("start", [action[0] for action in self.actions])
        self.assertTrue((self.root / "live-migration-started.json").exists())
        self.assertEqual(json.loads(self.server._live_state_path.read_bytes()), self.previous_state)
        before = len(self.actions)
        with self.assertRaisesRegex(MaintenanceBlocked, "Незавершённая миграция"):
            self.maintain()
        self.assertEqual(self.actions[before:], [("config", "--format", "json")])
        self.assertEqual(
            json.loads((self.root / "live-migration-started.json").read_bytes()),
            {"images": self.images, "live": True},
        )

    def test_maintenance_accepts_changed_revision_topics_env_config_and_infra(self):
        self.server.env_file.write_bytes(b"SECRET=value\nEXTRA=2\n")
        self.config["services"]["redis"]["image"] = "redis:8"
        self.config["services"]["backend-http-a"]["environment"] = {"MODE": "other"}
        state = self.maintain()
        self.assertEqual(state["db_revision"], self.compat["databaseRevision"])
        self.assertEqual(state["topics"], self.compat["v2Topics"])
        self.assertEqual(state["env_sha256"], hashlib.sha256(b"SECRET=value\nEXTRA=2\n").hexdigest())
        self.assertEqual(state["config_sha256"], self.server._config_sha256(self.config))
        self.assertEqual(state["infra_images"]["redis"], "redis:8")
        self.assertNotEqual(state["db_revision"], self.previous_state["db_revision"])
        self.assertNotEqual(state["topics"], self.previous_state["topics"])
        self.assertNotEqual(state["env_sha256"], self.previous_state["env_sha256"])
        self.assertNotEqual(state["config_sha256"], self.previous_state["config_sha256"])
        self.assertNotEqual(state["infra_images"], self.previous_state["infra_images"])

    def test_invalid_live_state_blocks_before_mutations(self):
        write_json(self.server._live_state_path, {"schemaVersion": 1, "slot": "z"})
        with self.assertRaisesRegex(MaintenanceBlocked, "Некорректное состояние live-слота"):
            self.maintain()
        self.assertEqual([action[0] for action in self.actions], ["config"])


if __name__ == "__main__":
    unittest.main()
