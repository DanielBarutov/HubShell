"""Resumable CD job checks with fake backend/process boundaries and real state/report files."""

import copy
import datetime
import json
import os
import runpy
import subprocess
import sys
import tempfile
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock, patch

from client_update_cd import write_json
from server_deployment import LIVE_STAGE, ComposeServer, MaintenanceBlocked

runner = runpy.run_path(str(Path(__file__).with_name("deploy-release.py")))
run_delivery = runner["run_delivery"]
select_release = runner["select_release"]
checkout_release = runner["checkout_release"]
mirror_directory = runner["mirror_directory"]
deploy_live = runner["deploy_live"]


class FakeBackend:
    def __init__(self):
        self.value = None
        self.creations = []
        self.actions = []
        self.lose_create = False

    def request(self, method, path, body=None):
        if path == "/health/ready":
            self.ready_checks = getattr(self, "ready_checks", 0) + 1
            return {"status": "ready"}
        if method == "POST" and path == "/api/v1/client-updates":
            self.creations.append(copy.deepcopy(body))
            if self.value is None:
                self.value = {
                    **body,
                    "id": str(uuid.uuid4()),
                    "round_id": str(uuid.uuid4()),
                    "phase": "polling",
                    "server_ready": False,
                    "targets": {"pc-1": str(uuid.uuid4())},
                    "reports": {},
                    "gui_confirmations": {},
                    "old_releases": {"pc-1": "v-old"},
                }
            if self.lose_create:
                self.lose_create = False
                raise ConnectionResetError("Lost creation response")
            return copy.deepcopy(self.value)
        if method == "POST":
            action = path.rsplit("/", 1)[1]
            self.actions.append(action)
            if action == "prepare":
                self.value.update(phase="preparing", round_id=str(uuid.uuid4()))
            elif action == "server-ready":
                self.value["server_ready"] = True
            elif action == "authorize":
                self.value["phase"] = "authorized"
            elif action == "finish":
                self.value["phase"] = "completed"
            else:
                raise AssertionError(action)
        installed = self.value["phase"] in {"authorized", "completed"}
        self.value["reports"] = {
            "pc-1": {
                "round_id": self.value["round_id"],
                "stage": "installed" if installed else "ready",
                "ready": True,
                "active_session": False,
                "pending_facts": 0,
                "received_at": datetime.datetime.now(datetime.UTC).isoformat(),
                "installed_sha256": "a" * 64 if installed else None,
                "error_code": None,
                "running_release_id": "v-new" if installed else "v-old",
            }
        }
        if installed:
            self.value["gui_confirmations"] = {"pc-1": "v-new"}
        return copy.deepcopy(self.value)


class FakeServer:
    def __init__(self):
        self.calls = 0
        self.fail = False

    def update(self, value, smoke):
        self.calls += 1
        assert value["phase"] == "preparing"
        if self.fail:
            raise RuntimeError("backup failed")
        smoke()


class FakeDockhand:
    def __init__(self, fail_once=False):
        self.variables = []
        self.fail_once = fail_once

    def request(self, method, path, body=None):
        if method == "PUT":
            self.puts = getattr(self, "puts", 0) + 1
            if self.fail_once:
                self.fail_once = False
                raise RuntimeError("dockhand failed")
            self.variables = body["variables"]
        return {"variables": self.variables}


class DeployReleaseTests(unittest.TestCase):
    def setUp(self):
        from client_release import COMPONENTS, IMAGE_ROOT

        self.temporary = tempfile.TemporaryDirectory()
        self.job = Path(self.temporary.name)
        self.backend, self.server, self.dockhand = FakeBackend(), FakeServer(), FakeDockhand()
        self.bundle = {
            "client": {
                "releaseId": "v-new",
                "components": [{"name": "gui", "fileName": "HubShell.exe", "sha256": "a" * 64}],
            },
            "server": {
                "images": {
                    f"HUBSHELL_{component}_IMAGE": f"{IMAGE_ROOT}/{name}@sha256:{'a' * 64}"
                    for component, name in COMPONENTS.items()
                }
            },
        }

    def tearDown(self):
        self.temporary.cleanup()

    def run_job(self, timeout=10):
        return run_delivery(
            self.backend, self.server, self.dockhand, self.bundle, self.job, timeout
        )

    def test_delivery_without_gui_component_is_rejected_before_creating_job(self):
        self.bundle["client"]["components"] = []
        with self.assertRaisesRegex(ValueError, "no gui"):
            self.run_job()
        self.assertEqual(self.backend.creations, [])
        self.assertFalse((self.job / "job.json").exists())

    def test_independent_deployment_without_gui_component_is_rejected(self):
        deploy_independent = runner["deploy_independent"]
        bundle = copy.deepcopy(self.bundle)
        bundle["client"]["components"] = []
        bundle["server"]["commit"] = "c" * 40
        args = types.SimpleNamespace(
            release_id="commit-" + "c" * 40,
            public_key=self.job / "key.pem",
            backend="http://127.0.0.1:8100",
            token_file=self.job / "token.json",
            env_file=self.job / "stack.env",
            dockhand="http://127.0.0.1:9000",
            dockhand_token_file=self.job / "dockhand.json",
        )
        with patch.dict(
            deploy_independent.__globals__,
            download_release=lambda *unused: bundle,
            mirror_directory=lambda: self.job,
        ):
            with self.assertRaisesRegex(ValueError, "no gui"):
                deploy_independent(args, self.job)

    def test_complete_delivery_persists_job_and_full_report(self):
        result = self.run_job()
        self.assertTrue(result["success"])
        self.assertEqual(result["confirmed"], 1)
        self.assertEqual(self.backend.actions, ["prepare", "server-ready", "authorize", "finish"])
        self.assertEqual(self.server.calls, 1)
        self.assertEqual(len(self.dockhand.variables), 3)
        self.assertTrue((self.job / "report.json").exists())
        self.run_job()
        self.assertEqual(len(self.backend.creations), 1)
        self.assertEqual(self.server.calls, 1)

    def test_lost_create_response_reuses_operation_id(self):
        self.backend.lose_create = True
        with self.assertRaises(ConnectionResetError):
            self.run_job()
        self.assertIsNone(json.loads((self.job / "job.json").read_bytes())["deployment_id"])
        self.assertTrue(self.run_job()["success"])
        self.assertEqual(self.backend.creations[0], self.backend.creations[1])

    def test_server_failure_keeps_barrier_and_resume_keeps_same_deployment(self):
        self.server.fail = True
        with self.assertRaises(RuntimeError):
            self.run_job()
        self.assertEqual(self.backend.value["phase"], "preparing")
        saved_id = self.backend.value["id"]
        self.assertFalse(json.loads((self.job / "report.json").read_bytes())["success"])
        self.assertNotIn("authorize", self.backend.actions)
        self.server.fail = False
        self.assertTrue(self.run_job()["success"])
        self.assertEqual(self.backend.value["id"], saved_id)
        self.assertEqual(len(self.backend.creations), 1)

    def use_real_compose(self):
        images = self.bundle["server"]["images"]
        compose = ComposeServer(self.job, self.job / "stack.env", self.job, images)
        actions = []
        config = {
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
        config["services"]["postgres"] = {"image": "postgres:16"}
        config["services"]["redis"] = {"image": "redis:7"}

        def run(*args, **kwargs):
            actions.append(args)
            return subprocess.CompletedProcess(args, 0, stdout=json.dumps(config).encode())

        def backup(*args):
            actions.append(("backup", *args))

        compose.run, compose.backup = run, backup
        self.server = compose
        return actions

    def test_barrier_resumes_after_dockhand_failure_without_repeating_server_stage(self):
        actions = self.use_real_compose()
        self.dockhand = FakeDockhand(fail_once=True)

        with self.assertRaisesRegex(RuntimeError, "dockhand failed"):
            self.run_job()
        stage = json.loads((self.job / "server-stage.json").read_bytes())
        self.assertTrue(stage["ready"] and stage["backup_restore_verified"])
        self.assertEqual(stage["deployment_id"], self.backend.value["id"])
        self.assertEqual(stage["round_id"], self.backend.value["round_id"])
        self.assertEqual(stage["images"], self.bundle["server"]["images"])
        self.assertEqual(
            [action[0] for action in actions],
            ["config", "pull", "stop", "backup", "backup", "run", "up", "exec", "exec"],
        )
        self.assertEqual(self.backend.actions, ["prepare"])
        self.assertEqual(self.backend.ready_checks, 1)
        self.assertEqual(self.dockhand.variables, [])

        self.assertTrue(self.run_job()["success"])
        self.assertEqual(
            self.backend.actions, ["prepare", "server-ready", "authorize", "finish"]
        )
        self.assertEqual(actions[-1][0], "exec")
        self.assertEqual([action[0] for action in actions].count("stop"), 1)
        self.assertEqual([action[0] for action in actions].count("run"), 1)
        self.assertEqual([action[0] for action in actions].count("up"), 1)
        self.assertEqual(self.backend.ready_checks, 2)
        self.assertEqual(len(self.dockhand.variables), 3)
        self.assertTrue(json.loads((self.job / "report.json").read_bytes())["success"])

    def test_barrier_rejects_unverified_or_live_stage_report_before_publication(self):
        for label, change in (
            ("backup false", {"backup_restore_verified": False}),
            ("live", {"live": True}),
        ):
            with self.subTest(label=label):
                self.tearDown()
                self.setUp()
                actions = self.use_real_compose()
                self.dockhand = FakeDockhand(fail_once=True)
                with self.assertRaisesRegex(RuntimeError, "dockhand failed"):
                    self.run_job()
                stage = self.job / "server-stage.json"
                report = json.loads(stage.read_bytes())
                stage.write_text(json.dumps({**report, **change}))
                self.assertTrue((self.job / "migration-started.json").exists())
                before, puts, backend_actions = len(actions), self.dockhand.puts, self.backend.actions
                with self.assertRaisesRegex(
                    MaintenanceBlocked, "Ранее сохранённый отчёт не соответствует релизу."
                ):
                    self.run_job()
                self.assertEqual(len(actions), before)
                self.assertEqual(self.dockhand.puts, puts)
                self.assertEqual(self.dockhand.variables, [])
                self.assertEqual(self.backend.actions, backend_actions)
                self.assertNotIn("server-ready", self.backend.actions)
                self.assertNotIn("authorize", self.backend.actions)

    def test_timeout_reports_incomplete_without_clearing_backend_state(self):
        with self.assertRaises(TimeoutError):
            self.run_job(timeout=0)
        saved = json.loads((self.job / "report.json").read_bytes())
        self.assertEqual(saved["error"], "TimeoutError")
        self.assertFalse(saved["success"])
        self.assertEqual(self.backend.value["phase"], "polling")
        self.assertEqual(self.backend.actions, [])

    def test_automatic_selection_resumes_unfinished_release_without_consulting_latest(self):
        (self.job / "active-release.json").write_text(json.dumps({"release_id": "v-pending"}))

        def unexpected():
            self.fail("A new release must not displace the unfinished job")

        with patch.dict(select_release.__globals__, latest_release=unexpected):
            self.assertEqual(select_release(self.job, None), "v-pending")
        with self.assertRaises(ValueError):
            select_release(self.job, "v-other")

    def test_completed_job_allows_selection_of_latest_release(self):
        (self.job / "active-release.json").write_text(json.dumps({"release_id": "v-done"}))
        (self.job / "v-done").mkdir()
        (self.job / "v-done" / "report.json").write_text(
            json.dumps({"phase": "completed", "success": True})
        )
        with patch.dict(select_release.__globals__, latest_release=lambda: "v-next"):
            self.assertEqual(select_release(self.job, None), "v-next")
        self.assertEqual(
            json.loads((self.job / "active-release.json").read_bytes())["release_id"], "v-next"
        )

    def test_mirror_uses_the_running_backend_mount_instead_of_guessing_volume_name(self):
        result = subprocess.CompletedProcess([], 0, stdout=str(self.job) + "\n")
        with patch("subprocess.run", return_value=result) as run:
            self.assertEqual(mirror_directory(), self.job)
        command = run.call_args.args[0]
        self.assertEqual(command[:3], ["docker", "inspect", "hubshell-backend-http-1"])
        self.assertIn("/var/lib/hubshell/client-releases", command[-1])
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout="")):
            with self.assertRaises(ValueError):
                mirror_directory()

    def test_mirror_falls_back_to_live_slots_when_legacy_container_is_missing(self):
        missing = subprocess.CalledProcessError(1, ["docker", "inspect"])
        link = self.job / "linked-mirror"
        link.symlink_to(self.job)
        for slot, result, expected in (
            ("a-1", subprocess.CompletedProcess([], 0, stdout=str(self.job) + "\n"), self.job),
            ("b-1", subprocess.CompletedProcess([], 0, stdout=str(self.job) + "\n"), self.job),
            ("b-1", subprocess.CompletedProcess([], 0, stdout=str(link) + "\n"), None),
        ):
            with self.subTest(slot=slot, path=result.stdout.strip()):
                outputs = [missing, missing, missing]
                outputs[{"a-1": 1, "b-1": 2}[slot]] = result
                with patch("subprocess.run", side_effect=outputs) as run:
                    if expected is None:
                        with self.assertRaisesRegex(ValueError, "Run CD on the Docker host"):
                            mirror_directory()
                    else:
                        self.assertEqual(mirror_directory(), expected)
                    names = [call.args[0][2] for call in run.call_args_list]
                candidates = [
                    "hubshell-backend-http-1",
                    "hubshell-backend-http-a-1",
                    "hubshell-backend-http-b-1",
                ]
                self.assertEqual(names, candidates[: 2 if slot == "a-1" else 3])

    def test_checkout_fetches_only_signed_commit_from_approved_origin(self):
        calls = []
        head = "b" * 40

        def git(command, **kwargs):
            nonlocal head
            calls.append(command)
            result = ""
            if command[1] == "rev-parse":
                result = head
            elif command[1] == "remote":
                result = "https://github.com/DanielBarutov/HubShell.git"
            elif command[1] == "checkout":
                head = command[-1]
            return subprocess.CompletedProcess(command, 0, stdout=result)

        with patch("subprocess.run", side_effect=git):
            checkout_release(self.job, "a" * 40)
        self.assertIn(["git", "fetch", "--no-tags", "origin", "a" * 40], calls)
        self.assertIn(["git", "checkout", "--detach", "a" * 40], calls)
        self.assertFalse(any("pull" in call or "--force" in call for call in calls))

    def test_checkout_refuses_dirty_tree_before_fetch_or_replacement(self):
        with patch(
            "subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout=" M file")
        ) as git:
            with self.assertRaises(ValueError):
                checkout_release(self.job, "a" * 40)
        self.assertEqual(git.call_count, 1)


class DeployReleaseCliTests(unittest.TestCase):
    def test_cli_mode_flags_are_exclusive_and_require_release_id(self):
        """
        Проверяет, что взаимоисключающие режимы деплоя и обязательный
        --release-id отклоняются парсером до создания каталогов или запросов.
        """
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            required = [
                "--public-key", str(root / "key.pem"),
                "--job-root", str(root / "jobs"),
                "--env-file", str(root / "stack.env"),
                "--token-file", str(root / "token.json"),
                "--dockhand", "http://127.0.0.1:9000",
                "--dockhand-token-file", str(root / "dockhand.json"),
            ]
            script = Path(__file__).with_name("deploy-release.py")
            cases = [
                (["--live", "--prepare-live", "--release-id", "v-new"], "mutually exclusive"),
                (["--live", "--independent", "--release-id", "v-new"], "mutually exclusive"),
                (["--prepare-live", "--independent", "--release-id", "v-new"], "mutually exclusive"),
                (["--live"], "--live requires an explicit --release-id"),
                (["--prepare-live"], "--prepare-live requires an explicit --release-id"),
                (["--independent"], "--independent requires an explicit --release-id"),
            ]
            for flags, message in cases:
                with self.subTest(flags=flags):
                    result = subprocess.run(
                        [sys.executable, str(script), *flags, *required],
                        capture_output=True, text=True, check=False, timeout=30,
                    )
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(message, result.stderr)
                    self.assertFalse((root / "jobs").exists())

    def test_busy_delivery_lock_fails_live_modes_and_skips_cron(self):
        """Занятый lock не должен выглядеть как успешный live-деплой."""
        import fcntl
        from server_deployment import LIVE_FLAG

        script = Path(__file__).with_name("deploy-release.py")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            jobs = root / "jobs"
            jobs.mkdir(mode=0o700)
            lock = os.open(jobs / ".delivery.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            with os.fdopen(lock, "w") as held:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                required = [
                    "--release-id", "v-new",
                    "--public-key", str(root / "key.pem"),
                    "--job-root", str(jobs),
                    "--env-file", str(root / "stack.env"),
                    "--token-file", str(root / "token.json"),
                    "--dockhand", "http://127.0.0.1:9000",
                    "--dockhand-token-file", str(root / "dockhand.json"),
                ]
                for mode, expected in (
                    ("--live", 1),
                    ("--prepare-live", 1),
                    ("--independent", 1),
                    (None, 0),
                ):
                    with self.subTest(mode=mode):
                        result = subprocess.run(
                            [sys.executable, str(script), *([mode] if mode else []), *required],
                            capture_output=True, text=True, check=False, timeout=30,
                            env={k: v for k, v in os.environ.items() if k != LIVE_FLAG},
                        )
                        self.assertEqual(result.returncode, expected)
                        self.assertIn("already running", result.stdout)

    def test_unfinished_live_migration_marker_blocks_cli_before_delivery(self):
        """Маркер live-миграции в другом job блокирует все режимы до выборки релиза."""
        script = Path(__file__).with_name("deploy-release.py")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "jobs"
            root.mkdir(mode=0o700)
            root.chmod(0o700)
            earlier = root / "earlier-job"
            earlier.mkdir(mode=0o700)
            write_json(earlier / "live-migration-started.json", {"release_id": "v-old"})
            env_file = Path(temp) / "stack.env"
            env_file.write_text("")
            env_file.chmod(0o600)
            required = [
                "--public-key", str(Path(temp) / "key.pem"),
                "--job-root", str(root),
                "--env-file", str(env_file),
                "--token-file", str(Path(temp) / "token.json"),
                "--dockhand", "http://127.0.0.1:9000",
                "--dockhand-token-file", str(Path(temp) / "dockhand.json"),
            ]
            for mode in (None, "--independent", "--live", "--prepare-live"):
                with self.subTest(mode=mode):
                    result = subprocess.run(
                        [
                            sys.executable, str(script),
                            *([mode, "--release-id", "v-new"] if mode else []),
                            *required,
                        ],
                        capture_output=True, text=True, check=False, timeout=30,
                    )
                    self.assertEqual(result.returncode, 3)
                    self.assertIn("Незавершённая миграция", result.stdout)
            self.assertFalse((root / "active-release.json").exists())
            self.assertFalse((root / "v-new").exists())

    def test_invalid_migration_stage_blocks_cli_before_delivery(self):
        """Битый или неполный server-stage.json рядом с маркером блокирует следующий деплой."""
        from server_deployment import LIVE_FLAG

        script = Path(__file__).with_name("deploy-release.py")
        images = {"HUBSHELL_BACKEND_IMAGE": "registry/backend@sha256:" + "a" * 64}
        secret = "do-not-print-this-secret"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "jobs"
            root.mkdir(mode=0o700)
            root.chmod(0o700)
            earlier = root / "earlier-job"
            earlier.mkdir(mode=0o700)
            write_json(earlier / "migration-started.json", {"images": images})
            env_file = Path(temp) / "stack.env"
            env_file.write_text(f"HUBSHELL_TOKEN={secret}\n")
            env_file.chmod(0o600)
            required = [
                "--public-key", str(Path(temp) / "key.pem"),
                "--job-root", str(root),
                "--env-file", str(env_file),
                "--backend", "http://127.0.0.1:8100",
                "--token-file", str(Path(temp) / "token.json"),
                "--dockhand", "http://127.0.0.1:9000",
                "--dockhand-token-file", str(Path(temp) / "dockhand.json"),
            ]
            cases = [
                ("corrupt", b"not json"),
                ("not ready", json.dumps({"ready": False, "backup_restore_verified": True, "images": images}).encode()),
                ("backup not verified", json.dumps({"ready": True, "images": images}).encode()),
                ("images mismatch", json.dumps({"ready": True, "backup_restore_verified": True, "images": {}}).encode()),
                ("live report", json.dumps({
                    "live": True, "ready": True, "backup_restore_verified": True, "images": images,
                }).encode()),
                ("deep json", b"[" * 10000 + b"]" * 10000),
            ]
            for label, content in cases:
                with self.subTest(label=label):
                    (earlier / "server-stage.json").write_bytes(content)
                    result = subprocess.run(
                        [sys.executable, str(script), "--independent", "--release-id", "v-test", *required],
                        capture_output=True, text=True, check=False, timeout=10,
                        env={**os.environ, LIVE_FLAG: "0"},
                    )
                    self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
                    self.assertIn("Незавершённая миграция", result.stdout)
                    self.assertNotIn(secret, result.stdout + result.stderr)
            self.assertFalse((Path(temp) / "key.pem").exists())
            self.assertFalse((Path(temp) / "token.json").exists())
            self.assertFalse((root / "active-release.json").exists())
            self.assertFalse((root / "v-test").exists())

    def test_non_object_live_stage_blocks_cli_prepare_before_delivery(self):
        """Не-объект в live-stage.json при подготовленном слоте блокирует CLI с кодом 3."""
        from server_deployment import LIVE_FLAG

        script = Path(__file__).with_name("deploy-release.py")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "jobs"
            root.mkdir(mode=0o700)
            root.chmod(0o700)
            job = root / "v-new"
            job.mkdir(mode=0o700)
            other = root / "v-other"
            other.mkdir(mode=0o700)
            (other / "live-migration-started.json").write_text("{}")
            write_json(
                root / "live-state.json",
                {"schemaVersion": 1, "slot": "a", "release_id": "v-new", "images": {}},
            )
            env_file = Path(temp) / "stack.env"
            env_file.write_text("")
            env_file.chmod(0o600)
            required = [
                "--prepare-live", "--release-id", "v-new",
                "--public-key", str(Path(temp) / "key.pem"),
                "--job-root", str(root),
                "--env-file", str(env_file),
                "--backend", "http://127.0.0.1:8100",
                "--token-file", str(Path(temp) / "token.json"),
                "--dockhand", "http://127.0.0.1:9000",
                "--dockhand-token-file", str(Path(temp) / "dockhand.json"),
            ]
            for label, content in (("list", "[]"), ("null", "null")):
                with self.subTest(label=label):
                    (other / LIVE_STAGE).write_text(content)
                    (job / LIVE_STAGE).write_text(content)
                    result = subprocess.run(
                        [sys.executable, str(script), *required],
                        capture_output=True, text=True, check=False, timeout=15,
                        env={**os.environ, LIVE_FLAG: "1"},
                    )
                    self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
                    self.assertIn("Незавершённая миграция требует ручной проверки.", result.stdout)
                    self.assertFalse((job / "report.json").exists())

    def test_valid_migration_stage_allows_independent_deployment(self):
        """Полный server-stage.json снимает блокировку и пускает деплой к загрузке релиза."""
        deploy_independent = runner["deploy_independent"]
        images = {"HUBSHELL_BACKEND_IMAGE": "registry/backend@sha256:" + "a" * 64}

        class ReachedDownload(RuntimeError):
            pass

        def download(*unused):
            raise ReachedDownload("download reached")

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "jobs"
            root.mkdir(mode=0o700)
            root.chmod(0o700)
            earlier = root / "earlier-job"
            earlier.mkdir(mode=0o700)
            write_json(earlier / "migration-started.json", {"images": images})
            write_json(
                earlier / "server-stage.json",
                {"ready": True, "backup_restore_verified": True, "images": images},
            )
            env_file = Path(temp) / "stack.env"
            env_file.write_text("")
            env_file.chmod(0o600)
            args = types.SimpleNamespace(
                release_id="v-test",
                public_key=Path(temp) / "key.pem",
                backend="http://127.0.0.1:8100",
                token_file=Path(temp) / "token.json",
                env_file=env_file,
                dockhand="http://127.0.0.1:9000",
                dockhand_token_file=Path(temp) / "dockhand.json",
            )
            with patch.dict(
                deploy_independent.__globals__,
                {"download_release": download, "mirror_directory": lambda: root},
            ):
                with self.assertRaises(ReachedDownload):
                    deploy_independent(args, root)

    def test_independent_reuses_only_verified_non_live_stage_report(self):
        """Повторный independent-деплой принимает только полный не-live отчёт с проверенным бэкапом."""
        deploy_independent = runner["deploy_independent"]
        commit = "c" * 40
        version = "commit-" + commit
        images = {"HUBSHELL_BACKEND_IMAGE": "registry/backend@sha256:" + "a" * 64}
        bundle = {"client": {}, "server": {"commit": commit, "images": images}}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "jobs"
            root.mkdir(mode=0o700)
            job = root / version
            job.mkdir(mode=0o700)
            args = types.SimpleNamespace(
                release_id=version,
                public_key=Path(temp) / "key.pem",
                backend="http://127.0.0.1:8100",
                token_file=Path(temp) / "token.json",
                env_file=Path(temp) / "stack.env",
                dockhand="http://127.0.0.1:9000",
                dockhand_token_file=Path(temp) / "dockhand.json",
            )
            valid_report = {"ready": True, "backup_restore_verified": True, "images": images}
            cases = [
                ("corrupt json", b"not json", False),
                ("not dict", b"[]", False),
                ("backup false", json.dumps({**valid_report, "backup_restore_verified": False}).encode(), False),
                ("backup missing", json.dumps({"ready": True, "images": images}).encode(), False),
                ("live report", json.dumps({**valid_report, "live": True}).encode(), False),
                ("deep json", b"[" * 10000 + b"]" * 10000, False),
                ("valid", json.dumps(valid_report).encode(), True),
            ]
            for label, content, valid in cases:
                with self.subTest(label=label):
                    (job / "server-stage.json").write_bytes(content)
                    api = FakeBackend()
                    server_calls = []

                    def run(*call):
                        server_calls.append(call)
                        return subprocess.CompletedProcess(call, 0, stdout=version.encode())

                    calls = {"persist": 0, "sync": 0}
                    with patch.dict(
                        deploy_independent.__globals__,
                        {
                            "download_release": lambda *unused: bundle,
                            "mirror_directory": lambda: root,
                            "gui_component": lambda *unused: None,
                            "checkout_release": lambda *unused: None,
                            "JsonApi": lambda *unused, **kwargs: api,
                            "ComposeServer": lambda *unused: types.SimpleNamespace(run=run),
                            "persist_images": lambda *unused: calls.__setitem__("persist", calls["persist"] + 1),
                            "subprocess": types.SimpleNamespace(
                                run=lambda *unused, **kwargs: calls.__setitem__("sync", calls["sync"] + 1)
                            ),
                        },
                    ):
                        if valid:
                            deploy_independent(args, root)
                        else:
                            with self.assertRaisesRegex(ValueError, "Ранее сохранённый отчёт не соответствует релизу"):
                                deploy_independent(args, root)
                    if valid:
                        self.assertEqual(api.ready_checks, 1)
                        self.assertEqual(
                            server_calls,
                            [("exec", "-T", "backend-http", "printenv", "GAMECLUB_SERVER_RELEASE_ID")],
                        )
                        self.assertEqual(calls, {"persist": 1, "sync": 1})
                    else:
                        self.assertEqual(getattr(api, "ready_checks", 0), 0)
                        self.assertEqual(server_calls, [])
                        self.assertEqual(calls, {"persist": 0, "sync": 0})


def live_bundle(release: str, commit: str, digest: str) -> dict:
    from client_release import COMPONENTS, IMAGE_ROOT

    return {
        "client": {
            "releaseId": release,
            "schemaVersion": 2,
            "commit": commit,
            "runtime": "win-x64",
            "archiveSha256": digest * 64,
            "archiveBytes": 100,
            "minBackendProtocol": 1,
            "maxBackendProtocol": 1,
            "minUpdaterProtocol": 1,
            "maxUpdaterProtocol": 1,
            "components": [
                {
                    "name": "gui",
                    "fileName": "HubShell.exe",
                    "sha256": digest * 64,
                    "bytes": 100,
                    "protocol": 1,
                    "minPeerProtocol": 1,
                    "maxPeerProtocol": 1,
                }
            ],
        },
        "server": {
            "schemaVersion": 2,
            "releaseId": release,
            "commit": commit,
            "images": {
                f"HUBSHELL_{component}_IMAGE": f"{IMAGE_ROOT}/{name}@sha256:{digest * 64}"
                for component, name in COMPONENTS.items()
            },
            "compatibility": {
                "backendProtocol": 1,
                "databaseRevision": "rev1",
                "v2Topics": ["v2.client-events"],
                "ciVerified": True,
                "steamGuestSchema": "e" * 64,
            },
        },
    }


class FakeLiveServer:
    def __init__(self, repository, env_file, job, images, *, live=False, state_root=None):
        self.repository, self.env_file, self.job, self.images = repository, env_file, job, images
        self.live, self.state_root = live, state_root
        self.calls = []
        self.fail = False

    def _stage(self, name, version, smoke):
        self.calls.append((name, version))
        if self.fail:
            raise RuntimeError("live stage failed")
        smoke()
        return {"slot": "b", "release_id": version}

    def prepare_live(self, version, smoke):
        result = self._stage("prepare_live", version, smoke)
        write_json(
            self.state_root / "live-state.json",
            {"schemaVersion": 1, "slot": "a", "release_id": version, "images": self.images},
        )
        write_json(
            self.job / LIVE_STAGE,
            {"release_id": version, "images": self.images, "ready": True, "live": True, "slot": "a"},
        )
        return result

    def finalize_prepared_live(self, version, smoke):
        result = self._stage("finalize_prepared_live", version, smoke)
        state = json.loads((self.state_root / "live-state.json").read_bytes())
        write_json(
            self.job / LIVE_STAGE,
            {"release_id": version, "images": self.images, "ready": True, "live": True, "slot": state["slot"]},
        )
        return result

    def update_live(self, version, smoke):
        result = self._stage("update_live", version, smoke)
        state_path = self.state_root / "live-state.json"
        state = json.loads(state_path.read_bytes())
        operation_path = self.state_root / "live-operation.json"
        operation = json.loads(operation_path.read_bytes()) if operation_path.exists() else {}
        slot = (
            operation["to_slot"] if operation.get("phase") == "committing"
            else ("b" if state["slot"] == "a" else "a")
        )
        write_json(state_path, {**state, "slot": slot, "release_id": version, "images": self.images})
        write_json(operation_path, {**operation, "release_id": version, "to_slot": slot, "phase": "completed"})
        write_json(
            self.job / LIVE_STAGE,
            {"release_id": version, "images": self.images, "ready": True, "live": True, "slot": slot},
        )
        return result

    def maintenance_live(self, version, smoke):
        result = self._stage("maintenance_live", version, smoke)
        write_json(
            self.state_root / "live-state.json",
            {"schemaVersion": 1, "slot": "a", "release_id": version, "images": self.images},
        )
        write_json(
            self.job / LIVE_STAGE,
            {"release_id": version, "images": self.images, "ready": True, "live": True, "slot": "a"},
        )
        write_json(
            self.state_root / "live-operation.json",
            {"release_id": version, "to_slot": "a", "phase": "completed"},
        )
        return result

    def update_idle(self, smoke):
        self.calls.append(("update_idle",))


class DeployLiveTests(unittest.TestCase):
    def setUp(self):
        from server_deployment import LIVE_FLAG

        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.mirror = self.root / "mirror"
        self.mirror.mkdir()
        self.old = live_bundle("v-old", "a" * 40, "a")
        self.new = live_bundle("v-new", "b" * 40, "b")
        self.draining = {"slot": "a", "release_id": "v-old", "images": self.old["server"]["images"]}
        self.backend = FakeBackend()
        self.servers = []
        self.mirror_calls = 0
        self.downloads = []
        self.fail_next = False
        self.active_sessions = {"11111111-1111-1111-1111-111111111111"}
        self.session_probes = 0
        self.session_probe_images = []
        self.checkout = Mock()
        self.persist = Mock()
        self.sync = Mock()
        self.args = types.SimpleNamespace(
            release_id="v-new",
            public_key=self.root / "key.pem",
            backend="http://127.0.0.1:8100",
            token_file=self.root / "token.json",
            env_file=self.root / "stack.env",
            dockhand="http://127.0.0.1:9000",
            dockhand_token_file=self.root / "dockhand.json",
        )
        env = patch.dict(os.environ, {LIVE_FLAG: "1"})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.temporary.cleanup)

    def write_state(self, release="v-old", slot="a", images=None, draining=None):
        if images is None:
            images = self.old["server"]["images"] if release == "v-old" else self.new["server"]["images"]
        state = {"schemaVersion": 1, "slot": slot, "release_id": release, "images": images}
        if draining is not None:
            state["draining"] = draining
        (self.root / "live-state.json").write_text(json.dumps(state))

    def patches(self, bundles=None):
        bundles = bundles or {"v-old": self.old, "v-new": self.new}

        def download(version, mirror, public_key):
            self.downloads.append((version, mirror))
            return copy.deepcopy(bundles[version])

        def mirror():
            self.mirror_calls += 1
            return self.mirror

        def compose(*positionals, **keywords):
            server = FakeLiveServer(*positionals, **keywords)
            server.fail = self.fail_next
            self.servers.append(server)
            return server

        def sessions(repository, env_file, images):
            self.session_probes += 1
            self.session_probe_images.append(images)
            return self.active_sessions

        return patch.dict(
            deploy_live.__globals__,
            {
                "download_release": download,
                "mirror_directory": mirror,
                "checkout_release": self.checkout,
                "ComposeServer": compose,
                "active_session_ids": sessions,
                "JsonApi": lambda *unused, **kwargs: self.backend,
                "persist_images": self.persist,
                "subprocess": types.SimpleNamespace(run=self.sync),
            },
        )

    def assert_published(self, version):
        self.assertEqual(
            self.persist.call_args.args[1],
            self.new["server"]["images"] if version == "v-new" else self.old["server"]["images"],
        )
        command = self.sync.call_args.args[0]
        self.assertTrue(command[1].endswith("scripts/sync-client-release.py"))
        self.assertEqual(command[command.index("--expected-release-id") + 1], version)
        self.assertEqual(command[command.index("--live-state") + 1], str(self.root / "live-state.json"))
        self.assertTrue(self.sync.call_args.kwargs["check"])
        self.assertEqual(
            json.loads((self.root / version / "report.json").read_bytes()),
            {"phase": "completed", "success": True, "live": True, "release_id": version},
        )

    def test_live_update_preserves_active_games_and_skips_client_updates(self):
        self.write_state()
        with self.patches():
            deploy_live(self.args, self.root)
        self.assertEqual(
            self.downloads, [("v-old", self.mirror), ("v-new", self.mirror)]
        )
        self.assertEqual(self.servers[0].calls, [("update_live", "v-new")])
        self.assertTrue(self.servers[0].live)
        self.assertEqual(self.servers[0].state_root, self.root)
        self.assertEqual(self.backend.ready_checks, 1)
        self.assertEqual(self.backend.creations, [])
        self.assertEqual(self.backend.actions, [])
        self.checkout.assert_called_once()
        self.assert_published("v-new")

    def test_unconfirmed_pair_is_rejected_before_checkout_or_compose(self):
        self.write_state()
        self.old["server"]["compatibility"]["databaseRevision"] = "rev0"
        with self.patches():
            with self.assertRaises(ValueError):
                deploy_live(self.args, self.root)
        self.assertEqual(self.downloads, [("v-old", self.mirror), ("v-new", self.mirror)])
        self.checkout.assert_not_called()
        self.assertEqual(self.servers, [])
        self.persist.assert_not_called()
        self.sync.assert_not_called()

    def test_incompatible_backend_protocol_rejects_pair_before_checkout_or_compose(self):
        """
        Проверяет, что несовместимость backendProtocol в паре бандлов
        блокирует деплой до checkout и создания ComposeServer.
        """
        self.write_state()
        cases = [
            ("server_protocol", lambda new: new["server"]["compatibility"].update(backendProtocol=2)),
            ("client_range", lambda new: new["client"].update(minBackendProtocol=2)),
        ]
        for label, change in cases:
            with self.subTest(label=label):
                old, new = copy.deepcopy(self.old), copy.deepcopy(self.new)
                change(new)
                self.checkout.reset_mock()
                self.persist.reset_mock()
                self.sync.reset_mock()
                self.servers.clear()
                self.downloads.clear()
                with self.patches({"v-old": old, "v-new": new}):
                    with self.assertRaisesRegex(ValueError, "compatible backend protocol"):
                        deploy_live(self.args, self.root)
                self.checkout.assert_not_called()
                self.assertEqual(self.servers, [])
                self.persist.assert_not_called()
                self.sync.assert_not_called()
                self.assertFalse((self.root / "v-new").exists())

    def test_live_flag_disabled_blocks_before_download(self):
        with patch.dict(os.environ, {}, clear=True), self.patches():
            with self.assertRaisesRegex(MaintenanceBlocked, "выключен"):
                deploy_live(self.args, self.root)
        self.assertEqual(self.mirror_calls, 0)
        self.assertEqual(self.downloads, [])

    def test_missing_live_state_blocks_before_download(self):
        with self.patches():
            with self.assertRaisesRegex(MaintenanceBlocked, "не подготовлен"):
                deploy_live(self.args, self.root)
        self.assertEqual(self.mirror_calls, 0)
        self.assertEqual(self.downloads, [])

    def test_failed_live_stage_writes_failure_and_resumes_same_job(self):
        self.write_state()
        self.fail_next = True
        with self.patches():
            with self.assertRaises(RuntimeError):
                deploy_live(self.args, self.root)
            self.assertEqual(
                json.loads((self.root / "v-new" / "report.json").read_bytes()),
                {"phase": "failed", "success": False, "live": True, "release_id": "v-new"},
            )
            self.persist.assert_not_called()
            self.sync.assert_not_called()
            self.fail_next = False
            deploy_live(self.args, self.root)
        self.assertEqual(len(self.servers), 2)
        self.assertEqual(self.servers[0].job, self.servers[1].job)
        self.assertEqual(self.servers[0].calls, self.servers[1].calls)
        self.assertEqual(self.persist.call_count, 1)
        self.assertEqual(self.sync.call_count, 1)
        self.assert_published("v-new")

    def test_completed_server_stage_is_not_repeated(self):
        self.write_state("v-new", "b")
        job = self.root / "v-new"
        job.mkdir()
        (job / LIVE_STAGE).write_text(
            json.dumps({
                "release_id": "v-new", "slot": "b",
                "ready": True, "images": self.new["server"]["images"], "live": True,
            })
        )
        with self.patches():
            deploy_live(self.args, self.root)
        self.assertEqual(self.servers[0].calls, [])
        self.assertEqual(self.backend.ready_checks, 1)
        self.assert_published("v-new")

    def test_committing_operation_finishes_before_publishing_existing_stage(self):
        self.write_state("v-new", "b", draining=self.draining)
        job = self.root / "v-new"
        job.mkdir()
        write_json(
            job / LIVE_STAGE,
            {
                "release_id": "v-new", "slot": "b", "ready": True, "live": True,
                "images": self.new["server"]["images"],
            },
        )
        write_json(
            self.root / "live-operation.json",
            {
                "release_id": "v-new", "from_slot": "a", "from_release_id": "v-old",
                "to_slot": "b", "phase": "committing",
            },
        )
        with self.patches():
            deploy_live(self.args, self.root)
        self.assertEqual(self.servers[0].calls, [("update_live", "v-new")])
        self.assertEqual(
            json.loads((self.root / "live-operation.json").read_bytes())["phase"], "completed"
        )
        self.assert_published("v-new")

    def test_stale_server_stage_is_rejected_before_publishing(self):
        self.write_state()
        job = self.root / "v-new"
        job.mkdir()
        write_json(
            job / LIVE_STAGE,
            {
                "release_id": "v-new", "slot": "a", "ready": True, "live": True,
                "images": self.new["server"]["images"],
            },
        )
        with self.patches():
            with self.assertRaisesRegex(ValueError, "не соответствует активному слоту"):
                deploy_live(self.args, self.root)
        self.persist.assert_not_called()
        self.sync.assert_not_called()
        self.assertFalse((job / "report.json").exists())

    def test_unfinished_operation_of_other_release_blocks_before_publishing(self):
        self.write_state("v-new", "b")
        job = self.root / "v-new"
        job.mkdir()
        write_json(
            job / LIVE_STAGE,
            {
                "release_id": "v-new", "slot": "b", "ready": True, "live": True,
                "images": self.new["server"]["images"],
            },
        )
        write_json(
            self.root / "live-operation.json",
            {"release_id": "v-old", "to_slot": "b", "phase": "committing"},
        )
        with self.patches():
            with self.assertRaisesRegex(MaintenanceBlocked, "Незавершённая live-операция"):
                deploy_live(self.args, self.root)
        self.assertEqual(self.servers, [])
        self.persist.assert_not_called()
        self.sync.assert_not_called()
        self.assertFalse((job / "report.json").exists())

    def test_pending_rolling_back_operation_recovers_without_stage_report(self):
        self.write_state()
        write_json(
            self.root / "live-operation.json",
            {"release_id": "v-new", "from_slot": "a", "from_release_id": "v-old", "to_slot": "b", "phase": "rolling_back"},
        )
        original = FakeLiveServer.update_live

        def update_live(server, version, smoke):
            self.persist.assert_not_called()
            self.sync.assert_not_called()
            original(server, version, smoke)

        with self.patches(), patch.object(FakeLiveServer, "update_live", update_live):
            deploy_live(self.args, self.root)
        self.assertEqual(self.servers[0].calls, [("update_live", "v-new")])
        self.assert_published("v-new")

    def test_failed_recovery_of_pending_operation_does_not_publish(self):
        self.write_state()
        write_json(
            self.root / "live-operation.json",
            {"release_id": "v-new", "from_slot": "a", "from_release_id": "v-old", "to_slot": "b", "phase": "rolling_back"},
        )
        self.fail_next = True
        with self.patches():
            with self.assertRaises(RuntimeError):
                deploy_live(self.args, self.root)
        self.assertEqual(self.servers[0].calls, [("update_live", "v-new")])
        self.assertEqual(
            json.loads((self.root / "v-new" / "report.json").read_bytes()),
            {"phase": "failed", "success": False, "live": True, "release_id": "v-new"},
        )
        self.persist.assert_not_called()
        self.sync.assert_not_called()

    def test_failed_live_smoke_preserves_successful_report(self):
        """
        Проверяет, что повторный запуск уже развёрнутого выпуска с упавшей
        smoke-проверкой не перезаписывает сохранённый успешный отчёт.
        """
        self.write_state("v-new", "b")
        job = self.root / "v-new"
        job.mkdir()
        report = {"phase": "completed", "success": True, "live": True, "release_id": "v-new"}
        (job / "report.json").write_text(json.dumps(report))
        (job / LIVE_STAGE).write_text(
            json.dumps({
                "release_id": "v-new", "slot": "b",
                "ready": True, "images": self.new["server"]["images"], "live": True,
            })
        )
        not_ready = lambda method, path, body=None: {"status": "not_ready"}
        with self.patches(), patch.object(self.backend, "request", side_effect=not_ready):
            with self.assertRaisesRegex(ValueError, "не готов после live-этапа"):
                deploy_live(self.args, self.root)
        self.assertEqual(json.loads((job / "report.json").read_bytes()), report)
        self.assertEqual(self.servers[0].calls, [])
        self.persist.assert_not_called()
        self.sync.assert_not_called()

    def test_prepare_live_resumes_completion_after_client_sync_failure(self):
        self.sync.side_effect = [subprocess.CalledProcessError(1, "sync"), None]
        with self.patches():
            with self.assertRaises(subprocess.CalledProcessError):
                deploy_live(self.args, self.root, prepare=True)
            self.assertFalse((self.root / "v-new" / "report.json").exists())
            deploy_live(self.args, self.root, prepare=True)
        self.assertEqual(len(self.servers), 2)
        self.assertEqual(self.servers[0].calls, [("prepare_live", "v-new")])
        self.assertEqual(self.servers[1].calls, [])
        self.assertEqual(self.backend.ready_checks, 2)
        self.assertEqual(self.checkout.call_count, 2)
        self.assertEqual(self.persist.call_count, 2)
        self.assertEqual(self.sync.call_count, 2)
        self.assert_published("v-new")

    def test_prepare_live_ignores_existing_plain_server_stage(self):
        job = self.root / "v-new"
        job.mkdir()
        cases = [
            ("plain", {"ready": True, "images": self.new["server"]["images"]}),
            ("non-live", {"ready": True, "live": False, "images": self.new["server"]["images"]}),
        ]
        for label, report in cases:
            with self.subTest(label=label):
                self.servers.clear()
                self.checkout.reset_mock()
                self.persist.reset_mock()
                self.sync.reset_mock()
                (self.root / "live-state.json").unlink(missing_ok=True)
                write_json(job / "server-stage.json", report)
                with self.patches():
                    deploy_live(self.args, self.root, prepare=True)
                self.assertEqual(self.servers[0].calls, [("prepare_live", "v-new")])
                self.assert_published("v-new")

    def test_prepare_live_refuses_other_release_or_invalid_stage_before_checkout(self):
        with self.patches():
            deploy_live(self.args, self.root, prepare=True)
        self.assertEqual(self.downloads, [("v-new", self.mirror)])
        self.assertEqual(self.servers[0].calls, [("prepare_live", "v-new")])
        self.assertTrue(self.servers[0].live)
        self.assertEqual(self.servers[0].state_root, self.root)
        self.assert_published("v-new")
        state_path = self.root / "live-state.json"
        stage_path = self.root / "v-new" / LIVE_STAGE
        state = json.loads(state_path.read_bytes())
        stage = json.loads(stage_path.read_bytes())
        cases = [
            ("other release", {**state, "release_id": "v-other"}, stage),
            ("bad slot", state, {**stage, "slot": "b"}),
            ("not ready", state, {**stage, "ready": False}),
            ("wrong images", state, {**stage, "images": {}}),
            ("plain stage", state, {"ready": True, "images": self.new["server"]["images"]}),
            ("list stage", state, []),
            ("null stage", state, None),
        ]
        for label, saved_state, saved_stage in cases:
            with self.subTest(label=label):
                write_json(state_path, saved_state)
                write_json(stage_path, saved_stage)
                self.checkout.reset_mock()
                self.persist.reset_mock()
                self.sync.reset_mock()
                downloads, servers = len(self.downloads), len(self.servers)
                with self.patches():
                    with self.assertRaisesRegex(MaintenanceBlocked, "подготовлен"):
                        deploy_live(self.args, self.root, prepare=True)
                expected_downloads = downloads + (0 if label == "other release" else 1)
                self.assertEqual(len(self.downloads), expected_downloads)
                self.assertEqual(len(self.servers), servers)
                self.checkout.assert_not_called()
                self.persist.assert_not_called()
                self.sync.assert_not_called()

    def test_prepare_live_finalizes_when_state_exists_without_stage_report(self):
        self.write_state("v-new", "a")
        with patch.object(FakeLiveServer, "prepare_live", side_effect=AssertionError("unexpected prepare_live")):
            with self.patches():
                deploy_live(self.args, self.root, prepare=True)
        self.assertEqual(self.servers[0].calls, [("finalize_prepared_live", "v-new")])
        self.assertEqual(self.backend.ready_checks, 1)
        self.assertEqual(self.checkout.call_count, 1)
        stage = json.loads((self.root / "v-new" / LIVE_STAGE).read_bytes())
        self.assertEqual(
            stage,
            {
                "release_id": "v-new",
                "images": self.new["server"]["images"],
                "ready": True,
                "live": True,
                "slot": "a",
            },
        )
        self.assert_published("v-new")

    def test_prepare_live_finalizes_with_ordinary_server_stage_and_no_live_stage(self):
        self.write_state("v-new", "a")
        job = self.root / "v-new"
        job.mkdir()
        write_json(
            job / "server-stage.json",
            {"release_id": "v-new", "ready": True, "images": self.new["server"]["images"]},
        )
        with patch.object(FakeLiveServer, "prepare_live", side_effect=AssertionError("unexpected prepare_live")):
            with self.patches():
                deploy_live(self.args, self.root, prepare=True)
        self.assertEqual(self.servers[0].calls, [("finalize_prepared_live", "v-new")])
        self.assertTrue(json.loads((job / LIVE_STAGE).read_bytes())["live"])
        self.assert_published("v-new")

    def test_unfinished_live_migration_in_other_job_blocks_direct_modes(self):
        earlier = self.root / "earlier-job"
        earlier.mkdir()
        write_json(earlier / "live-migration-started.json", {"release_id": "v-old"})
        with self.patches():
            for prepare in (False, True):
                with self.subTest(prepare=prepare):
                    with self.assertRaisesRegex(MaintenanceBlocked, "Незавершённая миграция"):
                        deploy_live(self.args, self.root, prepare=prepare)
        with patch.dict(
            deploy_live.__globals__,
            download_release=lambda *unused: self.fail("download_release must not be called"),
        ):
            with self.assertRaisesRegex(MaintenanceBlocked, "Незавершённая миграция"):
                runner["deploy_independent"](self.args, self.root)
        self.assertEqual(self.downloads, [])
        self.assertEqual(self.mirror_calls, 0)
        self.checkout.assert_not_called()
        self.assertEqual(self.servers, [])
        self.persist.assert_not_called()
        self.sync.assert_not_called()
        write_json(earlier / LIVE_STAGE, {"live": True, "ready": True, "slot": "a"})
        with self.patches():
            deploy_live(self.args, self.root, prepare=True)
        self.assertEqual(self.servers[0].calls, [("prepare_live", "v-new")])
        self.assert_published("v-new")

    def test_prepare_live_resumes_after_live_state_before_stage(self):
        self.write_state("v-new", "a")
        job = self.root / "v-new"
        job.mkdir()
        write_json(job / "live-migration-started.json", {"images": self.new["server"]["images"], "live": True})
        check = Mock(wraps=runner["ensure_no_unfinished_migrations"])
        with patch.dict(deploy_live.__globals__, {"ensure_no_unfinished_migrations": check}):
            with patch.object(FakeLiveServer, "prepare_live", side_effect=AssertionError("unexpected prepare_live")):
                with self.patches():
                    deploy_live(self.args, self.root, prepare=True)
        check.assert_called_once_with(self.root, allow_live_job=job)
        self.assertEqual(self.servers[0].calls, [("finalize_prepared_live", "v-new")])
        self.assertEqual(self.backend.ready_checks, 1)
        self.assert_published("v-new")

    def test_prepare_live_blocks_live_migration_marker_of_other_job_before_download(self):
        self.write_state("v-new", "a")
        job = self.root / "v-new"
        job.mkdir()
        write_json(job / "live-migration-started.json", {"images": self.new["server"]["images"], "live": True})
        earlier = self.root / "earlier-job"
        earlier.mkdir()
        write_json(earlier / "live-migration-started.json", {"release_id": "v-old"})
        with self.patches():
            with self.assertRaisesRegex(MaintenanceBlocked, "Незавершённая миграция"):
                deploy_live(self.args, self.root, prepare=True)
        self.assertEqual(self.downloads, [])
        self.checkout.assert_not_called()
        self.assertEqual(self.servers, [])
        self.persist.assert_not_called()
        self.sync.assert_not_called()

    def test_interrupted_rolling_back_with_ready_stage_delegates_to_update_live(self):
        self.write_state("v-new", "b", draining=self.draining)
        job = self.root / "v-new"
        job.mkdir()
        write_json(
            job / LIVE_STAGE,
            {
                "release_id": "v-new", "slot": "b", "ready": True, "live": True,
                "images": self.new["server"]["images"],
            },
        )
        write_json(
            self.root / "live-operation.json",
            {
                "release_id": "v-new", "from_slot": "a", "from_release_id": "v-old",
                "to_slot": "b", "phase": "rolling_back",
            },
        )
        def update_live(server, version, smoke):
            server.calls.append(("update_live", version))
            raise MaintenanceBlocked("откат")

        with self.patches(), patch.object(FakeLiveServer, "update_live", update_live):
            with self.assertRaisesRegex(MaintenanceBlocked, "откат"):
                deploy_live(self.args, self.root)
        self.assertEqual(self.servers[0].calls, [("update_live", "v-new")])
        self.persist.assert_not_called()
        self.sync.assert_not_called()
        report = job / "report.json"
        self.assertTrue(not report.exists() or json.loads(report.read_bytes()).get("success") is not True)

    def test_interrupted_rolling_back_with_restored_state_delegates_to_update_live(self):
        self.write_state("v-old", "a")
        state_path = self.root / "live-state.json"
        state = json.loads(state_path.read_bytes())
        state["draining"] = {
            "slot": "b", "release_id": "v-new", "images": self.new["server"]["images"],
        }
        write_json(state_path, state)
        write_json(
            self.root / "live-operation.json",
            {"release_id": "v-new", "from_slot": "a", "from_release_id": "v-old", "to_slot": "b", "phase": "rolling_back"},
        )
        def update_live(server, version, smoke):
            server.calls.append(("update_live", version))
            raise MaintenanceBlocked("откат")

        with self.patches(), patch.object(FakeLiveServer, "update_live", update_live):
            with self.assertRaisesRegex(MaintenanceBlocked, "откат"):
                deploy_live(self.args, self.root)
        self.assertEqual(self.servers[0].calls, [("update_live", "v-new")])
        self.persist.assert_not_called()
        self.sync.assert_not_called()

    def test_prepare_live_refuses_pending_operation_before_publishing(self):
        self.write_state("v-new", "b")
        job = self.root / "v-new"
        job.mkdir()
        write_json(
            job / LIVE_STAGE,
            {
                "release_id": "v-new", "slot": "b", "ready": True, "live": True,
                "images": self.new["server"]["images"],
            },
        )
        cases = [
            ("committing", json.dumps({"release_id": "v-new", "phase": "committing"})),
            ("rolled_back", json.dumps({"release_id": "v-new", "phase": "rolled_back"})),
            ("corrupt", "{"),
        ]
        for label, content in cases:
            with self.subTest(label=label):
                (self.root / "live-operation.json").write_text(content)
                (job / "report.json").unlink(missing_ok=True)
                self.checkout.reset_mock()
                self.persist.reset_mock()
                self.sync.reset_mock()
                self.servers.clear()
                downloads = len(self.downloads)
                with self.patches():
                    with self.assertRaisesRegex(MaintenanceBlocked, "завершения через --live"):
                        deploy_live(self.args, self.root, prepare=True)
                self.assertEqual(len(self.downloads), downloads)
                self.checkout.assert_not_called()
                self.assertEqual(self.servers, [])
                self.persist.assert_not_called()
                self.sync.assert_not_called()
                self.assertFalse((job / "report.json").exists())

    def test_prepare_live_resumes_finalizing_when_operation_completed(self):
        self.write_state("v-new", "a")
        write_json(self.root / "live-operation.json", {"release_id": "v-new", "phase": "completed"})
        with patch.object(FakeLiveServer, "prepare_live", side_effect=AssertionError("unexpected prepare_live")):
            with self.patches():
                deploy_live(self.args, self.root, prepare=True)
        self.assertEqual(self.servers[0].calls, [("finalize_prepared_live", "v-new")])
        self.assert_published("v-new")

    def test_rolling_back_with_corrupt_stage_report_delegates_to_update_live(self):
        self.write_state()
        job = self.root / "v-new"
        job.mkdir()
        (job / LIVE_STAGE).write_bytes(b"{")
        write_json(
            self.root / "live-operation.json",
            {"release_id": "v-new", "from_slot": "a", "from_release_id": "v-old", "to_slot": "b", "phase": "rolling_back"},
        )

        def update_live(server, version, smoke):
            server.calls.append(("update_live", version))
            raise MaintenanceBlocked("откат")

        with self.patches(), patch.object(FakeLiveServer, "update_live", update_live):
            with self.assertRaisesRegex(MaintenanceBlocked, "откат"):
                deploy_live(self.args, self.root)
        self.assertEqual(self.servers[0].calls, [("update_live", "v-new")])
        self.persist.assert_not_called()
        self.sync.assert_not_called()
        report = job / "report.json"
        self.assertTrue(not report.exists() or json.loads(report.read_bytes()).get("success") is not True)

    def test_committing_with_corrupt_stage_delegates_to_update_live(self):
        self.write_state("v-new", "b", draining=self.draining)
        job = self.root / "v-new"
        job.mkdir()
        (job / LIVE_STAGE).write_text("{")
        operation = {
            "release_id": "v-new", "from_slot": "a", "from_release_id": "v-old",
            "to_slot": "b", "phase": "committing",
        }
        original = FakeLiveServer.update_live

        for label, fail in (("update_live blocked", True), ("update_live completes", False)):
            with self.subTest(label=label):
                write_json(self.root / "live-operation.json", operation)
                report = job / "report.json"
                report.unlink(missing_ok=True)
                self.servers.clear()
                self.persist.reset_mock()
                self.sync.reset_mock()

                def update_live(server, version, smoke):
                    self.persist.assert_not_called()
                    self.sync.assert_not_called()
                    if fail:
                        server.calls.append(("update_live", version))
                        raise MaintenanceBlocked("фиксация не завершена")
                    original(server, version, smoke)
                    self.assertEqual(
                        json.loads((self.root / "live-operation.json").read_bytes())["phase"], "completed"
                    )

                with self.patches(), patch.object(FakeLiveServer, "update_live", update_live):
                    if fail:
                        with self.assertRaisesRegex(MaintenanceBlocked, "фиксация не завершена"):
                            deploy_live(self.args, self.root)
                    else:
                        deploy_live(self.args, self.root)
                self.assertEqual(self.servers[0].calls, [("update_live", "v-new")])
                if fail:
                    self.assertEqual(
                        json.loads(report.read_bytes()),
                        {"phase": "failed", "success": False, "live": True, "release_id": "v-new"},
                    )
                    self.persist.assert_not_called()
                    self.sync.assert_not_called()
                else:
                    self.assert_published("v-new")

    def test_committing_before_state_update_recovers_through_update_live(self):
        operation = {
            "release_id": "v-new", "from_slot": "a", "from_release_id": "v-old",
            "to_slot": "b", "phase": "committing",
        }
        for label, fail in (("update_live blocked", True), ("update_live completes", False)):
            with self.subTest(label=label):
                self.write_state()
                write_json(self.root / "live-operation.json", operation)
                report = self.root / "v-new" / "report.json"
                report.unlink(missing_ok=True)
                (self.root / "v-new" / LIVE_STAGE).unlink(missing_ok=True)
                self.servers.clear()
                self.persist.reset_mock()
                self.sync.reset_mock()
                calls = []
                original = FakeLiveServer.update_live

                def update_live(server, version, smoke):
                    calls.append((version, self.persist.call_count, self.sync.call_count))
                    if fail:
                        server.calls.append(("update_live", version))
                        raise MaintenanceBlocked("фиксация не завершена")
                    original(server, version, smoke)
                    self.assertEqual(self.persist.call_count, 0)
                    self.assertEqual(self.sync.call_count, 0)
                    self.assertEqual(
                        json.loads((self.root / "live-operation.json").read_bytes())["phase"], "completed"
                    )
                    self.assertEqual(
                        json.loads((self.root / "live-state.json").read_bytes()),
                        {
                            "schemaVersion": 1, "slot": "b", "release_id": "v-new",
                            "images": self.new["server"]["images"],
                        },
                    )
                    stage = json.loads((self.root / "v-new" / LIVE_STAGE).read_bytes())
                    self.assertTrue(stage["live"] and stage["ready"] and stage["slot"] == "b")
                    self.assertEqual(stage["release_id"], "v-new")
                    self.assertEqual(stage["images"], self.new["server"]["images"])

                with self.patches(), patch.object(FakeLiveServer, "update_live", update_live):
                    if fail:
                        with self.assertRaisesRegex(MaintenanceBlocked, "фиксация не завершена"):
                            deploy_live(self.args, self.root)
                    else:
                        deploy_live(self.args, self.root)
                self.assertEqual(calls, [("v-new", 0, 0)])
                self.assertEqual(self.servers[0].calls, [("update_live", "v-new")])
                if fail:
                    self.assertEqual(
                        json.loads(report.read_bytes()),
                        {"phase": "failed", "success": False, "live": True, "release_id": "v-new"},
                    )
                    self.persist.assert_not_called()
                    self.sync.assert_not_called()
                else:
                    self.assert_published("v-new")

    def test_unmatched_committing_operation_blocks_before_publishing(self):
        self.write_state("v-new", "b")
        job = self.root / "v-new"
        job.mkdir()
        (job / LIVE_STAGE).write_text("{")
        cases = [
            ("other release", {"release_id": "v-old", "to_slot": "b", "phase": "committing"}, "Незавершённая live-операция"),
            ("slot mismatch", {"release_id": "v-new", "to_slot": "a", "phase": "committing"}, "Некорректный журнал live-операции"),
            ("corrupt journal", "{", "Некорректный журнал live-операции"),
        ]
        for label, operation, message in cases:
            with self.subTest(label=label):
                self.servers.clear()
                self.persist.reset_mock()
                self.sync.reset_mock()
                if isinstance(operation, str):
                    (self.root / "live-operation.json").write_text(operation)
                else:
                    write_json(self.root / "live-operation.json", operation)
                with self.patches():
                    with self.assertRaisesRegex(MaintenanceBlocked, message):
                        deploy_live(self.args, self.root)
                self.assertEqual(self.servers, [])
                self.persist.assert_not_called()
                self.sync.assert_not_called()
                self.assertFalse((job / "report.json").exists())

    def test_live_stage_with_other_release_id_is_rejected_before_publishing(self):
        cases = [
            (
                "other release",
                {
                    "release_id": "v-old", "slot": "b", "ready": True, "live": True,
                    "images": self.new["server"]["images"],
                },
            ),
            ("list stage", []),
            ("null stage", None),
        ]
        for label, stage in cases:
            for prepare in (False, True):
                with self.subTest(label=label, prepare=prepare):
                    job = self.root / "v-new"
                    job.mkdir(exist_ok=True)
                    write_json(job / LIVE_STAGE, stage)
                    self.write_state("v-new", "b")
                    self.checkout.reset_mock()
                    self.persist.reset_mock()
                    self.sync.reset_mock()
                    self.servers.clear()
                    with self.patches():
                        error = MaintenanceBlocked if prepare else ValueError
                        message = "подготовлен" if prepare else "не соответствует активному слоту"
                        with self.assertRaisesRegex(error, message):
                            deploy_live(self.args, self.root, prepare=prepare)
                    self.checkout.assert_not_called()
                    self.assertEqual(self.servers, [])
                    self.persist.assert_not_called()
                    self.sync.assert_not_called()
                    self.assertFalse((job / "report.json").exists())

    def assert_retry_loads_original_release(self, phase):
        old, new = copy.deepcopy(self.old), copy.deepcopy(self.new)
        old["server"]["compatibility"]["backendProtocol"] = 1
        old["client"].update(minBackendProtocol=1, maxBackendProtocol=2)
        new["server"]["compatibility"]["backendProtocol"] = 2
        self.write_state("v-new", "b", new["server"]["images"], draining=self.draining)
        write_json(
            self.root / "live-operation.json",
            {
                "release_id": "v-new", "from_slot": "a", "from_release_id": "v-old",
                "to_slot": "b", "phase": phase,
            },
        )
        with self.patches({"v-old": old, "v-new": new}):
            deploy_live(self.args, self.root)
        self.assertEqual([version for version, _ in self.downloads], ["v-old", "v-new"])
        self.assertEqual(self.servers[0].calls, [("update_live", "v-new")])
        self.assertEqual(
            json.loads((self.root / "live-operation.json").read_bytes())["phase"], "completed"
        )
        self.assert_published("v-new")

    def test_committing_retry_after_state_update_loads_original_release(self):
        self.assert_retry_loads_original_release("committing")

    def test_rolling_back_retry_after_state_update_loads_original_release(self):
        self.assert_retry_loads_original_release("rolling_back")

    def test_missing_from_release_id_blocks_before_download(self):
        for release, slot in (("v-old", "a"), ("v-new", "b")):
            for phase in ("committing", "rolling_back"):
                base = {"release_id": "v-new", "from_slot": "a", "to_slot": "b", "phase": phase}
                for label, operation in (
                    ("missing", dict(base)),
                    ("null", {**base, "from_release_id": None}),
                ):
                    with self.subTest(state=(release, slot), phase=phase, label=label):
                        self.write_state(release, slot)
                        write_json(self.root / "live-operation.json", operation)
                        with self.patches():
                            with self.assertRaisesRegex(MaintenanceBlocked, "Некорректный журнал live-операции"):
                                deploy_live(self.args, self.root)
                        self.assertEqual(self.mirror_calls, 0)
                        self.assertEqual(self.downloads, [])
                        self.assertEqual(self.servers, [])
                        self.checkout.assert_not_called()
                        self.persist.assert_not_called()
                        self.sync.assert_not_called()
                        self.assertFalse((self.root / "v-new" / "report.json").exists())

    def test_incompatible_retry_operation_blocks_before_download(self):
        self.write_state("v-new", "b")
        for label, operation in (
            ("missing from_release_id", {"release_id": "v-new", "from_slot": "a", "to_slot": "b", "phase": "committing"}),
            ("invalid from_release_id", {"release_id": "v-new", "from_slot": "a", "from_release_id": 1, "to_slot": "b", "phase": "rolling_back"}),
        ):
            with self.subTest(label=label):
                self.downloads.clear()
                write_json(self.root / "live-operation.json", operation)
                with self.patches():
                    with self.assertRaises((MaintenanceBlocked, ValueError)):
                        deploy_live(self.args, self.root)
                self.assertEqual(self.downloads, [])
                self.assertEqual(self.servers, [])

    def test_invalid_live_operation_journal_blocks_before_download(self):
        self.write_state("v-new", "b")
        job = self.root / "v-new"
        job.mkdir()
        write_json(
            job / LIVE_STAGE,
            {
                "release_id": "v-new", "slot": "b", "ready": True, "live": True,
                "images": self.new["server"]["images"],
            },
        )
        cases = [
            ("null journal", "null", "Некорректный журнал live-операции"),
            ("list journal", "[]", "Некорректный журнал live-операции"),
            ("string journal", '"x"', "Некорректный журнал live-операции"),
            ("corrupt journal", "{", "Некорректный журнал live-операции"),
            ("phase list", {"release_id": "v-new", "phase": []}, "Некорректный журнал live-операции"),
            ("unknown phase", {"release_id": "v-new", "phase": "unknown"}, "Некорректный журнал live-операции"),
            (
                "to_slot mismatch",
                {
                    "release_id": "v-new", "from_slot": "b", "from_release_id": "v-old",
                    "to_slot": "a", "phase": "committing",
                },
                "Некорректный журнал live-операции",
            ),
            (
                "invalid from_release_id",
                {
                    "release_id": "v-new", "from_slot": "a", "from_release_id": "invalid id",
                    "to_slot": "b", "phase": "committing",
                },
                "Некорректный журнал live-операции",
            ),
            (
                "from_slot list",
                {
                    "release_id": "v-new", "from_slot": [], "from_release_id": "v-old",
                    "to_slot": "b", "phase": "committing",
                },
                "Некорректный журнал live-операции",
            ),
            (
                "to_slot dict",
                {
                    "release_id": "v-new", "from_slot": "a", "from_release_id": "v-old",
                    "to_slot": {}, "phase": "rolling_back",
                },
                "Некорректный журнал live-операции",
            ),
            (
                "other release pending",
                {"release_id": "v-old", "phase": "switching"},
                "Незавершённая live-операция другого выпуска",
            ),
        ]
        for label, operation, message in cases:
            with self.subTest(label=label):
                self.downloads.clear()
                self.servers.clear()
                self.mirror_calls = 0
                self.checkout.reset_mock()
                self.persist.reset_mock()
                self.sync.reset_mock()
                (job / "report.json").unlink(missing_ok=True)
                content = operation if isinstance(operation, str) else json.dumps(operation)
                (self.root / "live-operation.json").write_text(content)
                with self.patches():
                    with self.assertRaisesRegex(MaintenanceBlocked, message):
                        deploy_live(self.args, self.root)
                self.assertEqual(self.mirror_calls, 0)
                self.assertEqual(self.downloads, [])
                self.checkout.assert_not_called()
                self.assertEqual(self.servers, [])
                self.persist.assert_not_called()
                self.sync.assert_not_called()
                self.assertFalse((job / "report.json").exists())

    def test_switched_state_requires_matching_draining_pair_before_download(self):
        cases = [
            ("self pair", "v-new", self.draining),
            ("other draining release", "v-other", self.draining),
            ("missing draining", "v-old", None),
            ("wrong draining slot", "v-old", {**self.draining, "slot": "b"}),
            ("wrong draining release", "v-old", {**self.draining, "release_id": "v-other"}),
            ("draining list", "v-old", []),
        ]
        for phase in ("committing", "rolling_back"):
            for label, from_release, draining in cases:
                with self.subTest(phase=phase, label=label):
                    self.write_state("v-new", "b", draining=draining)
                    write_json(
                        self.root / "live-operation.json",
                        {
                            "release_id": "v-new", "from_slot": "a",
                            "from_release_id": from_release, "to_slot": "b", "phase": phase,
                        },
                    )
                    self.downloads.clear()
                    self.mirror_calls = 0
                    self.servers.clear()
                    self.checkout.reset_mock()
                    self.persist.reset_mock()
                    self.sync.reset_mock()
                    with self.patches():
                        with self.assertRaisesRegex(MaintenanceBlocked, "Некорректный журнал live-операции"):
                            deploy_live(self.args, self.root)
                    self.assertEqual(self.mirror_calls, 0)
                    self.assertEqual(self.downloads, [])
                    self.assertEqual(self.servers, [])
                    self.checkout.assert_not_called()
                    self.persist.assert_not_called()
                    self.sync.assert_not_called()
                    self.assertFalse((self.root / "v-new" / "report.json").exists())

    def test_self_pair_operation_blocks_before_download(self):
        for phase in ("committing", "rolling_back"):
            with self.subTest(phase=phase):
                self.write_state()
                write_json(
                    self.root / "live-operation.json",
                    {
                        "release_id": "v-new", "from_slot": "a",
                        "from_release_id": "v-new", "to_slot": "b", "phase": phase,
                    },
                )
                self.downloads.clear()
                self.mirror_calls = 0
                self.servers.clear()
                self.checkout.reset_mock()
                self.persist.reset_mock()
                self.sync.reset_mock()
                with self.patches():
                    with self.assertRaisesRegex(MaintenanceBlocked, "Некорректный журнал live-операции"):
                        deploy_live(self.args, self.root)
                self.assertEqual(self.mirror_calls, 0)
                self.assertEqual(self.downloads, [])
                self.assertEqual(self.servers, [])
                self.checkout.assert_not_called()
                self.persist.assert_not_called()
                self.sync.assert_not_called()

    def test_corrupt_live_state_blocks_before_download(self):
        cases = [
            ("null", "null"),
            ("list", "[]"),
            ("string", '"x"'),
            ("slot list", '{"slot": []}'),
            ("release list", '{"slot": "a", "release_id": [], "images": {}}'),
            ("images list", '{"slot": "a", "release_id": "v-old", "images": []}'),
            ("invalid release id", '{"slot": "a", "release_id": "broken id", "images": {}}'),
        ]
        for prepare in (False, True):
            for label, content in cases:
                with self.subTest(prepare=prepare, label=label):
                    (self.root / "live-state.json").write_text(content)
                    self.downloads.clear()
                    self.mirror_calls = 0
                    self.servers.clear()
                    self.checkout.reset_mock()
                    self.persist.reset_mock()
                    self.sync.reset_mock()
                    message = "подготовлен" if prepare else "Некорректное состояние live-слота."
                    with self.patches():
                        with self.assertRaisesRegex(MaintenanceBlocked, message):
                            deploy_live(self.args, self.root, prepare=prepare)
                    self.assertEqual(self.mirror_calls, 0)
                    self.assertEqual(self.downloads, [])
                    self.assertEqual(self.servers, [])
                    self.checkout.assert_not_called()
                    self.persist.assert_not_called()
                    self.sync.assert_not_called()


    def test_zero_sessions_selects_maintenance_with_incompatible_pair_and_publishes(self):
        self.write_state()
        self.active_sessions = set()
        self.new["server"]["compatibility"]["databaseRevision"] = "rev2"
        self.new["server"]["compatibility"]["v2Topics"] = ["v2.client-events", "v2.new.topic"]
        with self.patches():
            deploy_live(self.args, self.root)
        self.assertEqual(self.downloads, [("v-old", self.mirror), ("v-new", self.mirror)])
        self.assertEqual(self.session_probes, 1)
        self.assertEqual(self.session_probe_images, [self.old["server"]["images"]])
        self.assertEqual(self.servers[0].calls, [("maintenance_live", "v-new")])
        self.checkout.assert_called_once()
        self.assert_published("v-new")

    def test_active_sessions_select_rolling_for_compatible_pair(self):
        self.write_state()
        with self.patches():
            deploy_live(self.args, self.root)
        self.assertEqual(self.servers[0].calls, [("update_live", "v-new")])
        self.assertEqual(self.backend.ready_checks, 1)
        self.assert_published("v-new")

    def test_active_sessions_with_changed_revision_block_with_reason_without_mutations(self):
        self.write_state()
        self.new["server"]["compatibility"]["databaseRevision"] = "rev2"
        with self.patches():
            with self.assertRaisesRegex(
                MaintenanceBlocked, "Live deployment requires unchanged database revision"
            ):
                deploy_live(self.args, self.root)
        self.assertEqual(self.downloads, [("v-old", self.mirror), ("v-new", self.mirror)])
        self.checkout.assert_not_called()
        self.assertEqual(self.servers, [])
        self.persist.assert_not_called()
        self.sync.assert_not_called()
        self.assertFalse((self.root / "v-new").exists())
        self.assertEqual(
            json.loads((self.root / "live-state.json").read_bytes())["release_id"], "v-old"
        )

    def test_pending_operation_uses_update_live_not_maintenance(self):
        self.write_state()
        self.active_sessions = set()
        write_json(
            self.root / "live-operation.json",
            {"release_id": "v-new", "from_slot": "a", "from_release_id": "v-old",
             "to_slot": "b", "phase": "rolling_back"},
        )
        with self.patches():
            deploy_live(self.args, self.root)
        self.assertEqual(self.session_probes, 0)
        self.assertEqual(self.servers[0].calls, [("update_live", "v-new")])
        self.assert_published("v-new")


class RequestedDeploymentModeTests(unittest.TestCase):
    def test_requested_deployment_passes_live_mode_flags_to_release_cli(self):
        """
        Проверяет, что polling-скрипт передаёт выбранный режим live/подготовки
        или независимый режим в deploy-release.py и запрещает обе live-опции сразу.
        """
        module = runpy.run_path(str(Path(__file__).with_name("run-requested-deployment.py")))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "github-token.json").write_text(json.dumps({"access_token": "token"}))
            version = "commit-" + "a" * 40

            def collect(request, deploy_fn):
                deploy_fn(version)
                return True

            common = [
                "--config-dir", str(root), "--backend", "http://127.0.0.1:8100",
                "--dockhand", "http://127.0.0.1:9000",
            ]
            for extra, mode in (([], "--independent"), (["--live"], "--live"),
                                (["--prepare-live"], "--prepare-live")):
                with self.subTest(mode=mode):
                    run = Mock(return_value=subprocess.CompletedProcess([], 0))
                    with (
                        patch.dict(module["main"].__globals__, {
                            "private_json": lambda path: {"access_token": "token"},
                            "run_latest": collect,
                            "subprocess": types.SimpleNamespace(run=run),
                        }),
                        patch("os.umask"),
                        patch("sys.argv", ["run-requested-deployment.py", *common, *extra]),
                    ):
                        self.assertEqual(module["main"](), 0)
                    command = run.call_args.args[0]
                    self.assertEqual(command[2], mode)
                    self.assertEqual(command[command.index("--release-id") + 1], version)
            with (
                patch.dict(module["main"].__globals__, {
                    "private_json": lambda path: {"access_token": "token"}
                }),
                patch("os.umask"),
                patch("sys.argv", ["run-requested-deployment.py", *common, "--live", "--prepare-live"]),
            ):
                with self.assertRaises(SystemExit) as error:
                    module["main"]()
                self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
