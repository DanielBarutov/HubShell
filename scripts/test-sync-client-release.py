"""Resumable policy publication and Docker image matching; Docker/HTTP boundaries are simulated."""

import copy
import json
import runpy
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from client_release import COMPONENTS, IMAGE_ROOT

module = runpy.run_path(str(Path(__file__).with_name("sync-client-release.py")))
publish = module["publish_assignment"]
require_bundle = module["require_running_bundle"]


class Backend:
    def __init__(self):
        self.policy = None
        self.posts = []
        self.lost = False
        self.ready = True
        self.concurrent = False

    def request(self, method, path, body=None):
        if path == "/health/ready":
            return {"status": "ready" if self.ready else "unavailable"}
        if method == "POST":
            self.posts.append(copy.deepcopy(body))
            self.policy = {
                **body,
                "executable_sha256": "a" * 64,
                "accepted_release_ids": sorted(
                    set([body["release_id"], *body["accepted_release_ids"]])
                ),
            }
            result = copy.deepcopy(self.policy)
            if self.concurrent:
                self.policy["operation_id"] = str(uuid.uuid4())
            if self.lost:
                self.lost = False
                raise ConnectionResetError("response lost")
            return result
        return {"policy": copy.deepcopy(self.policy)}


class ClientSyncTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.backend = Backend()
        self.bundle = {
            "client": {
                "releaseId": "v-new",
                "components": [{"name": "gui", "fileName": "HubShell.exe", "sha256": "a" * 64}],
            },
            "server": {
                "images": {
                    f"HUBSHELL_{key}_IMAGE": f"{IMAGE_ROOT}/{name}@sha256:{'a' * 64}"
                    for key, name in COMPONENTS.items()
                }
            },
        }

    def tearDown(self):
        self.temporary.cleanup()

    def test_publication_is_idempotent_and_records_compatibility(self):
        """Повтор не создаёт новую policy, совместимость и подтверждённый journal сохраняются."""
        first = publish(self.backend, self.bundle, self.root, ["v-old"])
        self.assertEqual(publish(self.backend, self.bundle, self.root, ["v-old"]), first)
        self.assertEqual(len(self.backend.posts), 1)
        self.assertEqual(first["accepted_release_ids"], ["v-new", "v-old"])
        self.assertTrue(json.loads((self.root / "assignment.json").read_bytes())["published"])

    def test_lost_response_resumes_without_duplicate_policy(self):
        """Потеря ответа не приводит к другому назначению при повторном запуске."""
        self.backend.lost = True
        with self.assertRaises(ConnectionResetError):
            publish(self.backend, self.bundle, self.root, [])
        saved = json.loads((self.root / "assignment.json").read_bytes())
        self.assertFalse(saved["published"])
        result = publish(self.backend, self.bundle, self.root, [])
        self.assertEqual(result["operation_id"], saved["operation_id"])
        self.assertEqual(len(self.backend.posts), 1)

    def test_previous_verified_release_survives_lost_response(self):
        self.backend.policy = {
            "release_id": "v-previous",
            "executable_sha256": "b" * 64,
            "accepted_release_ids": ["v-previous", "v-obsolete"],
        }
        mirror = self.root / "mirror"
        key = self.root / "trusted.pem"
        self.backend.lost = True
        verified = {"client": {"components": [{"name": "gui", "sha256": "b" * 64}]}}
        with patch.dict(publish.__globals__, {"verify_bundle": unittest.mock.Mock(return_value=verified)}):
            with self.assertRaises(ConnectionResetError):
                publish(self.backend, self.bundle, self.root, [], mirror=mirror, public_key=key)
            retry = publish(self.backend, self.bundle, self.root, [], mirror=mirror, public_key=key)
        self.assertEqual(len(self.backend.posts), 1)
        self.assertEqual(retry["accepted_release_ids"], ["v-new", "v-obsolete", "v-previous"])

    def test_schema1_previous_release_is_retained(self):
        """Предыдущий schema-1 релиз в зеркале считается совместимым."""
        self.backend.policy = {
            "release_id": "v-previous",
            "executable_sha256": "b" * 64,
            "accepted_release_ids": ["v-previous"],
        }
        verified = {
            "client": {
                "schemaVersion": 1,
                "releaseId": "v-previous",
                "runtime": "win-x64",
                "commit": "a" * 40,
                "executableName": "HubShell.exe",
                "executableSha256": "b" * 64,
                "executableBytes": 4096,
                "archiveSha256": "c" * 64,
                "archiveBytes": 5000,
                "minUpdaterProtocol": 1,
                "maxUpdaterProtocol": 1,
                "minBackendProtocol": 1,
                "maxBackendProtocol": 1,
            }
        }
        with patch.dict(
            publish.__globals__,
            {"verify_bundle": unittest.mock.Mock(return_value=verified)},
        ):
            result = publish(
                self.backend,
                self.bundle,
                self.root,
                [],
                mirror=self.root / "mirror",
                public_key=self.root / "trusted.pem",
            )
        self.assertEqual(result["accepted_release_ids"], ["v-new", "v-previous"])
        saved = json.loads((self.root / "assignment.json").read_bytes())
        self.assertEqual(saved["previous_release_id"], "v-previous")

    def test_existing_accepted_releases_are_preserved_when_target_changes(self):
        """Старые принятые release_id не выпадают из policy при следующем деплое."""
        self.backend.policy = {
            "release_id": "v-previous",
            "executable_sha256": "b" * 64,
            "accepted_release_ids": ["v-previous", "v-older"],
        }
        result = publish(self.backend, self.bundle, self.root, ["v-cli"])
        self.assertEqual(
            result["accepted_release_ids"], ["v-cli", "v-new", "v-older", "v-previous"]
        )
        self.assertEqual(publish(self.backend, self.bundle, self.root, ["v-cli"]), result)

    def test_more_than_32_compatible_releases_is_rejected(self):
        self.backend.policy = {
            "release_id": "v-previous",
            "executable_sha256": "b" * 64,
            "accepted_release_ids": [f"v-{index:02d}" for index in range(31)],
        }
        result = publish(self.backend, self.bundle, self.root, [])
        self.assertEqual(len(result["accepted_release_ids"]), 32)
        with self.assertRaisesRegex(ValueError, "Too many compatible releases"):
            publish(self.backend, self.bundle, self.root, ["v-extra"])

    def test_previous_invalid_or_different_bundle_is_not_retained(self):
        for verification in (
            unittest.mock.Mock(side_effect=ValueError("incompatible protocol")),
            unittest.mock.Mock(
                return_value={"client": {"components": [{"name": "gui", "sha256": "c" * 64}]}}
            ),
        ):
            with self.subTest(verification=verification):
                self.backend.policy = {
                    "release_id": "v-previous",
                    "executable_sha256": "b" * 64,
                    "accepted_release_ids": ["v-previous"],
                }
                with patch.dict(publish.__globals__, {"verify_bundle": verification}):
                    result = publish(
                        self.backend, self.bundle, self.root, [],
                        mirror=self.root / "mirror", public_key=self.root / "trusted.pem",
                    )
                self.assertEqual(result["accepted_release_ids"], ["v-new", "v-previous"])
                saved = json.loads((self.root / "assignment.json").read_bytes())
                self.assertIsNone(saved["previous_release_id"])

    def test_release_without_gui_component_is_rejected_before_assignment(self):
        self.bundle["client"]["components"] = []
        with self.assertRaisesRegex(ValueError, "no gui"):
            publish(self.backend, self.bundle, self.root, [])
        self.assertEqual(self.backend.posts, [])
        self.assertFalse((self.root / "assignment.json").exists())

    def test_unhealthy_backend_never_publishes(self):
        """Неготовый backend не получает назначение и не создаёт journal успешной доставки."""
        self.backend.ready = False
        with self.assertRaises(ValueError):
            publish(self.backend, self.bundle, self.root, [])
        self.assertEqual(self.backend.posts, [])
        self.assertFalse((self.root / "assignment.json").exists())

    def test_pending_assignment_cannot_change_compatibility(self):
        """Неподтверждённый journal нельзя подменить другим списком совместимости."""
        self.backend.lost = True
        with self.assertRaises(ConnectionResetError):
            publish(self.backend, self.bundle, self.root, [])
        self.backend.policy = None
        with self.assertRaises(ValueError, msg="Pending compatibility cannot be replaced"):
            publish(self.backend, self.bundle, self.root, ["v-old"])

    def test_concurrent_policy_change_is_not_marked_published(self):
        """Конкурентная смена policy не записывается как успешная публикация."""
        self.backend.concurrent = True
        with self.assertRaises(ValueError):
            publish(self.backend, self.bundle, self.root, [])
        self.assertFalse(json.loads((self.root / "assignment.json").read_bytes())["published"])

    def containers(self):
        services = {
            "backend-http": "BACKEND",
            "backend-grpc": "BACKEND",
            "frontend": "FRONTEND",
            "steam-guest-server": "STEAM_GUEST",
        }
        return [
            {
                "Config": {
                    "Image": self.bundle["server"]["images"][f"HUBSHELL_{component}_IMAGE"],
                    "Labels": {"com.docker.compose.service": name},
                },
                "Image": component,
                "State": {"Running": True, "Health": {"Status": "healthy"}},
            }
            for name, component in services.items()
        ]

    def image(self, *args):
        return [
            {
                "RepoDigests": [self.bundle["server"]["images"][f"HUBSHELL_{args[-1]}_IMAGE"]],
                "Config": {"Labels": {"io.hubshell.release-id": "v-new"}},
            }
        ]

    def test_only_running_images_from_signed_release_are_accepted(self):
        """Смешанные, нездоровые и неполные стеки не разрешают раздачу клиентского выпуска."""
        containers = self.containers()
        with patch.dict(require_bundle.__globals__, docker_json=self.image):
            require_bundle(containers, self.bundle)
            for problem in ("unhealthy", "wrong_component", "missing", "unsigned"):
                changed = copy.deepcopy(containers)
                if problem == "unhealthy":
                    changed[0]["State"]["Health"]["Status"] = "unhealthy"
                elif problem == "wrong_component":
                    changed[0]["Config"]["Image"] = changed[-1]["Config"]["Image"]
                elif problem == "missing":
                    changed.pop()
                else:
                    changed[0]["Config"]["Image"] = "backend:latest"
                with self.subTest(problem=problem), self.assertRaises(ValueError):
                    require_bundle(changed, self.bundle)

    def test_historical_migration_and_oneoff_containers_do_not_block_current_stack(self):
        """Завершённая миграция и прежний oneoff не подменяют образ действующего приложения."""
        containers = self.containers()
        for labels in (
            {"com.docker.compose.service": "backend-migrate"},
            {"com.docker.compose.service": "worker", "com.docker.compose.oneoff": "True"},
        ):
            containers.append(
                {
                    "Config": {
                        "Image": f"{IMAGE_ROOT}/backend@sha256:{'b' * 64}",
                        "Labels": labels,
                    },
                    "Image": "historical",
                    "State": {"Running": False},
                }
            )
        with patch.dict(require_bundle.__globals__, docker_json=self.image):
            require_bundle(containers, self.bundle)

    def test_changed_image_digest_or_release_label_is_rejected(self):
        """Фактический image ID должен совпадать с digest и меткой выпуска."""
        for image in (
            {"RepoDigests": [], "Config": {"Labels": {"io.hubshell.release-id": "v-new"}}},
            {
                "RepoDigests": list(self.bundle["server"]["images"].values()),
                "Config": {"Labels": {"io.hubshell.release-id": "v-other"}},
            },
        ):
            with patch.dict(
                require_bundle.__globals__, docker_json=lambda *args, result=image: [result]
            ):
                with self.assertRaises(ValueError):
                    require_bundle(self.containers(), self.bundle)

    def test_running_server_uses_image_label_and_actual_mirror_mount(self):
        """Версия берётся из image label, зеркало — из фактического mount backend."""
        import subprocess

        containers = self.containers()
        containers[0]["Mounts"] = [
            {"Destination": "/var/lib/hubshell/client-releases", "Source": str(self.root)}
        ]
        images = self.image("BACKEND")
        calls = []

        def inspect(*args):
            calls.append(args)
            return containers if args[0] == "inspect" else images

        discover = module["running_server"]
        with (
            patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout="a b")),
            patch.dict(discover.__globals__, docker_json=inspect),
        ):
            version, mirror, values = discover()
        self.assertEqual((version, mirror), ("v-new", self.root))
        self.assertEqual(values, containers)
        self.assertEqual(calls[0], ("inspect", "a", "b"))

    def test_server_change_during_download_prevents_publication(self):
        """Смена запущенного сервера во время скачивания не публикует старый target."""
        main = module["main"]
        observations = iter([("v-new", self.root, []), ("v-another", self.root, [])])
        checked = []
        with (
            patch(
                "sys.argv",
                [
                    "sync",
                    "--public-key",
                    str(self.root / "key.pem"),
                    "--job-root",
                    str(self.root / "jobs"),
                    "--token-file",
                    str(self.root / "token.json"),
                ],
            ),
            patch.dict(
                main.__globals__,
                running_server=lambda live_state=None: next(observations),
                download_release=lambda *args: self.bundle,
                require_running_bundle=lambda *args: checked.append("checked"),
            ),self.assertRaises(ValueError)
        ):
            main()
        self.assertEqual(checked, [])
        self.assertFalse((self.root / "jobs/v-new/assignment.json").exists())

    def slot_containers(self, slot="b"):
        services = {
            "backend-http": "BACKEND",
            "backend-grpc": "BACKEND",
            "frontend": "FRONTEND",
            "steam-guest-server": "STEAM_GUEST",
        }
        result = []
        for name, component in services.items():
            container = {
                "Config": {
                    "Image": self.bundle["server"]["images"][f"HUBSHELL_{component}_IMAGE"],
                    "Labels": {"com.docker.compose.service": f"{name}-{slot}"},
                },
                "Image": component,
                "State": {"Running": True, "Health": {"Status": "healthy"}},
            }
            if name == "backend-http":
                container["Mounts"] = [
                    {"Destination": "/var/lib/hubshell/client-releases", "Source": str(self.root)}
                ]
            result.append(container)
        return result

    def write_live_state(self, slot="b"):
        path = self.root / "live-state.json"
        path.write_text(json.dumps({"schemaVersion": 1, "slot": slot, "release_id": "v-new"}))
        return path

    def test_live_mode_uses_active_slot_and_ignores_legacy_and_drain(self):
        """Остановленный legacy и дренажный слот -a не мешают синхронизации активного -b."""
        import subprocess

        old_image = f"{IMAGE_ROOT}/backend@sha256:{'b' * 64}"
        containers = [
            {
                "Config": {
                    "Image": "backend:latest",
                    "Labels": {"com.docker.compose.service": name},
                },
                "Image": "legacy",
                "State": {"Running": False, "Health": {"Status": "unhealthy"}},
            }
            for name in ("backend-http", "backend-grpc", "frontend", "steam-guest-server")
        ]
        containers.extend(
            {
                "Config": {
                    "Image": old_image,
                    "Labels": {"com.docker.compose.service": f"{name}-a"},
                },
                "Image": "drain",
                "State": {"Running": True, "Health": {"Status": "healthy"}},
            }
            for name in ("backend-http", "backend-grpc", "frontend", "steam-guest-server")
        )
        containers.extend(self.slot_containers("b"))
        state = self.write_live_state("b")
        calls = []

        def inspect(*args):
            calls.append(args)
            return containers if args[0] == "inspect" else self.image(args[-1])

        discover = module["running_server"]
        with (
            patch(
                "subprocess.run",
                return_value=subprocess.CompletedProcess([], 0, stdout=" ".join("c" * 12 for _ in containers)),
            ),
            patch.dict(discover.__globals__, docker_json=inspect),
        ):
            version, mirror, values = discover(state)
        self.assertEqual((version, mirror), ("v-new", self.root))
        self.assertEqual(values, containers)
        self.assertEqual(calls[0][0], "inspect")
        with patch.dict(require_bundle.__globals__, docker_json=self.image):
            require_bundle(values, self.bundle, "b")

    def test_live_bundle_rejects_wrong_unhealthy_or_missing_active_service(self):
        """Ошибки сервисов активного слота блокируют публикацию."""
        for problem in ("wrong_image", "unhealthy", "missing", "unapproved"):
            with self.subTest(problem=problem):
                containers = self.slot_containers("b") + self.slot_containers("a")
                if problem == "wrong_image":
                    containers[0]["Config"]["Image"] = f"{IMAGE_ROOT}/backend@sha256:{'b' * 64}"
                elif problem == "unhealthy":
                    containers[2]["State"]["Health"]["Status"] = "unhealthy"
                elif problem == "missing":
                    containers.pop(3)
                else:
                    containers[0]["Config"]["Image"] = "backend:latest"
                with patch.dict(require_bundle.__globals__, docker_json=self.image):
                    with self.assertRaises(ValueError):
                        require_bundle(containers, self.bundle, "b")

    def test_live_state_rejects_symlink_bad_json_and_invalid_slot(self):
        """Симлинк и невалидное состояние не допускаются."""
        discover = module["running_server"]
        state = self.write_live_state("b")
        link = self.root / "live-link.json"
        link.symlink_to(state)
        with self.assertRaisesRegex(ValueError, "symlink"):
            discover(link)
        for content in ("{broken", "{}", '{"slot": "c"}', "[]"):
            state.write_text(content)
            with self.subTest(content=content), self.assertRaises(ValueError):
                discover(state)
        state.unlink()
        with self.assertRaises(ValueError):
            discover(state)

    def test_main_with_live_state_publishes_active_slot_release(self):
        """main с --live-state передаёт состояние в discovery и проверку бандла."""
        state = self.write_live_state("b")
        main = module["main"]
        observed = []
        checked = []

        def discover(live_state):
            observed.append(live_state)
            return "v-new", self.root, []

        def check(containers, bundle, slot=None):
            checked.append(slot)

        with (
            patch(
                "sys.argv",
                [
                    "sync",
                    "--public-key", str(self.root / "key.pem"),
                    "--job-root", str(self.root / "jobs"),
                    "--token-file", str(self.root / "token.json"),
                    "--live-state", str(state),
                ],
            ),
            patch.dict(
                main.__globals__,
                running_server=discover,
                download_release=lambda *args: self.bundle,
                require_running_bundle=check,
                publish_mirror_key=lambda *args: None,
                JsonApi=lambda *args, **kwargs: self.backend,
            ),
        ):
            self.assertEqual(main(), 0)
        self.assertEqual(observed, [state, state])
        self.assertEqual(checked, ["b"])
        self.assertEqual(self.backend.policy["release_id"], "v-new")
        self.assertTrue(json.loads((self.root / "jobs/v-new/assignment.json").read_bytes())["published"])


if __name__ == "__main__":
    unittest.main()
