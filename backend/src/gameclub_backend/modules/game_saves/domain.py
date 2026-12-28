from __future__ import annotations

import dataclasses
import datetime
import ntpath
import posixpath
import re

MAX_SMB_FOLDER_LENGTH = 128
MAX_LOCAL_PATH_LENGTH = 512
MAX_PROCESS_NAME_LENGTH = 128

_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")


def _check_printable(value: str, field: str) -> None:
    if any(not char.isprintable() for char in value):
        raise ValueError(f"{field} must not contain control characters")


def validate_smb_folder(value: str) -> None:
    _check_printable(value, "smb_folder")
    if len(value) > MAX_SMB_FOLDER_LENGTH:
        raise ValueError("smb_folder is too long")
    if "/" in value or "\\" in value or ".." in value or value == ".":
        raise ValueError("smb_folder must be a single path segment")


def validate_local_path(value: str) -> None:
    _check_printable(value, "local_path")
    if len(value) > MAX_LOCAL_PATH_LENGTH:
        raise ValueError("local_path is too long")
    if value.startswith(("\\\\", "//")):
        # Расширенные и device-префиксы Windows не являются UNC и обходят проверку корня.
        if re.match(r"^[\\/]{2}[?.][\\/]", value):
            raise ValueError("local_path must not use Windows extended or device paths")
        normalized = ntpath.normpath(value)
        # нормализация сворачивает .. прямо в корень шары: \\nas\share\folder\.. -> \\nas\share
        parts = [part for part in re.split(r"[\\/]+", normalized[2:]) if part]
        if len(parts) < 3:
            raise ValueError("local_path must not be a UNC root")
        return
    if _WINDOWS_DRIVE.match(value):
        normalized = ntpath.normpath(value)
        drive, tail = ntpath.splitdrive(normalized)
        if not drive or not tail.strip("\\/"):
            raise ValueError("local_path must not be a drive root")
        return
    if value.startswith("/"):
        normalized = posixpath.normpath(value)
        if not normalized.strip("/"):
            raise ValueError("local_path must not be the filesystem root")
        return
    raise ValueError("local_path must be absolute")


def validate_process_names(names: tuple[str, ...]) -> None:
    seen: set[str] = set()
    for name in names:
        _check_printable(name, "process_name")
        if not name or len(name) > MAX_PROCESS_NAME_LENGTH:
            raise ValueError("process_name is empty or too long")
        if any(char.isspace() for char in name) or "/" in name or "\\" in name or ".." in name:
            raise ValueError("process_name must not contain path separators or spaces")
        key = name.casefold()
        if key in seen:
            raise ValueError("Duplicate process name")
        seen.add(key)


@dataclasses.dataclass(frozen=True)
class GameSavesSettings:
    enabled: bool
    smb_folder: str
    local_path: str
    process_names: tuple[str, ...]
    revision: int = 0
    updated_at: datetime.datetime | None = None

    def __post_init__(self) -> None:
        if type(self.enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        if self.revision < 0:
            raise ValueError("revision must be non-negative")
        if self.updated_at is not None and self.updated_at.tzinfo is None:
            raise ValueError("updated_at must include timezone")
        object.__setattr__(self, "process_names", tuple(self.process_names))
        if self.smb_folder:
            validate_smb_folder(self.smb_folder)
        if self.local_path:
            validate_local_path(self.local_path)
        validate_process_names(self.process_names)
        if self.enabled and not (self.smb_folder and self.local_path):
            raise ValueError("smb_folder and local_path are required when enabled")

    def data_equal(self, other: GameSavesSettings) -> bool:
        return (
            self.enabled == other.enabled
            and self.smb_folder == other.smb_folder
            and self.local_path == other.local_path
            and self.process_names == other.process_names
        )


def disabled_settings() -> GameSavesSettings:
    return GameSavesSettings(
        enabled=False,
        smb_folder="",
        local_path="",
        process_names=(),
        revision=0,
        updated_at=None,
    )
