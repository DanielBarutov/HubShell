"""Real signature/archive checks and atomic mirror publication without GitHub access."""

import hashlib
import io
import json
import runpy
import subprocess
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest.mock import patch

from client_release import (
    COMPONENTS,
    IMAGE_ROOT,
    LIMITS,
    MAX_RELEASE_BYTES,
    download_release,
    gui_component,
    parse_images,
    publish_mirror_key,
    verify_bundle,
)


class ClientReleaseTests(unittest.TestCase):
    def setUp(self):
        scripts = Path(__file__).resolve().parent
        packaging = runpy.run_path(str(scripts / "test-build-client-release.py"))
        self.fixture = packaging["ReleasePackagingTests"]()
        self.fixture.setUp()
        self.fixture.build()
        self.directory = self.fixture.output
        self.key = self.directory / "release-public-key.pem"
        self.mirror = self.fixture.root / "mirror"
        (self.directory / "images.env").write_text(
            "".join(
                f"HUBSHELL_{component}_IMAGE={IMAGE_ROOT}/{name}@sha256:{'a' * 64}\n"
                for component, name in COMPONENTS.items()
            )
        )
        runpy.run_path(str(scripts / "sign-server-release.py"))["sign_server_release"](
            self.directory, self.fixture.key
        )

    def tearDown(self):
        self.fixture.tearDown()

    def resign(self, name):
        subprocess.run(
            [
                "openssl",
                "dgst",
                "-sha256",
                "-sign",
                str(self.fixture.key),
                "-out",
                str(self.directory / (name + ".sig")),
                str(self.directory / name),
            ],
            capture_output=True,
            check=True,
        )

    def response(self, request, timeout):
        self.assertEqual(timeout, 30)
        self.assertTrue(
            request.full_url.startswith(
                "https://github.com/DanielBarutov/HubShell/releases/download/v2.4.0/"
            )
        )
        response = io.BytesIO((self.directory / request.full_url.rsplit("/", 1)[1]).read_bytes())
        response.url = request.full_url
        return response

    def rewrite_client(self, mutate):
        path = self.directory / "release.json"
        manifest = json.loads(path.read_bytes())
        mutate(manifest)
        path.write_text(json.dumps(manifest))
        self.resign("release.json")

    def archive_entries(self):
        with zipfile.ZipFile(self.directory / "HubShell.zip") as archive:
            return [(name, archive.read(name)) for name in archive.namelist()]

    def write_archive(self, entries):
        archive_path = self.directory / "HubShell.zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            for name, contents in entries:
                archive.writestr(name, contents)
        manifest = json.loads((self.directory / "release.json").read_bytes())
        manifest["archiveBytes"] = archive_path.stat().st_size
        manifest["archiveSha256"] = hashlib.sha256(archive_path.read_bytes()).hexdigest()
        (self.directory / "release.json").write_text(json.dumps(manifest))
        self.resign("release.json")

    def make_schema1(self):
        exe_entries = [entry for entry in self.archive_entries() if entry[0] == "HubShell.exe"]
        self.write_archive(exe_entries)
        manifest = json.loads((self.directory / "release.json").read_bytes())
        gui = manifest["components"][0]
        schema1 = {
            "schemaVersion": 1,
            "releaseId": "v2.4.0",
            "runtime": "win-x64",
            "commit": manifest["commit"],
            "executableName": "HubShell.exe",
            "executableSha256": gui["sha256"],
            "executableBytes": gui["bytes"],
            "archiveSha256": manifest["archiveSha256"],
            "archiveBytes": manifest["archiveBytes"],
            "minUpdaterProtocol": 1,
            "maxUpdaterProtocol": 1,
            "minBackendProtocol": 1,
            "maxBackendProtocol": 1,
        }
        (self.directory / "release.json").write_text(json.dumps(schema1))
        self.resign("release.json")
        return schema1

    def assert_rejected(self, mutate):
        original = {
            name: (self.directory / name).read_bytes()
            for name in ("release.json", "release.json.sig", "HubShell.zip")
        }
        try:
            mutate()
            with self.assertRaises(ValueError):
                verify_bundle(self.directory, "v2.4.0", self.key)
        finally:
            for name, contents in original.items():
                (self.directory / name).write_bytes(contents)

    def test_verified_mirror_becomes_visible_only_after_all_files_are_downloaded(self):
        def download(request, timeout):
            self.assertFalse((self.mirror / "v2.4.0").exists())
            return self.response(request, timeout)

        with patch("urllib.request.urlopen", side_effect=download) as transport:
            result = download_release("v2.4.0", self.mirror, self.key)
        self.assertEqual(transport.call_count, len(LIMITS))
        final = self.mirror / "v2.4.0"
        self.assertEqual(set(path.name for path in final.iterdir()), set(LIMITS))
        self.assertEqual(verify_bundle(final, "v2.4.0", self.key), result)
        with patch("urllib.request.urlopen") as transport:
            self.assertEqual(download_release("v2.4.0", self.mirror, self.key), result)
            transport.assert_not_called()

    def test_incomplete_download_never_exposes_release_directory(self):
        def download(request, timeout):
            if request.full_url.endswith("HubShell.zip"):
                raise urllib.error.URLError("interrupted")
            return self.response(request, timeout)

        with patch("urllib.request.urlopen", side_effect=download):
            with self.assertRaises(urllib.error.URLError):
                download_release("v2.4.0", self.mirror, self.key)
        self.assertEqual(list(self.mirror.iterdir()), [])

    def test_client_manifest_schema2_and_component_subset_helper(self):
        bundle = verify_bundle(self.directory, "v2.4.0", self.key)
        self.assertEqual(bundle["client"]["schemaVersion"], 2)
        self.assertEqual(
            [component["name"] for component in bundle["client"]["components"]],
            ["gui", "watchdog"],
        )
        self.assertEqual(gui_component(bundle["client"])["fileName"], "HubShell.exe")
        with self.assertRaises(ValueError):
            gui_component({"components": [{"name": "watchdog"}]})

    def test_schema1_previous_release_bundle_and_gui_component_are_accepted(self):
        schema1 = self.make_schema1()
        bundle = verify_bundle(self.directory, "v2.4.0", self.key)
        self.assertEqual(bundle["client"]["schemaVersion"], 1)
        self.assertEqual(
            gui_component(bundle["client"]),
            {
                "name": "gui",
                "fileName": "HubShell.exe",
                "sha256": schema1["executableSha256"],
                "bytes": schema1["executableBytes"],
            },
        )
        with self.assertRaises(ValueError):
            gui_component({**schema1, "executableSha256": "bad"})
        with self.assertRaises(ValueError):
            gui_component({key: value for key, value in schema1.items() if key != "executableBytes"})
        with self.assertRaises(ValueError):
            gui_component({**schema1, "components": []})

    def test_signed_invalid_schema1_client_metadata_is_rejected(self):
        self.make_schema1()
        cases = {
            "missing_executable_sha256": lambda manifest: manifest.pop("executableSha256"),
            "missing_executable_bytes": lambda manifest: manifest.pop("executableBytes"),
            "wrong_executable_name": lambda manifest: manifest.update(executableName="Other.exe"),
            "wrong_executable_sha256": lambda manifest: manifest.update(executableSha256="0" * 64),
            "zero_executable_bytes": lambda manifest: manifest.update(executableBytes=0),
            "huge_executable_bytes": lambda manifest: manifest.update(
                executableBytes=MAX_RELEASE_BYTES + 1
            ),
            "wrong_runtime": lambda manifest: manifest.update(runtime="win-arm64"),
            "wrong_release": lambda manifest: manifest.update(releaseId="v-other"),
            "invalid_commit": lambda manifest: manifest.update(commit="bad"),
            "invalid_archive_sha256": lambda manifest: manifest.update(archiveSha256="bad"),
            "zero_archive_bytes": lambda manifest: manifest.update(archiveBytes=0),
            "invalid_updater_range": lambda manifest: manifest.update(
                minUpdaterProtocol=2, maxUpdaterProtocol=1
            ),
            "invalid_backend_range": lambda manifest: manifest.update(
                minBackendProtocol=0, maxBackendProtocol=1
            ),
            "components_present": lambda manifest: manifest.update(components=[]),
            "unknown_schema": lambda manifest: manifest.update(schemaVersion=3),
        }
        for label, mutate in cases.items():
            with self.subTest(label=label):
                self.assert_rejected(lambda mutate=mutate: self.rewrite_client(mutate))

    def test_schema1_archive_must_contain_only_gui_executable_with_matching_hash(self):
        self.make_schema1()
        entries = self.archive_entries()
        for label, archive in (
            ("extra_entry", [*entries, ("HubShell.Watchdog.exe", entries[0][1])]),
            ("changed_executable", [("HubShell.exe", b"changed")]),
        ):
            with self.subTest(label=label):
                self.assert_rejected(lambda archive=archive: self.write_archive(archive))

    def test_watchdog_only_bundle_is_verified_but_has_no_gui_component(self):
        watchdog = [
            entry for entry in self.archive_entries() if entry[0] == "HubShell.Watchdog.exe"
        ]
        self.write_archive(watchdog)
        self.rewrite_client(
            lambda manifest: manifest.update(
                components=[
                    component
                    for component in manifest["components"]
                    if component["name"] == "watchdog"
                ]
            )
        )
        bundle = verify_bundle(self.directory, "v2.4.0", self.key)
        self.assertEqual(
            [component["name"] for component in bundle["client"]["components"]], ["watchdog"]
        )
        with self.assertRaisesRegex(ValueError, "no gui"):
            gui_component(bundle["client"])

    def test_signed_but_invalid_component_and_protocol_metadata_is_rejected(self):
        def duplicate_components(manifest):
            manifest["components"].append(dict(manifest["components"][0]))

        cases = {
            "missing_components": lambda manifest: manifest.pop("components"),
            "empty_components": lambda manifest: manifest.update(components=[]),
            "duplicate_components": duplicate_components,
            "unknown_component": lambda manifest: manifest["components"][0].update(
                name="server"
            ),
            "wrong_file_name": lambda manifest: manifest["components"][0].update(
                fileName="Other.exe"
            ),
            "wrong_component_hash": lambda manifest: manifest["components"][0].update(
                sha256="0" * 64
            ),
            "wrong_component_bytes": lambda manifest: manifest["components"][0].update(
                bytes=1
            ),
            "invalid_component_protocol": lambda manifest: manifest["components"][0].update(
                protocol=0
            ),
            "invalid_component_peer_range": lambda manifest: manifest["components"][0].update(
                minPeerProtocol=2, maxPeerProtocol=1
            ),
            "incompatible_gui_requirement": lambda manifest: manifest["components"][0].update(
                minPeerProtocol=2, maxPeerProtocol=2
            ),
            "incompatible_watchdog_requirement": lambda manifest: manifest["components"][1].update(
                minPeerProtocol=2, maxPeerProtocol=2
            ),
            "invalid_updater_protocol": lambda manifest: manifest.update(
                minUpdaterProtocol=3, maxUpdaterProtocol=2
            ),
            "zero_backend_protocol": lambda manifest: manifest.update(
                minBackendProtocol=0, maxBackendProtocol=1
            ),
            "schema_one": lambda manifest: manifest.update(schemaVersion=1),
            "invalid_commit": lambda manifest: manifest.update(commit="bad"),
        }
        for label, mutate in cases.items():
            with self.subTest(label=label):
                self.assert_rejected(lambda mutate=mutate: self.rewrite_client(mutate))

    def test_signed_invalid_archive_content_and_metadata_is_rejected(self):
        entries = self.archive_entries()

        def write(entries):
            self.write_archive(entries)

        cases = {
            "extra_archive_entry": lambda: write([*entries, ("extra.txt", b"extra")]),
            "missing_archive_entry": lambda: write(entries[:1]),
            "reordered_archive_entries": lambda: write(list(reversed(entries))),
            "changed_archive_entry": lambda: write(
                [(name, b"changed" if name == "HubShell.exe" else contents) for name, contents in entries]
            ),
            "wrong_archive_hash": lambda: self.rewrite_client(
                lambda manifest: manifest.update(archiveSha256="0" * 64)
            ),
            "wrong_archive_bytes": lambda: self.rewrite_client(
                lambda manifest: manifest.update(archiveBytes=1)
            ),
        }
        for label, mutate in cases.items():
            with self.subTest(label=label):
                self.assert_rejected(mutate)

    def test_corrupt_zip_and_untrusted_signature_are_rejected(self):
        archive = self.directory / "HubShell.zip"
        archive.write_bytes(archive.read_bytes() + b"changed")
        with self.assertRaises(ValueError):
            verify_bundle(self.directory, "v2.4.0", self.key)
        signature = self.directory / "server-release.json.sig"
        signature.write_bytes(b"wrong signature")
        with self.assertRaises(subprocess.CalledProcessError):
            verify_bundle(self.directory, "v2.4.0", self.key)

    def test_signed_server_manifest_cannot_mix_commit_or_mutable_foreign_images(self):
        path = self.directory / "server-release.json"
        original = json.loads(path.read_bytes())
        for change in (
            {"commit": "b" * 40},
            {"images": {**original["images"], "HUBSHELL_BACKEND_IMAGE": "ubuntu:latest"}},
            {"releaseId": "v-other"},
        ):
            with self.subTest(change=change):
                path.write_text(json.dumps({**original, **change}))
                self.resign(path.name)
                with self.assertRaises(ValueError):
                    verify_bundle(self.directory, "v2.4.0", self.key)

    def test_image_environment_is_parsed_without_shell_or_extra_keys(self):
        original = (self.directory / "images.env").read_text()
        self.assertEqual(len(parse_images(original)), 3)
        for suffix in ("X=$(touch unwanted)\n", original.splitlines()[0] + "\n"):
            with self.assertRaises(ValueError):
                parse_images(original + suffix)
        with self.assertRaises(ValueError):
            parse_images(original.replace("@sha256:" + "a" * 64, ":latest"))

    def test_mirror_key_uses_only_pinned_source_and_refuses_rotation(self):
        """Backend получает закреплённый ключ; повтор безопасен, тихая ротация запрещена."""
        self.mirror.mkdir()
        publish_mirror_key(self.mirror, self.key)
        publish_mirror_key(self.mirror, self.key)
        trusted = self.mirror / "trusted-public-key.pem"
        self.assertEqual(trusted.read_bytes(), self.key.read_bytes())
        original = trusted.read_bytes()
        foreign = self.fixture.root / "foreign.pem"
        foreign.write_bytes(b"another pinned key")
        with self.assertRaises(ValueError):
            publish_mirror_key(self.mirror, foreign)
        self.assertEqual(trusted.read_bytes(), original)
        self.assertEqual(set(path.name for path in self.mirror.iterdir()), {trusted.name})

    def test_mirror_key_cannot_follow_existing_link(self):
        """Ссылка вместо закреплённого ключа не читается и не заменяет чужой файл."""
        self.mirror.mkdir()
        destination = self.mirror / "trusted-public-key.pem"
        destination.symlink_to(self.key)
        with self.assertRaises(ValueError):
            publish_mirror_key(self.mirror, self.key)

    def test_unsafe_release_or_linked_mirror_is_rejected_without_network(self):
        with patch("urllib.request.urlopen") as transport:
            with self.assertRaises(ValueError):
                download_release("../escape", self.mirror, self.key)
            self.mirror.symlink_to(self.directory, target_is_directory=True)
            with self.assertRaises(ValueError):
                download_release("v2.4.0", self.mirror, self.key)
            transport.assert_not_called()


if __name__ == "__main__":
    unittest.main()
