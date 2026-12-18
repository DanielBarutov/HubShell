import dataclasses
import uuid

from gameclub_backend.modules.workstations.domain import Wallpaper, Workstation, WorkstationGroup
from gameclub_backend.modules.workstations.domain_windows import WindowsRestrictions


class InMemoryWorkstationGroupRepository:
    def __init__(self) -> None:
        self._items: dict[str, WorkstationGroup] = {}
        self._wallpapers: dict[str, tuple[Wallpaper, bytes]] = {}

    async def get(self, group_id: str) -> WorkstationGroup | None:
        return self._items.get(group_id)

    async def list(self) -> list[WorkstationGroup]:
        return sorted(self._items.values(), key=lambda item: item.id)

    async def save(
        self, group: WorkstationGroup, *, update_accent_color: bool = True
    ) -> WorkstationGroup:
        current = self._items.get(group.id)
        group = dataclasses.replace(
            group,
            wallpaper=current.wallpaper if current else None,
            windows_restrictions=current.windows_restrictions if current else WindowsRestrictions(),
            maintenance_lift_enabled=current.maintenance_lift_enabled if current else False,
        )
        if current is not None and not update_accent_color:
            group = dataclasses.replace(group, accent_color=current.accent_color)
        self._items[group.id] = group
        return group

    async def set_windows_restrictions(
        self, group_id: str, restrictions: WindowsRestrictions
    ) -> WorkstationGroup | None:
        group = self._items.get(group_id)
        if group is None:
            return None
        group = dataclasses.replace(group, windows_restrictions=restrictions)
        self._items[group_id] = group
        return group

    async def set_maintenance_lift(
        self, group_id: str, enabled: bool
    ) -> WorkstationGroup | None:
        group = self._items.get(group_id)
        if group is None:
            return None
        group = dataclasses.replace(group, maintenance_lift_enabled=enabled)
        self._items[group_id] = group
        return group

    async def delete(self, group_id: str) -> None:
        self._items.pop(group_id, None)
        self._wallpapers.pop(group_id, None)

    async def set_wallpaper(
        self, group_id: str, wallpaper: Wallpaper | None, content: bytes | None
    ) -> bool:
        group = self._items.get(group_id)
        if group is None:
            return False
        if wallpaper is not None and content is not None:
            self._wallpapers[group_id] = (wallpaper, content)
        else:
            self._wallpapers.pop(group_id, None)
        self._items[group_id] = dataclasses.replace(group, wallpaper=wallpaper)
        return True

    async def get_wallpaper(
        self, group_id: str, wallpaper_id: uuid.UUID, *, device: Workstation | None = None
    ) -> tuple[Wallpaper, bytes] | None:
        # In-memory workstation lookup and this lookup do not suspend.
        if device is not None and device.group_id != group_id:
            return None
        result = self._wallpapers.get(group_id)
        return result if result is not None and result[0].id == wallpaper_id else None
