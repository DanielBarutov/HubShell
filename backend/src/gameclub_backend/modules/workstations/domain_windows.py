import dataclasses
import json
import uuid

MAINTENANCE_LIFT_MINUTES = 30


@dataclasses.dataclass(frozen=True)
class WindowsRestrictions:
    lock_wallpaper: bool = False
    lock_theme: bool = False
    read_only_desktop: bool = False
    restore_shortcut_layout: bool = False
    block_chrome_downloads: bool = False
    clean_chrome_profile: bool = False

    def version(self, group_id: str | None, wallpaper_id: uuid.UUID | None) -> str:
        content = json.dumps(
            [
                group_id,
                str(wallpaper_id) if self.lock_wallpaper and wallpaper_id else None,
                dataclasses.asdict(self),
            ],
            sort_keys=True,
        )
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"hubshell/windows-restrictions/v1/{content}"))


@dataclasses.dataclass(frozen=True)
class WindowsRestrictionsReport:
    applied_version: str | None = None
    failed_version: str | None = None
