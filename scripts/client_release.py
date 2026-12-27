"""Trusted release verification and immutable LAN mirror, using stdlib and OpenSSL."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from server_compatibility import validate_compatibility

IMAGE_ROOT = "ghcr.io/danielbarutov/hubshell"
COMPONENTS = {"BACKEND": "backend", "FRONTEND": "frontend", "STEAM_GUEST": "steam-guest"}
COMPONENT_FILES = {"gui": "HubShell.exe", "watchdog": "HubShell.Watchdog.exe"}
MAX_RELEASE_BYTES = 536_870_912
RELEASE_ROOT = "https://github.com/DanielBarutov/HubShell/releases/download"
LIMITS = {
    "release.json": 16384,
    "release.json.sig": 2048,
    "server-release.json": 16384,
    "server-release.json.sig": 2048,
    "HubShell.zip": MAX_RELEASE_BYTES,
}


def release_id(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", value):
        raise ValueError("Invalid release id")
    return value


def digest(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _is_hex(value: object, length: int) -> bool:
    return isinstance(value, str) and re.fullmatch(f"[a-f0-9]{{{length}}}", value) is not None


def gui_component(manifest: dict) -> dict:
    components = manifest.get("components") if isinstance(manifest, dict) else None
    if isinstance(components, list):
        for component in components:
            if isinstance(component, dict) and component.get("name") == "gui":
                return component
    if (
        isinstance(manifest, dict)
        and type(manifest.get("schemaVersion")) is int
        and manifest["schemaVersion"] == 1
        and "components" not in manifest
    ):
        sha256, size = manifest.get("executableSha256"), manifest.get("executableBytes")
        if (
            manifest.get("runtime") != "win-x64"
            or manifest.get("executableName") != "HubShell.exe"
            or not _is_hex(sha256, 64)
            or type(size) is not int
            or not 0 < size <= MAX_RELEASE_BYTES
        ):
            raise ValueError("Invalid client release component")
        return {"name": "gui", "fileName": "HubShell.exe", "sha256": sha256, "bytes": size}
    raise ValueError("Release has no gui component")


def validate_client_manifest(client: object, expected_release: str) -> list[dict]:
    if (
        not isinstance(client, dict)
        or client.get("releaseId") != expected_release
        or client.get("runtime") != "win-x64"
        or not _is_hex(client.get("commit"), 40)
        or not _is_hex(client.get("archiveSha256"), 64)
        or type(client.get("archiveBytes")) is not int
        or not 0 < client["archiveBytes"] <= MAX_RELEASE_BYTES
    ):
        raise ValueError("Invalid client release metadata")
    version = client.get("schemaVersion")
    if type(version) is int and version == 1:
        if (
            "components" in client
            or client.get("executableName") != "HubShell.exe"
            or not _is_hex(client.get("executableSha256"), 64)
            or type(client.get("executableBytes")) is not int
            or not 0 < client["executableBytes"] <= MAX_RELEASE_BYTES
        ):
            raise ValueError("Invalid client release metadata")
        components = [
            {
                "name": "gui",
                "fileName": "HubShell.exe",
                "sha256": client["executableSha256"],
                "bytes": client["executableBytes"],
            }
        ]
    elif type(version) is int and version == 2:
        components = client.get("components")
        if not isinstance(components, list) or not 1 <= len(components) <= 2:
            raise ValueError("Invalid client release components")
        seen = set()
        for component in components:
            if not isinstance(component, dict):
                raise ValueError("Invalid client release component")
            name = component.get("name")
            if name not in COMPONENT_FILES or name in seen:
                raise ValueError("Invalid client release component")
            seen.add(name)
            if (
                component.get("fileName") != COMPONENT_FILES[name]
                or not _is_hex(component.get("sha256"), 64)
                or type(component.get("bytes")) is not int
                or not 0 < component["bytes"] <= MAX_RELEASE_BYTES
                or type(component.get("protocol")) is not int
                or component["protocol"] < 1
                or type(component.get("minPeerProtocol")) is not int
                or type(component.get("maxPeerProtocol")) is not int
                or not 1 <= component["minPeerProtocol"] <= component["maxPeerProtocol"]
            ):
                raise ValueError("Invalid client release component")
        by_name = {component["name"]: component for component in components}
        if "gui" in by_name and "watchdog" in by_name:
            gui, watchdog = by_name["gui"], by_name["watchdog"]
            if not (
                gui["minPeerProtocol"] <= watchdog["protocol"] <= gui["maxPeerProtocol"]
                and watchdog["minPeerProtocol"] <= gui["protocol"] <= watchdog["maxPeerProtocol"]
            ):
                raise ValueError("Incompatible component protocols")
    else:
        raise ValueError("Invalid client release metadata")
    for lower_name, upper_name in (
        ("minUpdaterProtocol", "maxUpdaterProtocol"),
        ("minBackendProtocol", "maxBackendProtocol"),
    ):
        lower, upper = client.get(lower_name), client.get(upper_name)
        if type(lower) is not int or type(upper) is not int or not 1 <= lower <= upper:
            raise ValueError("Incompatible release protocol")
    return components


def parse_images(contents: str) -> dict[str, str]:
    images = {}
    for line in contents.splitlines():
        key, separator, value = line.partition("=")
        if not separator or key in images:
            raise ValueError("Invalid or repeated image definition")
        images[key] = value
    validate_images(images)
    return images


def validate_images(images: dict[str, str]) -> None:
    if not isinstance(images, dict) or set(images) != {
        f"HUBSHELL_{name}_IMAGE" for name in COMPONENTS
    }:
        raise ValueError("Release must contain exactly the three HubShell images")
    for component, name in COMPONENTS.items():
        value = images[f"HUBSHELL_{component}_IMAGE"]
        if not isinstance(value, str) or not re.fullmatch(
            re.escape(f"{IMAGE_ROOT}/{name}@sha256:") + "[a-f0-9]{64}", value
        ):
            raise ValueError("Image must use the approved repository and immutable digest")


def verify_signature(manifest: Path, signature: Path, public_key: Path) -> None:
    key_info = subprocess.run(
        ["openssl", "rsa", "-pubin", "-in", str(public_key), "-text", "-noout"],
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    bits = re.search(r"\((\d+) bit\)", key_info)
    if bits is None or int(bits.group(1)) < 2048:
        raise ValueError("The pinned key must be RSA with at least 2048 bits")
    subprocess.run(
        [
            "openssl",
            "dgst",
            "-sha256",
            "-verify",
            str(public_key),
            "-signature",
            str(signature),
            str(manifest),
        ],
        capture_output=True,
        check=True,
    )


def validate_server_manifest(server: object, expected_release: str, commit: str) -> None:
    version = server.get("schemaVersion") if isinstance(server, dict) else None
    keys = {"schemaVersion", "releaseId", "commit", "images"}
    if type(version) is int and version == 2:
        keys.add("compatibility")
    if (
        type(version) is not int
        or version not in (1, 2)
        or set(server) != keys
        or server.get("releaseId") != expected_release
        or server.get("commit") != commit
    ):
        raise ValueError("Server and client must belong to the same signed release")
    validate_images(server["images"])
    if version == 2:
        validate_compatibility(server["compatibility"])


def verify_bundle(directory: Path, expected_release: str, public_key: Path) -> dict:
    release_id(expected_release)
    for name, limit in LIMITS.items():
        path = directory / name
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
            raise ValueError("Missing, linked or oversized release artifact")
    for name in ("release.json", "server-release.json"):
        verify_signature(directory / name, directory / (name + ".sig"), public_key)
    client = json.loads((directory / "release.json").read_bytes())
    server = json.loads((directory / "server-release.json").read_bytes())
    components = validate_client_manifest(client, expected_release)
    validate_server_manifest(server, expected_release, client["commit"])
    archive_path = directory / "HubShell.zip"
    if (
        client["archiveBytes"] != archive_path.stat().st_size
        or digest(archive_path) != client["archiveSha256"]
    ):
        raise ValueError("Client archive differs from signed metadata")
    with zipfile.ZipFile(archive_path) as archive:
        if archive.namelist() != [component["fileName"] for component in components]:
            raise ValueError("Client archive entries differ from signed metadata")
        for info, component in zip(archive.infolist(), components, strict=True):
            if info.is_dir() or (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("Invalid component archive entry")
            if info.file_size != component["bytes"]:
                raise ValueError("Client component size differs from signed metadata")
            with archive.open(info) as embedded:
                if hashlib.file_digest(embedded, "sha256").hexdigest() != component["sha256"]:
                    raise ValueError("Client component differs from signed metadata")
    return {"client": client, "server": server}


def download_release(version: str, mirror: Path, public_key: Path) -> dict:
    release_id(version)
    mirror.mkdir(parents=True, exist_ok=True)
    if mirror.is_symlink():
        raise ValueError("Release mirror cannot be a symlink")
    final = mirror / version
    if final.exists():
        if final.is_symlink():
            raise ValueError("Release directory cannot be a symlink")
        return verify_bundle(final, version, public_key)
    with tempfile.TemporaryDirectory(prefix=".incoming-", dir=mirror) as temporary:
        staging = Path(temporary) / version
        staging.mkdir()
        for name, limit in LIMITS.items():
            url = f"{RELEASE_ROOT}/{urllib.parse.quote(version, safe='')}/{name}"
            request = urllib.request.Request(url, headers={"User-Agent": "HubShell-CD/1"})
            with urllib.request.urlopen(request, timeout=30) as response:
                if urllib.parse.urlsplit(response.url).scheme != "https":
                    raise ValueError("Release download must remain HTTPS")
                with (staging / name).open("xb") as destination:
                    size = 0
                    while chunk := response.read(81920):
                        size += len(chunk)
                        if size > limit:
                            raise ValueError("Release download exceeds size limit")
                        destination.write(chunk)
        result = verify_bundle(staging, version, public_key)
        for path in staging.iterdir():
            path.chmod(0o644)
        staging.chmod(0o755)
        # Never replace a previously published release, including a concurrent download.
        try:
            staging.rename(final)
        except OSError:
            if not final.is_dir() or final.is_symlink():
                raise
            existing = verify_bundle(final, version, public_key)
            if existing != result:
                raise ValueError("Release id already contains different signed artifacts") from None
        return result


def publish_mirror_key(mirror: Path, public_key: Path) -> None:
    """Expose only the operator-pinned key to the backend, never a downloaded key."""
    destination = mirror / "trusted-public-key.pem"
    trusted = public_key.read_bytes()
    if not 0 < len(trusted) <= 16384:
        raise ValueError("Invalid pinned public key size")
    if mirror.is_symlink() or destination.is_symlink():
        raise ValueError("Pinned mirror key cannot be a symlink")
    with tempfile.NamedTemporaryFile(dir=mirror, prefix=".public-key-", delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(trusted)
            output.flush()
            os.fsync(output.fileno())
            temporary.chmod(0o644)
            try:
                os.link(temporary, destination)
            except FileExistsError:
                if destination.is_symlink() or destination.read_bytes() != trusted:
                    raise ValueError(
                        "Mirror public key differs; key rotation requires maintenance"
                    ) from None
        finally:
            temporary.unlink(missing_ok=True)
