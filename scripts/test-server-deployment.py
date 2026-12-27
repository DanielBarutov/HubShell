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
from server_deployment import (
    LIVE_FLAG,
    MIN_LIVE_FREE_BYTES,
    SLOT_BACKGROUND,
    SLOT_WEB,
    ComposeServer,
    MaintenanceBlocked,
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

    def test_without_barrier_no_compose_command_runs(self):
        self.value["phase"] = "polling"
        with self.assertRaises(ValueError):
            self.server.update(self.value, self.smoke)
        self.assertEqual(self.actions, [])


class LiveDeploymentTests(unittest.TestCase):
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
                }.get(role, "HUBSHELL_BACKEND_IMAGE")
                services[f"{role}-{slot}"] = {"image": self.images[key]}
        services["edge-proxy"] = {"image": "haproxy:3"}
        services["postgres"] = {"image": "postgres:16"}
        services["redis"] = {"image": "redis:7"}
        self.config = {"name": "hubshell", "services": services}
        self.running = sorted(
            name
            for name in services
            if name not in {"backend-migrate", "edge-proxy"} and "-a" not in name and "-b" not in name
        )
        self.server.run = self.compose_run
        self.server.backup = self.backup

    def tearDown(self):
        self.temporary.cleanup()

    def smoke(self):
        self.actions.append(("smoke",))

    def backup(self, *args):
        self.actions.append(("backup", *args))

    def compose_run(self, *args, **kwargs):
        self.actions.append(args)
        stdout = b""
        if args[0] == "config":
            stdout = json.dumps(self.config).encode()
        elif args[0] == "ps":
            stdout = " ".join(self.running).encode()
        elif args[:3] == ("exec", "-T", "postgres"):
            if args[-1].startswith("SELECT count(*)"):
                stdout = next(self.idle_counts)
            elif args[-1].startswith("SELECT version_num"):
                stdout = self.compat["databaseRevision"].encode() + b"\n"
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
        self.assertNotIn("up", [action[0] for action in self.actions])

    def test_successful_preparation_orders_checks_and_writes_live_state(self):
        state = self.prepare(counts=[b"0\n", b"0\n"])
        self.assertEqual(
            [action[0] for action in self.actions],
            [
                "config", "ps", "pull", "exec", "stop", "exec", "backup", "backup",
                "run", "exec", "run", "up", "exec", "exec", "exec", "exec", "exec", "smoke",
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
        self.assertEqual(
            self.actions[10],
            (
                "run", "--rm", "--no-deps", "--entrypoint", "sh", "edge-proxy",
                "-c", "printf '%s' 'a' > /etc/haproxy/live/active",
            ),
        )
        up = self.actions[11]
        self.assertEqual(up[0], "up")
        self.assertIn("--no-deps", up)
        self.assertEqual(
            list(up[up.index("edge-proxy") + 1 :]),
            [f"{role}-a" for role in SLOT_WEB + SLOT_BACKGROUND],
        )
        self.assertNotIn("down", [action[0] for action in self.actions])
        self.assertFalse(any(str(arg).endswith("-b") for action in self.actions for arg in action))
        checks = self.actions[12:17]
        self.assertEqual(
            [check[2] for check in checks],
            ["backend-http-a", "backend-http-a", "backend-grpc-a", "frontend-a", "steam-guest-server-a"],
        )
        self.assertEqual(checks[0][3:], ("printenv", "GAMECLUB_SERVER_RELEASE_ID"))
        self.assertEqual(
            state,
            {
                "schemaVersion": 1,
                "slot": "a",
                "release_id": "release-1",
                "images": self.images,
                "env_sha256": hashlib.sha256(b"SECRET=value\n").hexdigest(),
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
        stage = json.loads((self.root / "server-stage.json").read_bytes())
        self.assertTrue(stage["live"] and stage["ready"])
        self.assertEqual(stage["slot"], "a")
        self.assertTrue((self.root / "migration-started.json").exists())

    def test_low_disk_space_refuses_before_any_mutation(self):
        with self.assertRaisesRegex(MaintenanceBlocked, "Недостаточно свободного места"):
            self.prepare(counts=[b"0\n"], free=MIN_LIVE_FREE_BYTES - 1)
        self.assertEqual([action[0] for action in self.actions], ["config", "ps"])

    def test_proxy_switch_sets_weights_and_records_active_slot(self):
        commands = []
        self.server.proxy_control = commands.append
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
            ],
        )
        self.assertEqual(
            self.actions[-1],
            ("exec", "-T", "edge-proxy", "sh", "-c", "printf '%s' 'b' > /etc/haproxy/live/active"),
        )

    def test_proxy_active_sessions_parses_csv_and_rejects_broken_stats(self):
        with patch.dict(os.environ, {LIVE_FLAG: "1"}):
            self.server.proxy_control = lambda command: (
                "# pxname,svname,scur,status\n"
                "http_slots,slot-a,3,UP\n"
                "http_slots,slot-b,,UP\n"
                "frontend_slots,slot-a,2,UP\n"
                "grpc_slots,slot-b,4,UP\n"
                "steam_slots,slot-a,0,UP\n"
                "other,slot-a,99,UP\n"
            )
            self.assertEqual(self.server.proxy_active_sessions("a"), 5)
            self.server.proxy_control = lambda command: "# pxname,svname\nhttp_slots,slot-a\n"
            with self.assertRaisesRegex(MaintenanceBlocked, "проверить соединения"):
                self.server.proxy_active_sessions("a")


if __name__ == "__main__":
    unittest.main()
