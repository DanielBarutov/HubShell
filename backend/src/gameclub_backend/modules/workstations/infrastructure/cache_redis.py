import dataclasses
import datetime
import json
import typing
import uuid

import redis.asyncio as redis_asyncio

from gameclub_backend.domain.equipment import EquipmentType
from gameclub_backend.modules.workstations.domain import (
    MapPosition,
    Workstation,
    WorkstationSessionMode,
    WorkstationStatus,
)
from gameclub_backend.modules.workstations.domain_relay import RelaySettings
from gameclub_backend.modules.workstations.domain_windows import WindowsRestrictionsReport

RedisProvider = typing.Callable[[], redis_asyncio.Redis | None]


class RedisWorkstationSnapshotCache:
    _key = "gameclub:workstations:snapshot:v7"

    def __init__(self, redis_provider: RedisProvider) -> None:
        self._redis_provider = redis_provider

    async def get(self) -> list[Workstation] | None:
        client = self._redis_provider()
        if client is None:
            return None
        try:
            raw = await client.get(self._key)
            if raw is None:
                return None
            payload = json.loads(raw)
            if not isinstance(payload, list):
                return None
            return [self._from_payload(item) for item in payload]
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            return None
        except Exception:
            # Redis ускоряет карту оператора, но не хранит источник истины.
            # При сбое Redis этот запрос читает данные из PostgreSQL.
            return None

    async def set(self, workstations: list[Workstation], ttl_seconds: int) -> None:
        client = self._redis_provider()
        if client is None:
            return
        payload = json.dumps(
            [self._to_payload(workstation) for workstation in workstations],
            separators=(",", ":"),
        )
        try:
            await client.set(self._key, payload, ex=ttl_seconds)
        except Exception:
            return

    async def invalidate(self) -> None:
        client = self._redis_provider()
        if client is None:
            return
        try:
            await client.delete(self._key)
        except Exception:
            return

    @staticmethod
    def _to_payload(workstation: Workstation) -> dict[str, typing.Any]:
        return {
            "id": str(workstation.id),
            "device_id": workstation.device_id,
            "name": workstation.name,
            "group_id": workstation.group_id,
            "position": workstation.position,
            "map_position": dataclasses.asdict(workstation.map_position)
            if workstation.map_position
            else None,
            "status": workstation.status.value,
            "last_seen_at": (
                workstation.last_seen_at.isoformat() if workstation.last_seen_at else None
            ),
            "client_version": workstation.client_version,
            "disabled_reason": workstation.disabled_reason,
            "capabilities": list(workstation.capabilities),
            "windows_restrictions_report": (
                dataclasses.asdict(workstation.windows_restrictions_report)
                if workstation.windows_restrictions_report is not None
                else None
            ),
            "theme": workstation.theme,
            "maintenance_lift_enabled": workstation.maintenance_lift_enabled,
            "archived_at": workstation.archived_at.isoformat() if workstation.archived_at else None,
            "session_mode": workstation.session_mode.value,
            "equipment_type": workstation.equipment_type.value,
            "relay_settings": (
                {
                    "ip": workstation.relay_settings.ip,
                    "port": workstation.relay_settings.port,
                    "deviceid": workstation.relay_settings.deviceid,
                }
                if workstation.relay_settings
                else None
            ),
        }

    @staticmethod
    def _from_payload(payload: typing.Any) -> Workstation:
        if not isinstance(payload, dict):
            raise ValueError("Invalid workstation cache item")

        def parse_datetime(value: typing.Any) -> datetime.datetime | None:
            return datetime.datetime.fromisoformat(value) if value is not None else None

        capabilities = payload.get("capabilities", [])
        if not isinstance(capabilities, list) or any(
            not isinstance(item, str) for item in capabilities
        ):
            raise ValueError("Invalid workstation capabilities")
        return Workstation(
            id=uuid.UUID(str(payload["id"])),
            device_id=payload["device_id"],
            equipment_type=EquipmentType(payload.get("equipment_type", "pc")),
            relay_settings=RelaySettings(**payload["relay_settings"])
            if payload.get("relay_settings")
            else None,
            name=str(payload["name"]),
            group_id=payload.get("group_id"),
            position=payload.get("position"),
            map_position=MapPosition(**payload["map_position"])
            if payload.get("map_position")
            else None,
            status=WorkstationStatus(str(payload["status"])),
            last_seen_at=parse_datetime(payload.get("last_seen_at")),
            client_version=payload.get("client_version"),
            disabled_reason=payload.get("disabled_reason"),
            capabilities=tuple(capabilities),
            windows_restrictions_report=(
                WindowsRestrictionsReport(**payload["windows_restrictions_report"])
                if payload.get("windows_restrictions_report") is not None
                else None
            ),
            theme=str(payload.get("theme", "standard")),
            maintenance_lift_enabled=bool(payload.get("maintenance_lift_enabled", False)),
            archived_at=parse_datetime(payload.get("archived_at")),
            session_mode=WorkstationSessionMode(str(payload["session_mode"])),
        )
