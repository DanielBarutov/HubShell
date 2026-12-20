import asyncio
import dataclasses
import datetime
import hashlib
import io
import os
import uuid

import grpc
import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from gameclub.v2 import device_control_service_pb2 as pb
from gameclub.v2 import device_control_service_pb2_grpc as rpc
from gameclub_backend.config import Settings
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.auth.infrastructure.jwt import JwtTokenService
from gameclub_backend.modules.workstations.application.service import WorkstationService
from gameclub_backend.modules.workstations.domain import (
    Wallpaper,
    WorkstationGroup,
    WorkstationSessionMode,
    WorkstationStatus,
)
from gameclub_backend.modules.workstations.domain_windows import (
    WindowsRestrictions,
    WindowsRestrictionsReport,
)
from gameclub_backend.modules.workstations.infrastructure.deployment_freeze import (
    WorkstationFreezeBase,
)
from gameclub_backend.modules.workstations.infrastructure.groups_memory import (
    InMemoryWorkstationGroupRepository,
)
from gameclub_backend.modules.workstations.infrastructure.groups_postgres import (
    PostgresWorkstationGroupRepository,
    WorkstationGroupBase,
)
from gameclub_backend.modules.workstations.infrastructure.memory import (
    InMemoryWorkstationRepository,
)
from gameclub_backend.modules.workstations.infrastructure.postgres import (
    PostgresWorkstationRepository,
    WorkstationBase,
)
from gameclub_backend.presentation.grpc.services import DeviceControlGrpcService

GROUPS = "/api/v1/workstation-groups"
WALLPAPER_LIMIT = 5_242_880


def image_bytes(image_format="PNG", size=(10, 10)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size).save(output, format=image_format)
    return output.getvalue()


def png_with_size(byte_count: int) -> bytes:
    metadata = PngInfo()
    # Дополняем корректным вспомогательным блоком PNG (12 байт заголовка и CRC).
    metadata.add(b"npAD", b"\0" * (byte_count - len(image_bytes()) - 12))
    output = io.BytesIO()
    Image.new("RGB", (10, 10)).save(output, format="PNG", pnginfo=metadata)
    return output.getvalue()


async def test_windows_restrictions_need_a_current_device_report(api_context) -> None:
    """Проверяет разрешение на сохранение, доставку версии и отчёт текущей установки ПК."""
    app, client, headers = api_context.application, api_context.client, api_context.headers
    group = f"{GROUPS}/restrictions"
    created = (
        (await client.put(group, headers=headers, json={"name": "Restrictions"}))
        .raise_for_status()
        .json()
    )
    defaults = created["windows_restrictions"]
    assert len(defaults) == 6 and not any(defaults.values())
    options = {**defaults, "lock_wallpaper": True, "block_chrome_downloads": True}
    settings_url = f"{group}/windows-restrictions"
    token, _ = app.state.jwt_service.issue_access_token(
        Principal("operator-no-manage", SubjectType.OPERATOR, frozenset(), frozenset())
    )
    assert (
        await client.put(settings_url, json=options, headers={"Authorization": f"Bearer {token}"})
    ).status_code == 403
    assert (await client.put(settings_url, json={}, headers=headers)).status_code == 422
    saved = (
        (await client.put(settings_url, json=options, headers=headers)).raise_for_status().json()
    )
    version = saved["windows_restrictions_version"]
    assert saved["windows_restrictions"] == options
    assert version != created["windows_restrictions_version"]
    assert created["maintenance_lift_enabled"] is False
    lift_url = f"{group}/maintenance-lift"
    assert (
        await client.put(
            lift_url, json={"enabled": True}, headers={"Authorization": f"Bearer {token}"}
        )
    ).status_code == 403

    mac = "02:11:22:33:44:55"
    pc = (
        (
            await client.post(
                "/api/v1/workstations",
                headers=headers,
                json={
                    "device_id": "restricted-pc",
                    "name": "Restricted PC",
                    "group_id": "restrictions",
                    "mac_address": mac,
                },
            )
        )
        .raise_for_status()
        .json()
    )
    server = grpc.aio.server()
    rpc.add_DeviceControlServiceServicer_to_server(
        DeviceControlGrpcService(app.state.workstations, app.state.jwt_service), server
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()

    async def versions():
        workstations = (
            (await client.get("/api/v1/workstations", headers=headers)).raise_for_status().json()
        )
        row = next(item for item in workstations if item["id"] == pc["id"])
        return (
            row["windows_restrictions_applied_version"],
            row["windows_restrictions_failed_version"],
            row["windows_restrictions_failed_reason"],
        )

    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            device = rpc.DeviceControlServiceStub(channel)
            enrollment = await device.Enroll(
                pb.DeviceEnrollmentRequest(mac_addresses=[mac], installation_id="current")
            )
            auth = (("authorization", f"Bearer {enrollment.access_token}"),)
            heartbeat = pb.DeviceHeartbeatRequest(device_id="restricted-pc")
            desired = (await device.Heartbeat(heartbeat, metadata=auth)).windows_restrictions
            assert desired == pb.WindowsRestrictions(version=version, **options)
            assert await versions() == (None, None, None)

            lift = pb.DeviceMaintenanceLiftRequest(device_id="restricted-pc")
            with pytest.raises(grpc.aio.AioRpcError) as denied:
                await device.RequestMaintenanceLift(lift, metadata=auth)
            assert denied.value.code() is grpc.StatusCode.PERMISSION_DENIED
            enabled = (
                (await client.put(lift_url, json={"enabled": True}, headers=headers))
                .raise_for_status()
                .json()
            )
            assert enabled["windows_restrictions_version"] == version
            assert (await device.Heartbeat(heartbeat, metadata=auth)).maintenance_lift_enabled
            grant = await device.RequestMaintenanceLift(lift, metadata=auth)
            assert grant.expires_at.ToDatetime(datetime.UTC) > datetime.datetime.now(datetime.UTC)
            session = await app.state.sessions.start(
                uuid.UUID(pc["id"]), "operator", guest_name="Guest", source="guest_local_ledger"
            )
            with pytest.raises(grpc.aio.AioRpcError) as occupied:
                await device.RequestMaintenanceLift(lift, metadata=auth)
            assert occupied.value.code() is grpc.StatusCode.ALREADY_EXISTS
            await app.state.sessions.stop(session.id)
            await device.ReportMaintenanceRestore(
                pb.DeviceMaintenanceRestoreRequest(device_id="restricted-pc", restored=True),
                metadata=auth,
            )

            heartbeat.windows_restrictions_report.applied_version = version
            await device.Heartbeat(heartbeat, metadata=auth)
            assert await versions() == (version, None, None)
            heartbeat.windows_restrictions_report.Clear()
            await device.Heartbeat(heartbeat, metadata=auth)
            assert await versions() == (None, None, None)
            heartbeat.windows_restrictions_report.applied_version = version
            await device.Heartbeat(heartbeat, metadata=auth)

            (
                await client.put(
                    f"{group}/wallpaper",
                    content=image_bytes(),
                    headers={**headers, "Content-Type": "image/png"},
                )
            ).raise_for_status()
            updated = (await device.Heartbeat(heartbeat, metadata=auth)).windows_restrictions
            assert updated.version != version
            assert await versions() == (version, None, None)

            heartbeat.windows_restrictions_report.failed_version = updated.version
            obsolete_token, _ = app.state.jwt_service.issue_access_token(
                Principal(
                    "restricted-pc",
                    SubjectType.DEVICE,
                    frozenset(),
                    frozenset({"workstations.connect"}),
                    installation_id="obsolete",
                )
            )
            with pytest.raises(grpc.aio.AioRpcError):
                await device.Heartbeat(
                    heartbeat, metadata=(("authorization", f"Bearer {obsolete_token}"),)
                )
            assert await versions() == (version, None, None)
            await device.Heartbeat(heartbeat, metadata=auth)
            assert await versions() == (version, updated.version, None)

            heartbeat.windows_restrictions_report.failed_reason = "access_denied"
            await device.Heartbeat(heartbeat, metadata=auth)
            assert await versions() == (version, updated.version, "access_denied")

            heartbeat.windows_restrictions_report.failed_reason = "raw error C:\\secret"
            with pytest.raises(grpc.aio.AioRpcError) as unsafe_reason:
                await device.Heartbeat(heartbeat, metadata=auth)
            assert unsafe_reason.value.code() is grpc.StatusCode.INVALID_ARGUMENT
            assert await versions() == (version, updated.version, "access_denied")

            heartbeat.windows_restrictions_report.Clear()
            await device.Heartbeat(heartbeat, metadata=auth)
            assert await versions() == (None, None, None)

            cleared = (
                (await client.put(settings_url, json=defaults, headers=headers))
                .raise_for_status()
                .json()
            )
            explicit_off = (await device.Heartbeat(heartbeat, metadata=auth)).windows_restrictions
            assert explicit_off == pb.WindowsRestrictions(
                version=cleared["windows_restrictions_version"]
            )
    finally:
        await server.stop(None)


async def test_wallpaper_upload_accepts_exactly_five_mib_and_preserves_bytes(api_context) -> None:
    """Ровно 5 МиБ принимаются без изменения байтов, а лишний байт не заменяет обои."""
    client, headers = api_context.client, api_context.headers
    group = f"{GROUPS}/vip"
    url = f"{group}/wallpaper"
    assert (await client.put(group, headers=headers, json={"name": "VIP"})).status_code == 200
    original = png_with_size(WALLPAPER_LIMIT)
    oversized = png_with_size(WALLPAPER_LIMIT + 1)
    assert len(original) == WALLPAPER_LIMIT
    assert len(oversized) == WALLPAPER_LIMIT + 1
    upload_headers = {**headers, "Content-Type": "image/png"}
    accepted = await client.put(url, content=original, headers=upload_headers)
    assert accepted.status_code == 200, accepted.text
    metadata = accepted.json()
    assert metadata["sha256"] == hashlib.sha256(original).hexdigest()

    rejected = await client.put(url, content=oversized, headers=upload_headers)
    assert rejected.status_code == 413, rejected.text
    groups = (await client.get(GROUPS, headers=headers)).raise_for_status().json()
    assert next(item for item in groups if item["id"] == "vip")["wallpaper"] == metadata
    preview = await client.get(f"{url}/{metadata['id']}", headers=headers)
    assert preview.status_code == 200
    assert preview.content == original


async def test_wallpaper_upload_preview_and_clear_are_authorized_and_audited(api_context) -> None:
    """Проверяет право на загрузку, сохранение прежних обоев при ошибке, превью и аудит сброса."""
    app, client, headers = api_context.application, api_context.client, api_context.headers
    group = f"{GROUPS}/vip"
    url = f"{group}/wallpaper"
    assert (await client.put(group, headers=headers, json={"name": "VIP"})).status_code == 200
    token, _ = app.state.jwt_service.issue_access_token(
        Principal("operator-no-manage", SubjectType.OPERATOR, frozenset(), frozenset())
    )
    denied_headers = {"Authorization": f"Bearer {token}"}
    jpeg = image_bytes("JPEG")
    upload_headers = {**headers, "Content-Type": "image/jpeg"}
    denied = await client.put(url, content=jpeg, headers={**upload_headers, **denied_headers})
    assert denied.status_code == 403
    uploaded = await client.put(url, content=jpeg, headers=upload_headers)
    assert uploaded.status_code == 200, uploaded.text
    metadata = uploaded.json()
    assert metadata["sha256"] == hashlib.sha256(jpeg).hexdigest()
    assert (await client.delete(url, headers=denied_headers)).status_code == 403

    for data, expected in (
        (jpeg[:-10], 400),
        (image_bytes(), 400),
        (image_bytes("JPEG", (4097, 1)), 400),
    ):
        response = await client.put(url, content=data, headers=upload_headers)
        assert response.status_code == expected, response.text

    updated = await client.put(group, headers=headers, json={"name": "New VIP"})
    assert updated.json()["wallpaper"] == metadata
    preview_url = f"{url}/{metadata['id']}"
    preview = await client.get(preview_url, headers=headers)
    assert preview.content == jpeg
    assert preview.headers["content-type"] == "image/jpeg"
    assert (await client.delete(url, headers=headers)).status_code == 204
    assert (await client.get(preview_url, headers=headers)).status_code == 404
    groups = (await client.get(GROUPS, headers=headers)).json()
    assert next(item for item in groups if item["id"] == "vip")["wallpaper"] is None

    events = await app.state.audit_repository.list_recent()
    assert {
        (event.action, event.status_code, event.actor_id)
        for event in events
        if event.resource_path == url
    } >= {
        ("PUT", 403, "operator-no-manage"),
        ("PUT", 200, "dev-operator"),
        ("DELETE", 403, "operator-no-manage"),
        ("DELETE", 204, "dev-operator"),
    }


async def test_v2_wallpaper_download_follows_current_zone_and_installation(api_context) -> None:
    """Перенос меняет акцент и обои ПК; сброс акцента не затрагивает обои."""
    app, client, headers = api_context.application, api_context.client, api_context.headers
    workstations = app.state.workstations
    images = {"first": image_bytes(), "second": image_bytes(size=(12, 12))}
    wallpaper_ids = {}
    for group, content in images.items():
        assert (
            await client.put(f"{GROUPS}/{group}", headers=headers, json={"name": group})
        ).status_code == 200
        uploaded = await client.put(
            f"{GROUPS}/{group}/wallpaper",
            content=content,
            headers={**headers, "Content-Type": "image/png"},
        )
        assert uploaded.status_code == 200
        wallpaper_ids[group] = uploaded.json()["id"]
    device_id = "wallpaper-pc"
    mac = "00:11:22:33:44:55"
    pc = await workstations.register(
        device_id,
        "PC",
        group_id="first",
        mac_address=mac,
        session_mode=WorkstationSessionMode.LOCAL_LEDGER,
    )
    server = grpc.aio.server()
    rpc.add_DeviceControlServiceServicer_to_server(
        DeviceControlGrpcService(workstations, app.state.jwt_service), server
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            device = rpc.DeviceControlServiceStub(channel)
            enrollment = await device.Enroll(
                pb.DeviceEnrollmentRequest(mac_addresses=[mac], installation_id="installation")
            )
            auth = (("authorization", f"Bearer {enrollment.access_token}"),)
            heartbeat = pb.DeviceHeartbeatRequest(device_id=device_id)
            download = pb.DeviceWallpaperRequest(
                device_id=device_id, wallpaper_id=wallpaper_ids["first"]
            )
            assigned = await device.Heartbeat(heartbeat, metadata=auth)
            assert assigned.accent_color == ""
            assert assigned.wallpaper.WhichOneof("assignment") == "assigned"
            assert assigned.wallpaper.assigned.id == wallpaper_ids["first"]
            assert assigned.wallpaper.assigned.sha256 == hashlib.sha256(images["first"]).hexdigest()
            repeated = await device.Heartbeat(heartbeat, metadata=auth)
            assert repeated.wallpaper == assigned.wallpaper
            image = await device.DownloadWallpaper(download, metadata=auth)
            assert image.media_type == "image/png"
            assert image.content == images["first"]
            response = await client.put(
                f"{GROUPS}/first",
                headers=headers,
                json={"name": "first", "theme": "standard", "accent_color": "#ff7a0b"},
            )
            response.raise_for_status()
            custom = await device.Heartbeat(heartbeat, metadata=auth)
            assert (custom.theme, custom.accent_color) == ("standard", "#FF7A0B")
            assert custom.wallpaper == assigned.wallpaper
            second_group = f"{GROUPS}/second"
            body = {"name": "second", "theme": "vip"}
            response = await client.put(
                second_group, headers=headers, json={**body, "accent_color": "#f80a11"}
            )
            response.raise_for_status()
            assert pb.DeviceHeartbeatResponse.FromString(b"").accent_color == ""
            wrong_token, _ = app.state.jwt_service.issue_access_token(
                Principal(
                    device_id,
                    SubjectType.DEVICE,
                    frozenset(),
                    frozenset({"workstations.connect"}),
                    installation_id="old-installation",
                )
            )
            with pytest.raises(grpc.aio.AioRpcError) as denied:
                await device.DownloadWallpaper(
                    download, metadata=(("authorization", f"Bearer {wrong_token}"),)
                )
            assert denied.value.code() is grpc.StatusCode.PERMISSION_DENIED
            response = await client.put(
                f"/api/v1/workstations/{pc.id}",
                headers=headers,
                json={"name": "PC", "group_id": "second", "mac_address": mac},
            )
            response.raise_for_status()
            transferred = await device.Heartbeat(heartbeat, metadata=auth)
            assert (transferred.group_id, transferred.theme, transferred.accent_color) == (
                "second",
                "vip",
                "#F80A11",
            )
            assert transferred.wallpaper.WhichOneof("assignment") == "assigned"
            assert transferred.wallpaper.assigned.id == wallpaper_ids["second"]
            second_image = images["second"]
            assert transferred.wallpaper.assigned.sha256 == hashlib.sha256(second_image).hexdigest()
            with pytest.raises(grpc.aio.AioRpcError) as previous:
                await device.DownloadWallpaper(download, metadata=auth)
            assert previous.value.code() is grpc.StatusCode.NOT_FOUND
            download.wallpaper_id = wallpaper_ids["second"]
            image = await device.DownloadWallpaper(download, metadata=auth)
            assert image.content == second_image
            response = await client.put(
                second_group, headers=headers, json={**body, "accent_color": None}
            )
            response.raise_for_status()
            reset = await device.Heartbeat(heartbeat, metadata=auth)
            assert (reset.theme, reset.accent_color) == ("vip", "")
            assert reset.wallpaper == transferred.wallpaper

            response = await client.delete(f"{GROUPS}/second/wallpaper", headers=headers)
            assert response.status_code == 204
            unassigned = await device.Heartbeat(heartbeat, metadata=auth)
            assert unassigned.HasField("wallpaper")
            assert unassigned.wallpaper.WhichOneof("assignment") == "unassigned"
            assert not pb.DeviceHeartbeatResponse.FromString(b"").HasField("wallpaper")
            with pytest.raises(grpc.aio.AioRpcError) as cleared:
                await device.DownloadWallpaper(download, metadata=auth)
            assert cleared.value.code() is grpc.StatusCode.NOT_FOUND
    finally:
        await server.stop(0)


@pytest.fixture(
    params=[
        "memory",
        pytest.param("postgres", marks=[pytest.mark.integration, pytest.mark.postgres]),
    ]
)
async def workstation_repositories(request):
    if request.param == "memory":
        yield InMemoryWorkstationRepository(), InMemoryWorkstationGroupRepository()
        return
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN to run PostgreSQL integration tests")
    schema = f"wallpaper_race_{uuid.uuid4().hex}"
    admin = create_async_engine(dsn)
    engine = create_async_engine(dsn, connect_args={"server_settings": {"search_path": schema}})

    def engine_provider():
        return engine

    try:
        async with admin.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        async with engine.begin() as connection:
            for base in (WorkstationBase, WorkstationGroupBase, WorkstationFreezeBase):
                await connection.run_sync(base.metadata.create_all)
        yield (
            PostgresWorkstationRepository(engine_provider),
            PostgresWorkstationGroupRepository(engine_provider),
        )
    finally:
        await engine.dispose()
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin.dispose()


HEARTBEAT_TIME = datetime.datetime(2026, 12, 14, 12, tzinfo=datetime.UTC)


async def test_zone_and_pc_edits_preserve_restrictions_and_device_report(
    workstation_repositories,
) -> None:
    """Проверяет сохранение настроек и привязку отчёта к текущей установке ПК."""
    repository, groups = workstation_repositories
    await groups.save(WorkstationGroup(id="zone-a", name="Zone"))
    restrictions = WindowsRestrictions(clean_chrome_profile=True)
    await groups.set_windows_restrictions("zone-a", restrictions)
    await groups.set_maintenance_lift("zone-a", True)
    zone = await groups.save(WorkstationGroup(id="zone-a", name="Renamed"))
    assert zone.windows_restrictions == restrictions
    assert zone.maintenance_lift_enabled

    service = WorkstationService(repository, groups=groups)
    mac = "00:11:22:33:44:55"
    pc = await service.register("restricted-pc", "Original PC", "zone-a", mac_address=mac)
    await service.enroll_by_mac([mac], "current")
    report = WindowsRestrictionsReport(applied_version=restrictions.version(zone.id, None))
    await service.heartbeat(
        "restricted-pc", installation_id="current", windows_restrictions_report=report
    )
    await service.update(pc.id, "Renamed PC", "zone-a", None, mac_address=mac)
    stored = await service.get(pc.id)
    assert stored is not None
    assert stored.windows_restrictions == restrictions
    assert stored.windows_restrictions_report == report
    await repository.save(dataclasses.replace(stored, installation_id="replacement"))
    replacement = await service.get(pc.id)
    assert replacement is not None
    assert replacement.windows_restrictions == restrictions
    assert replacement.windows_restrictions_report is None


class HeartbeatClock:
    def now(self) -> datetime.datetime:
        return HEARTBEAT_TIME


@pytest.fixture
async def paused_heartbeat(workstation_repositories, monkeypatch):
    repository, groups = workstation_repositories
    operator = WorkstationService(repository, groups=groups)
    device_service = WorkstationService(repository, clock=HeartbeatClock(), groups=groups)
    wallpapers = {}
    for zone, size, number, accent in (
        ("zone-a", (10, 10), 1, "#FF7A0B"),
        ("zone-b", (12, 12), 2, "#F80A11"),
    ):
        await groups.save(
            WorkstationGroup(id=zone, name=zone, updated_at=HEARTBEAT_TIME, accent_color=accent)
        )
        content = image_bytes(size=size)
        wallpaper = Wallpaper(
            uuid.UUID(int=number), hashlib.sha256(content).hexdigest(), "image/png"
        )
        assert await groups.set_wallpaper(zone, wallpaper, content)
        wallpapers[zone] = wallpaper
    mac = "00:11:22:33:44:55"
    pc = await operator.register(
        "wallpaper-race",
        "Original PC",
        group_id="zone-a",
        mac_address=mac,
        client_version="1.0",
        capabilities=("old-feature",),
        session_mode=WorkstationSessionMode.LOCAL_LEDGER,
    )
    tokens = JwtTokenService(
        Settings(_env_file=None, jwt_secret="test-secret-with-at-least-32-bytes-long")
    )
    server = grpc.aio.server()
    rpc.add_DeviceControlServiceServicer_to_server(
        DeviceControlGrpcService(device_service, tokens), server
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            device = rpc.DeviceControlServiceStub(channel)
            enrollment = await device.Enroll(
                pb.DeviceEnrollmentRequest(mac_addresses=[mac], installation_id="installation"),
                timeout=10,
            )
            assert enrollment.state == "approved"
            read = asyncio.Event()
            resume = asyncio.Event()
            original_lookup = repository.get_by_device_id

            async def pause_after_lookup(device_id):
                current = await original_lookup(device_id)
                assert current is not None
                assert current.group_id == "zone-a"
                read.set()
                await resume.wait()
                return current

            monkeypatch.setattr(repository, "get_by_device_id", pause_after_lookup)
            call = device.Heartbeat(
                pb.DeviceHeartbeatRequest(
                    device_id=pc.device_id, client_version="2.0", capabilities=["new-feature"]
                ),
                metadata=(("authorization", f"Bearer {enrollment.access_token}"),),
                timeout=10,
            )
            try:
                await asyncio.wait_for(read.wait(), timeout=5)
                yield operator, pc, wallpapers["zone-b"], call, resume
            finally:
                call.cancel()
                resume.set()
    finally:
        await server.stop(0)


@pytest.mark.concurrency
async def test_v2_heartbeat_keeps_committed_zone_and_name_and_returns_new_wallpaper(
    paused_heartbeat,
) -> None:
    """
    Пока heartbeat ждёт со старой зоной, оператор переносит и переименовывает ПК.
    Heartbeat сохраняет правку, обновляет телеметрию и отдаёт акцент и обои новой зоны.
    """
    operator, pc, expected_wallpaper, call, resume = paused_heartbeat
    await asyncio.wait_for(
        operator.update(pc.id, "Renamed PC", "zone-b", None, mac_address=pc.mac_address),
        timeout=5,
    )
    resume.set()
    reply = await call

    current = await operator.get(pc.id)
    assert current is not None
    assert (current.group_id, current.name) == ("zone-b", "Renamed PC")
    assert current.status is WorkstationStatus.ONLINE
    assert current.last_seen_at == HEARTBEAT_TIME
    assert current.client_version == "2.0"
    assert current.capabilities == ("new-feature",)
    assert (reply.group_id, reply.workstation_name) == ("zone-b", "Renamed PC")
    assert reply.accent_color == "#F80A11"
    assert reply.wallpaper.WhichOneof("assignment") == "assigned"
    assert reply.wallpaper.assigned.id == str(expected_wallpaper.id)
    assert reply.wallpaper.assigned.sha256 == expected_wallpaper.sha256


@pytest.mark.concurrency
async def test_v2_heartbeat_cannot_restore_workstation_disabled_after_read(
    paused_heartbeat,
) -> None:
    """
    Оператор отключает ПК, пока heartbeat ждёт со старым состоянием.
    Запрос отклоняется, причина отключения и прежняя телеметрия сохраняются.
    """
    operator, pc, _, call, resume = paused_heartbeat
    await asyncio.wait_for(operator.disable(pc.id, "Scheduled maintenance"), timeout=5)
    resume.set()

    with pytest.raises(grpc.aio.AioRpcError) as rejected:
        await call
    assert rejected.value.code() is grpc.StatusCode.ALREADY_EXISTS

    current = await operator.get(pc.id)
    assert current is not None
    assert current.status is WorkstationStatus.DISABLED
    assert current.disabled_reason == "Scheduled maintenance"
    assert current.last_seen_at is None
    assert current.client_version == "1.0"
    assert current.capabilities == ("old-feature",)
