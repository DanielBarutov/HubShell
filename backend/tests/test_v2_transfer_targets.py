import uuid

import grpc
import pytest

from gameclub.v2 import offline_session_service_pb2, offline_session_service_pb2_grpc
from gameclub_backend.config import Settings
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.auth.infrastructure.jwt import JwtTokenService
from gameclub_backend.modules.clients.application.service import ClientService
from gameclub_backend.modules.clients.infrastructure.memory import InMemoryClientRepository
from gameclub_backend.modules.reservations.domain import EntryDecision
from gameclub_backend.modules.sessions.application.service import SessionService
from gameclub_backend.modules.sessions.application.v2_transfer import (
    V2TransferPreparationService,
    V2TransferTargetService,
)
from gameclub_backend.modules.sessions.infrastructure.memory import InMemorySessionRepository
from gameclub_backend.modules.workstations.application.service import WorkstationService
from gameclub_backend.modules.workstations.domain import (
    WorkstationGroup,
    WorkstationSessionMode,
)
from gameclub_backend.modules.workstations.infrastructure.groups_memory import (
    InMemoryWorkstationGroupRepository,
)
from gameclub_backend.modules.workstations.infrastructure.memory import (
    InMemoryWorkstationRepository,
)
from gameclub_backend.presentation.grpc.services import OfflineSessionGrpcService


class CountingGroupRepository(InMemoryWorkstationGroupRepository):
    def __init__(self) -> None:
        super().__init__()
        self.get_calls = 0
        self.list_calls = 0

    def reset(self) -> None:
        self.get_calls = 0
        self.list_calls = 0

    async def get(self, group_id: str) -> WorkstationGroup | None:
        self.get_calls += 1
        return await super().get(group_id)

    async def list(self) -> list[WorkstationGroup]:
        self.list_calls += 1
        return await super().list()


class CountingWorkstationRepository(InMemoryWorkstationRepository):
    def __init__(self) -> None:
        super().__init__()
        self.get_calls = 0
        self.get_by_device_calls = 0
        self.list_calls = 0

    def reset(self) -> None:
        self.get_calls = 0
        self.get_by_device_calls = 0
        self.list_calls = 0

    async def get(self, workstation_id: uuid.UUID):
        self.get_calls += 1
        return await super().get(workstation_id)

    async def get_by_device_id(self, device_id: str):
        self.get_by_device_calls += 1
        return await super().get_by_device_id(device_id)

    async def list(self):
        self.list_calls += 1
        return await super().list()


async def test_transfer_targets_are_filtered_and_visible_only_from_source() -> None:
    places = InMemoryWorkstationRepository()
    workstations = WorkstationService(places)
    mode = WorkstationSessionMode.LOCAL_LEDGER

    async def register(name: str, online: bool = True):
        workstation = await workstations.register(name, name, session_mode=mode)
        if online:
            await workstations.heartbeat(name)
        return workstation

    source = await register("source")
    free = await register("free")
    held = await register("held")
    blocked = await register("blocked")
    busy = await register("busy")
    await register("offline", online=False)

    class Holds:
        async def list_reserved_targets(self) -> set[uuid.UUID]:
            return {held.id}

    class Booking:
        async def check_entry(self, workstation_id, *, client_id=None, guest_id=None):
            return EntryDecision(workstation_id != blocked.id, "booking")

    clients = InMemoryClientRepository()
    player = await ClientService(clients).create("Player")
    other = await ClientService(clients).create("Other")
    sessions = SessionService(InMemorySessionRepository(), workstations=places, clients=clients)
    session = await sessions.start(source.id, "test", client_id=player.id, source="local_ledger")
    await sessions.start(busy.id, "test", client_id=other.id, source="local_ledger")
    targets = V2TransferTargetService(sessions, workstations, Booking(), Holds())
    tokens = JwtTokenService(Settings(jwt_secret="test-secret-with-at-least-32-bytes-long"))

    def metadata(device_id: str):
        token, _ = tokens.issue_access_token(
            Principal(
                device_id,
                SubjectType.DEVICE,
                frozenset({"device"}),
                frozenset({"workstations.connect"}),
            )
        )
        return (("authorization", f"Bearer {token}"),)

    server = grpc.aio.server()
    offline_session_service_pb2_grpc.add_OfflineSessionServiceServicer_to_server(
        OfflineSessionGrpcService(None, tokens, transfer_targets=targets), server
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            stub = offline_session_service_pb2_grpc.OfflineSessionServiceStub(channel)
            request = offline_session_service_pb2.ListTransferTargetsRequest(
                device_id="source", session_id=str(session.id)
            )
            response = await stub.ListTransferTargets(request, metadata=metadata("source"))
            assert [item.workstation_id for item in response.targets] == [str(free.id)]

            with pytest.raises(grpc.aio.AioRpcError) as mismatch:
                await stub.ListTransferTargets(request, metadata=metadata("free"))
            assert mismatch.value.code() is grpc.StatusCode.PERMISSION_DENIED

            request.device_id = "free"
            with pytest.raises(grpc.aio.AioRpcError) as wrong_owner:
                await stub.ListTransferTargets(request, metadata=metadata("free"))
            assert wrong_owner.value.code() is grpc.StatusCode.PERMISSION_DENIED

            request.device_id = "source"
            request.session_id = "invalid"
            with pytest.raises(grpc.aio.AioRpcError) as malformed:
                await stub.ListTransferTargets(request, metadata=metadata("source"))
            assert malformed.value.code() is grpc.StatusCode.INVALID_ARGUMENT
    finally:
        await server.stop(None)


async def test_pending_transfer_polling_skips_group_theme_lookup() -> None:
    """
    Проверяет, что опрос ожидающего переноса целевым устройством не читает группу
    места и делает одно чтение места по device_id, пустой ответ не содержит операции,
    а чужое устройство, архивный ПК и незарегистрированное устройство получают отказ
    при нулевом счётчике обращений к группам.
    """
    repository = CountingWorkstationRepository()
    groups = CountingGroupRepository()
    await groups.save(WorkstationGroup(id="vip", name="VIP", theme="vip", accent_color="#ff0000"))
    workstations = WorkstationService(repository, groups=groups)
    target = await workstations.register(
        "target",
        "Target PC",
        group_id="vip",
        session_mode=WorkstationSessionMode.LOCAL_LEDGER,
    )
    archived = await workstations.register(
        "archived",
        "Archived PC",
        group_id="vip",
        session_mode=WorkstationSessionMode.LOCAL_LEDGER,
    )
    await workstations.register(
        "foreign",
        "Foreign PC",
        group_id="vip",
        session_mode=WorkstationSessionMode.LOCAL_LEDGER,
    )
    await workstations.archive(archived.id)
    groups.reset()
    repository.reset()

    class Operations:
        async def pending_for_target(self, target_workstation_id: uuid.UUID):
            assert target_workstation_id == target.id
            return None

    preparation = V2TransferPreparationService(workstations, Operations(), object())
    tokens = JwtTokenService(Settings(jwt_secret="test-secret-with-at-least-32-bytes-long"))

    def metadata(device_id: str):
        token, _ = tokens.issue_access_token(
            Principal(
                device_id,
                SubjectType.DEVICE,
                frozenset({"device"}),
                frozenset({"workstations.connect"}),
            )
        )
        return (("authorization", f"Bearer {token}"),)

    server = grpc.aio.server()
    offline_session_service_pb2_grpc.add_OfflineSessionServiceServicer_to_server(
        OfflineSessionGrpcService(None, tokens, transfer_preparation=preparation),
        server,
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            stub = offline_session_service_pb2_grpc.OfflineSessionServiceStub(channel)
            response = await stub.GetPendingTransfer(
                offline_session_service_pb2.GetPendingTransferRequest(device_id="target"),
                metadata=metadata("target"),
            )
            assert not response.HasField("operation")
            assert (groups.get_calls, groups.list_calls) == (0, 0)
            assert (
                repository.get_by_device_calls,
                repository.get_calls,
                repository.list_calls,
            ) == (1, 0, 0)

            with pytest.raises(grpc.aio.AioRpcError) as foreign:
                await stub.GetPendingTransfer(
                    offline_session_service_pb2.GetPendingTransferRequest(device_id="target"),
                    metadata=metadata("foreign"),
                )
            assert foreign.value.code() is grpc.StatusCode.PERMISSION_DENIED

            with pytest.raises(grpc.aio.AioRpcError) as archived_error:
                await stub.GetPendingTransfer(
                    offline_session_service_pb2.GetPendingTransferRequest(device_id="archived"),
                    metadata=metadata("archived"),
                )
            assert archived_error.value.code() is grpc.StatusCode.NOT_FOUND
            assert (groups.get_calls, groups.list_calls) == (0, 0)

            with pytest.raises(grpc.aio.AioRpcError) as unregistered:
                await stub.GetPendingTransfer(
                    offline_session_service_pb2.GetPendingTransferRequest(device_id="missing"),
                    metadata=metadata("missing"),
                )
            assert unregistered.value.code() is grpc.StatusCode.NOT_FOUND
            assert (groups.get_calls, groups.list_calls) == (0, 0)
            assert (
                repository.get_by_device_calls,
                repository.get_calls,
                repository.list_calls,
            ) == (3, 0, 0)
    finally:
        await server.stop(None)
