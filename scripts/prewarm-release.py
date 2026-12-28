"""Prewarm a signed HubShell release and its Docker images ahead of live deployment."""

from __future__ import annotations

import argparse
import json
import os
import runpy
import subprocess
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from client_release import download_release, release_id

LATEST_URL = "https://api.github.com/repos/DanielBarutov/HubShell/releases/latest"
# deploy-release.py is hyphenated, so load its shared mirror lookup by path.
mirror_directory = runpy.run_path(
    str(Path(__file__).with_name("deploy-release.py"))
)["mirror_directory"]


def github_token(path: Path | None) -> str | None:
    if path is None:
        return None
    with path.open("rb") as source:
        data = source.read(16385)
    try:
        payload = json.loads(data.decode("utf-8")) if len(data) <= 16384 else None
    except (ValueError, RecursionError):
        payload = None
    token = payload.get("access_token") if isinstance(payload, dict) else None
    if not isinstance(token, str) or not 1 <= len(token) <= 8192 or not token.isprintable():
        raise ValueError("Invalid GitHub token file")
    return token


def latest_release(token: str | None) -> str:
    headers = {"User-Agent": "HubShell-CDWarm/1", "Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(LATEST_URL, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        if urllib.parse.urlsplit(response.url).scheme != "https":
            raise ValueError("GitHub release metadata must remain HTTPS")
        data = response.read(65537)
        if len(data) > 65536:
            raise ValueError("GitHub release metadata exceeds size limit")
    try:
        tag = json.loads(data).get("tag_name")
    except (ValueError, AttributeError):
        raise ValueError("Invalid GitHub latest release metadata") from None
    if not isinstance(tag, str):
        raise ValueError("Invalid GitHub latest release metadata")
    return release_id(tag)


def pull_image(ref: str) -> None:
    subprocess.run(
        ["docker", "pull", ref], check=True, capture_output=True, text=True, timeout=1200
    )


def prewarm_images(images: dict[str, str]) -> tuple[list[str], list[str]]:
    present, missing = [], []
    for ref in images.values():
        try:
            result = subprocess.run(
                ["docker", "image", "inspect", ref],
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise RuntimeError("Docker image inspect failed: daemon unavailable") from None
        (present if result.returncode == 0 else missing).append(ref)
    failures = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(pull_image, ref): ref for ref in missing}
        for future in as_completed(futures):
            try:
                future.result()
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as error:
                failures.append(f"{futures[future]}: {type(error).__name__}")
    if failures:
        raise RuntimeError("Docker image pull failed: " + "; ".join(failures))
    return present, missing


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-key", type=Path, required=True)
    parser.add_argument("--release-id")
    parser.add_argument("--github-token-file", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    token = github_token(args.github_token_file)
    version = release_id(args.release_id) if args.release_id is not None else latest_release(token)
    mirror = mirror_directory()
    cached = (mirror / version).is_dir()
    bundle = download_release(version, mirror, args.public_key)
    present, pulled = prewarm_images(bundle["server"]["images"])
    print(
        f"Release {version}: {'verified in mirror' if cached else 'downloaded and verified'}; "
        f"pulled {len(pulled)} image(s), already present {len(present)} image(s)"
    )
    for ref in pulled:
        print(f"Pulled: {ref}")
    for ref in present:
        print(f"Present: {ref}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ValueError as error:
        print(f"Release prewarm failed: ValueError: {error}")
        raise SystemExit(1) from None
    except RuntimeError as error:
        print(f"Release prewarm failed: {error}")
        raise SystemExit(1) from None
    except Exception as error:
        print(f"Release prewarm failed: {type(error).__name__}")
        raise SystemExit(1) from None
