"""Validate immutable LAN artifacts without blocking the HTTP event loop."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import zipfile
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from gameclub_backend.application.errors import ApplicationError, ErrorCode

COMPONENT_FILES = {"gui": "HubShell.exe", "watchdog": "HubShell.Watchdog.exe"}
MAX_RELEASE_BYTES = 536_870_912


def _is_hex(value: object, length: int) -> bool:
    return isinstance(value, str) and re.fullmatch(f"[a-f0-9]{{{length}}}", value) is not None


class LocalClientReleaseStore:
    def __init__(
        self, root: str | None, public_key: str | None, server_release_id: str | None = None
    ) -> None:
        self._root = root
        self._public_key = public_key
        self._server_release_id = server_release_id or None

    async def executable_hash(self, release_id: str) -> str:
        return await asyncio.to_thread(self._verify, release_id)

    def _verify(self, release_id: str) -> str:
        if self._root is None or self._public_key is None:
            raise ApplicationError(
                ErrorCode.DEPENDENCY_UNAVAILABLE, "Trusted release mirror is not configured"
            )
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", release_id):
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid release id")
        if self._server_release_id is not None and release_id != self._server_release_id:
            raise ApplicationError(
                ErrorCode.CONFLICT, "Client release differs from the running server"
            )
        try:
            root = Path(self._root)
            directory = root / release_id
            if root.is_symlink() or directory.is_symlink():
                raise ValueError("Linked release directory")
            paths = {
                name: directory / name
                for name in ("release.json", "release.json.sig", "HubShell.zip")
            }
            for name, limit in (
                ("release.json", 16384),
                ("release.json.sig", 2048),
                ("HubShell.zip", MAX_RELEASE_BYTES),
            ):
                path = paths[name]
                if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
                    raise ValueError("Missing or invalid release file")
            key = serialization.load_pem_public_key(Path(self._public_key).read_bytes())
            if not isinstance(key, rsa.RSAPublicKey) or key.key_size < 2048:
                raise ValueError("Invalid pinned RSA key")
            manifest = paths["release.json"].read_bytes()
            key.verify(
                paths["release.json.sig"].read_bytes(),
                manifest,
                padding.PKCS1v15(),
                hashes.SHA256(),
            )
            value = json.loads(manifest)
            if (
                not isinstance(value, dict)
                or value.get("schemaVersion") != 2
                or value.get("releaseId") != release_id
                or value.get("runtime") != "win-x64"
                or not _is_hex(value.get("commit"), 40)
                or not _is_hex(value.get("archiveSha256"), 64)
                or type(value.get("archiveBytes")) is not int
                or not 0 < value["archiveBytes"] <= MAX_RELEASE_BYTES
                or value["archiveBytes"] != paths["HubShell.zip"].stat().st_size
            ):
                raise ValueError("Invalid signed client metadata")
            components = value.get("components")
            if not isinstance(components, list) or not 1 <= len(components) <= 2:
                raise ValueError("Invalid signed client components")
            seen = set()
            for component in components:
                if not isinstance(component, dict):
                    raise ValueError("Invalid signed client component")
                name = component.get("name")
                if name not in COMPONENT_FILES or name in seen:
                    raise ValueError("Invalid signed client component")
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
                    raise ValueError("Invalid signed client component")
            by_name = {component["name"]: component for component in components}
            if "gui" in by_name and "watchdog" in by_name:
                gui, watchdog = by_name["gui"], by_name["watchdog"]
                if not (
                    gui["minPeerProtocol"] <= watchdog["protocol"] <= gui["maxPeerProtocol"]
                    and watchdog["minPeerProtocol"]
                    <= gui["protocol"]
                    <= watchdog["maxPeerProtocol"]
                ):
                    raise ValueError("Incompatible component protocols")
            for lower_name, upper_name in (
                ("minUpdaterProtocol", "maxUpdaterProtocol"),
                ("minBackendProtocol", "maxBackendProtocol"),
            ):
                lower, upper = value.get(lower_name), value.get(upper_name)
                if type(lower) is not int or type(upper) is not int or not 1 <= lower <= upper:
                    raise ValueError("Incompatible release protocol")
            with paths["HubShell.zip"].open("rb") as contents:
                if hashlib.file_digest(contents, "sha256").hexdigest() != value["archiveSha256"]:
                    raise ValueError("Archive hash mismatch")
            with zipfile.ZipFile(paths["HubShell.zip"]) as archive:
                if archive.namelist() != [component["fileName"] for component in components]:
                    raise ValueError("Invalid archive entries")
                for info, component in zip(archive.infolist(), components, strict=True):
                    if info.is_dir() or (info.external_attr >> 16) & 0o170000 == 0o120000:
                        raise ValueError("Invalid component entry")
                    if info.file_size != component["bytes"]:
                        raise ValueError("Component size mismatch")
                    with archive.open(info) as embedded:
                        if (
                            hashlib.file_digest(embedded, "sha256").hexdigest()
                            != component["sha256"]
                        ):
                            raise ValueError("Component hash mismatch")
            gui = by_name.get("gui")
            if gui is None:
                raise ApplicationError(ErrorCode.CONFLICT, "Client release has no gui component")
            return gui["sha256"]
        except (
            OSError,
            ValueError,
            TypeError,
            AttributeError,
            InvalidSignature,
            zipfile.BadZipFile,
            RuntimeError,
        ) as error:
            raise ApplicationError(
                ErrorCode.CONFLICT, "Client release verification failed"
            ) from error
