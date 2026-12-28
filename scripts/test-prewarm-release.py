"""Prewarm CLI checks with real signed bundles and fake GitHub/Docker boundaries."""

import contextlib
import io
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from client_release import COMPONENTS, IMAGE_ROOT

SCRIPTS = Path(__file__).resolve().parent
SCRIPT = SCRIPTS / "prewarm-release.py"
LATEST_URL = "https://api.github.com/repos/DanielBarutov/HubShell/releases/latest"
TOKEN = "ghp_secret_token_value"


class FakeResponse(io.BytesIO):
    def __init__(self, data: bytes, url: str):
        super().__init__(data)
        self.url = url


class PrewarmReleaseTests(unittest.TestCase):
    def setUp(self):
        self.umask = os.umask(0o077)
        os.umask(self.umask)
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.mirror = self.root / "mirror"
        self.mirror.mkdir()
        self.version = "v2.4.0"
        self.token_file = self.root / "github-token"
        self.token_file.write_text(json.dumps({"access_token": TOKEN}))
        self.token_file.chmod(0o600)
        packaging = runpy.run_path(str(SCRIPTS / "test-build-client-release.py"))
        self.fixture = packaging["ReleasePackagingTests"]()
        self.fixture.setUp()
        self.fixture.build(self.version)
        self.artifacts = self.fixture.output
        (self.artifacts / "images.env").write_text(
            "".join(
                f"HUBSHELL_{component}_IMAGE={IMAGE_ROOT}/{name}@sha256:{'a' * 64}\n"
                for component, name in COMPONENTS.items()
            )
        )
        runpy.run_path(str(SCRIPTS / "sign-server-release.py"))["sign_server_release"](
            self.artifacts, self.fixture.key
        )
        self.public_key = self.artifacts / "release-public-key.pem"
        self.images = [
            f"{IMAGE_ROOT}/{name}@sha256:{'a' * 64}" for name in COMPONENTS.values()
        ]
        self.requests = []
        self.inspects = []
        self.pulls = []
        self.urlopen_calls = []

    def tearDown(self):
        self.fixture.tearDown()
        self.temporary.cleanup()
        os.umask(self.umask)

    def cache_release(self):
        destination = self.mirror / self.version
        shutil.copytree(self.artifacts, destination)
        for path in destination.iterdir():
            path.chmod(0o644)
        destination.chmod(0o755)

    def urlopen(self, request, timeout):
        self.assertEqual(timeout, 30)
        self.urlopen_calls.append(request)
        self.requests.append(request)
        url = request.full_url
        if url == LATEST_URL:
            return FakeResponse(json.dumps({"tag_name": self.version}).encode(), url)
        prefix = (
            "https://github.com/DanielBarutov/HubShell/releases/download/"
            f"{self.version}/"
        )
        if url.startswith(prefix):
            name = url[len(prefix):]
            path = self.artifacts / name
            if path.is_file() and not path.is_symlink():
                return FakeResponse(path.read_bytes(), url)
            raise urllib.error.HTTPError(url, 404, "Not found", {}, None)
        raise AssertionError(f"Unexpected URL: {url}")

    def docker(self, command, **kwargs):
        if command[:1] == ["docker"]:
            if command[1] == "inspect" and len(command) == 5:
                self.inspects.append(command[2])
                if command[2] == "hubshell-backend-http-a-1":
                    return subprocess.CompletedProcess(
                        command, 0, stdout=str(self.mirror) + "\n"
                    )
                raise subprocess.CalledProcessError(1, command)
            if command[1:3] == ["image", "inspect"]:
                ref = command[3]
                self.inspects.append(ref)
                return subprocess.CompletedProcess(
                    command, 0 if ref in self.present else 1
                )
            if command[1] == "pull":
                self.pulls.append(command[2])
                with self.lock:
                    self.active += 1
                    self.peak = max(self.peak, self.active)
                try:
                    if self.barrier is not None:
                        self.barrier.wait(timeout=5)
                    if command[2] in self.failed:
                        raise subprocess.CalledProcessError(
                            1, command, stderr="Bearer super-secret-leak"
                        )
                    return subprocess.CompletedProcess(command, 0)
                finally:
                    with self.lock:
                        self.active -= 1
            raise AssertionError(f"Unexpected docker command: {command}")
        return self.real_run(command, **kwargs)

    def invoke(
        self,
        *extra,
        present=(),
        failed=(),
        barrier=None,
        cached=False,
    ):
        self.real_run = subprocess.run
        self.present = set(present)
        self.failed = set(failed)
        self.barrier = barrier
        self.lock = threading.Lock()
        self.active = 0
        self.peak = 0
        if cached:
            self.cache_release()
        argv = [
            "prewarm-release.py",
            "--public-key", str(self.public_key),
            *extra,
        ]
        out = io.StringIO()
        code = 0
        with (
            patch("urllib.request.urlopen", side_effect=self.urlopen),
            patch("subprocess.run", side_effect=self.docker),
            patch.object(sys, "argv", argv),
            contextlib.redirect_stdout(out),
        ):
            try:
                runpy.run_path(str(SCRIPT), run_name="__main__")
            except SystemExit as exit:
                code = exit.code
        return code, out.getvalue()

    def test_latest_signed_release_pulls_only_missing_images_in_parallel(self):
        """Для последнего релиза передаёт токен из JSON и параллельно качает недостающие образы."""
        barrier = threading.Barrier(2)
        code, output = self.invoke(
            "--github-token-file", str(self.token_file),
            present=[self.images[0]],
            barrier=barrier,
        )
        self.assertEqual(code, 0, output)
        latest = self.requests[0]
        self.assertEqual(latest.full_url, LATEST_URL)
        self.assertEqual(latest.get_header("User-agent"), "HubShell-CDWarm/1")
        self.assertEqual(latest.get_header("Authorization"), "Bearer " + TOKEN)
        self.assertEqual(
            sorted(self.pulls), sorted(self.images[1:])
        )
        self.assertEqual(self.peak, 2)
        self.assertEqual(self.inspects[0], "hubshell-backend-http-1")
        self.assertIn("hubshell-backend-http-a-1", self.inspects)
        self.assertTrue((self.mirror / self.version / "server-release.json").is_file())
        self.assertIn("downloaded and verified", output)
        self.assertIn("pulled 2 image(s), already present 1 image(s)", output)
        self.assertIn("Present: " + self.images[0], output)
        self.assertNotIn(TOKEN, output)

    def test_invalid_token_file_fails_without_exposing_contents(self):
        """Отклоняет неверный файл токена до сетевых запросов, не раскрывая его содержимое."""
        for case, contents in {
            "raw": TOKEN,
            "missing": json.dumps({"wrong_key": TOKEN}),
            "non_object": json.dumps([TOKEN]),
            "empty": json.dumps({"access_token": ""}),
            "non_string": json.dumps({"access_token": [TOKEN]}),
            "non_printable": json.dumps({"access_token": TOKEN + "\n"}),
            "long_token": json.dumps({"access_token": TOKEN.ljust(8193, "a")}),
            "large_file": json.dumps({"access_token": TOKEN}).ljust(16385),
        }.items():
            with self.subTest(case=case):
                self.token_file.write_text(contents)
                code, output = self.invoke("--github-token-file", str(self.token_file))
                self.assertEqual(code, 1)
                self.assertIn("Release prewarm failed: ValueError", output)
                self.assertNotIn(TOKEN, output)
                self.assertEqual(self.urlopen_calls, [])

    def test_cached_release_and_images_use_no_network_or_pull(self):
        code, output = self.invoke(
            "--release-id", self.version, cached=True, present=self.images
        )
        self.assertEqual(code, 0, output)
        self.assertEqual(self.urlopen_calls, [])
        self.assertEqual(self.pulls, [])
        self.assertIn("verified in mirror", output)
        self.assertIn("pulled 0 image(s), already present 3 image(s)", output)

    def test_explicit_release_id_does_not_query_latest(self):
        code, output = self.invoke("--release-id", self.version, present=self.images)
        self.assertEqual(code, 0, output)
        self.assertFalse(
            any(request.full_url == LATEST_URL for request in self.requests)
        )
        self.assertEqual(self.pulls, [])

    def test_pull_failure_exits_nonzero_without_secrets(self):
        failed = self.images[1]
        code, output = self.invoke(
            "--release-id", self.version,
            present=[self.images[0]],
            failed=[failed],
        )
        self.assertEqual(code, 1)
        self.assertEqual(sorted(self.pulls), sorted(self.images[1:]))
        self.assertIn("Release prewarm failed", output)
        self.assertIn("CalledProcessError", output)
        self.assertIn(failed, output)
        self.assertNotIn("super-secret-leak", output)

    def test_invalid_signature_fails_before_docker_pulls(self):
        (self.artifacts / "release.json.sig").write_bytes(b"bad signature")
        code, output = self.invoke("--release-id", self.version)
        self.assertEqual(code, 1)
        self.assertEqual(self.pulls, [])
        self.assertIn("Release prewarm failed", output)
        self.assertNotIn(TOKEN, output)


if __name__ == "__main__":
    unittest.main()
