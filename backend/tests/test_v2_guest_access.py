import dataclasses
import datetime
import os
import uuid

import grpc
import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from gameclub.v2 import offline_session_service_pb2, offline_session_service_pb2_grpc
from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.config import Settings
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.auth.infrastructure.jwt import JwtTokenService
from gameclub_backend.modules.clients.infrastructure.memory import InMemoryClientRepository
from gameclub_backend.modules.direct_payments.domain import DirectPaymentStatus, GuestSessionPayment
from gameclub_backend.modules.eventing_v2.application.guest_access import (
    GUEST_SOURCE,
    GuestAccessGrant,
    V2GuestAccessService,
)
from gameclub_backend.modules.eventing_v2.infrastructure.guest_access_memory import (
    InMemoryGuestAccessGrantRepository,
)
from gameclub_backend.modules.payment_methods.domain import PaymentPart
from gameclub_backend.modules.reservations.application.service import ReservationService
from gameclub_backend.modules.reservations.infrastructure.memory import (
    InMemoryReservationRepository,
)
from gameclub_backend.modules.sessions.application.service import SessionService
from gameclub_backend.modules.sessions.domain import Session, SessionStatus
from gameclub_backend.modules.sessions.infrastructure.memory import InMemorySessionRepository
from gameclub_backend.modules.workstations.application.service import WorkstationService
from gameclub_backend.modules.workstations.domain import (
    Workstation,
    WorkstationGroup,
    WorkstationSessionMode,
    WorkstationStatus,
)
from gameclub_backend.modules.workstations.infrastructure.groups_memory import (
    InMemoryWorkstationGroupRepository,
)
from gameclub_backend.modules.workstations.infrastructure.memory import (
    InMemoryWorkstationRepository,
)
from gameclub_backend.presentation.grpc.services import OfflineSessionGrpcService

pytestmark = pytest.mark.unit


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


class CountingGrantRepository(InMemoryGuestAccessGrantRepository):
    def __init__(self) -> None:
        super().__init__()
        self.pending_calls = 0

    async def get_pending_for_workstation(
        self, workstation_id, now, session_id=None, applied_grant_ids=()
    ) -> GuestAccessGrant | None:
        self.pending_calls += 1
        return await super().get_pending_for_workstation(
            workstation_id, now, session_id, applied_grant_ids
        )


class FakeWorkstations:
    def __init__(self, workstation: Workstation) -> None:
        self.workstation = workstation

    async def get(self, workstation_id: uuid.UUID) -> Workstation | None:
        return self.workstation if workstation_id == self.workstation.id else None

    async def get_by_device_id(self, device_id: str) -> Workstation:
        if device_id != self.workstation.device_id:
            raise ValueError("device not found")
        return self.workstation

    async def get_device_workstation(self, device_id: str):
        return await self.get_by_device_id(device_id)


class FakeRepository:
    def __init__(self) -> None:
        self.items: dict[uuid.UUID, Session] = {}

    async def get_active_for_workstation(self, workstation_id: uuid.UUID):
        return next(
            (
                item
                for item in self.items.values()
                if item.workstation_id == workstation_id and item.status is SessionStatus.ACTIVE
            ),
            None,
        )

    async def get_by_idempotency_key(self, key: str):
        return next((item for item in self.items.values() if item.idempotency_key == key), None)

    async def get(self, session_id: uuid.UUID):
        return self.items.get(session_id)


class FakeTariffs:
    async def get_tariff(self, tariff_id: uuid.UUID):
        return type(
            "Tariff",
            (),
            {"name": "Гостевой час", "duration_minutes": 60, "id": tariff_id},
        )()


class FakeSessions:
    def __init__(self, workstation: Workstation) -> None:
        self._repository = FakeRepository()
        self._tariffs = FakeTariffs()
        self.workstation = workstation

    async def list(self, workstation_id, active_only=False):
        return [
            item
            for item in self._repository.items.values()
            if item.workstation_id == workstation_id
            and (not active_only or item.status is SessionStatus.ACTIVE)
        ]

    async def get(self, session_id):
        session = await self._repository.get(session_id)
        if session is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Session not found")
        return session

    async def start(self, **kwargs):
        existing = await self._repository.get_by_idempotency_key(kwargs["idempotency_key"])
        if existing is not None:
            return existing
        now = datetime.datetime.now(datetime.UTC)
        session = Session(
            id=uuid.uuid4(),
            workstation_id=kwargs["workstation_id"],
            client_id=None,
            guest_name=kwargs["guest_name"],
            status=SessionStatus.ACTIVE,
            started_at=now,
            ended_at=None,
            source=kwargs["source"],
            created_by=kwargs["created_by"],
            created_at=now,
            idempotency_key=kwargs["idempotency_key"],
            guest_id=kwargs.get("guest_id"),
            tariff_id=kwargs.get("tariff_id"),
            tariff_quantity=kwargs["tariff_quantity"],
            guest_payment_id=kwargs["guest_payment_id"],
        )
        self._repository.items[session.id] = session
        return session

    async def stop(self, session_id: uuid.UUID, device_id: str):
        session = await self._repository.get(session_id)
        stopped = session.stop(datetime.datetime.now(datetime.UTC))
        self._repository.items[session_id] = stopped
        return stopped


class FakeSigner:
    def sign(self, payload: bytes) -> bytes:
        return b"signature:" + payload[:8]


def make_payment(workstation_id: uuid.UUID, tariff_id: uuid.UUID) -> GuestSessionPayment:
    now = datetime.datetime.now(datetime.UTC)
    return GuestSessionPayment(
        id=uuid.uuid4(),
        workstation_id=workstation_id,
        tariff_id=tariff_id,
        tariff_quantity=1,
        guest_id=None,
        guest_name="Гость",
        total_price_cents=100,
        payment_parts=(PaymentPart(method="transfer", amount_cents=100),),
        cash_shift_id=None,
        status=DirectPaymentStatus.CONFIRMED,
        idempotency_key="payment-key",
        created_at=now,
    )


@pytest.mark.asyncio
async def test_guest_v2_access_is_prepared_redeemed_and_idempotent() -> None:
    """
    Проверяет, что гостевой доступ готовится, выдаётся идемпотентно, повторный
    stop оставляет сеанс завершённым, а прогон после stop и чужая сессия отклоняются.
    """
    workstation = Workstation(
        id=uuid.uuid4(),
        device_id="guest-device",
        name="PC-01",
        status=WorkstationStatus.ONLINE,
        session_mode=WorkstationSessionMode.LOCAL_LEDGER,
    )
    tariff_id = uuid.uuid4()
    payment = make_payment(workstation.id, tariff_id)

    class Payments:
        async def get(self, payment_id: uuid.UUID):
            return payment if payment_id == payment.id else None

    sessions = FakeSessions(workstation)
    service = V2GuestAccessService(
        payments=Payments(),
        workstations=FakeWorkstations(workstation),
        sessions=sessions,
        grants=InMemoryGuestAccessGrantRepository(),
        signing_key_id="test-key",
        signer=FakeSigner(),
    )

    grant = await service.prepare(payment.id)
    first = await service.redeem(workstation.device_id)
    second = await service.redeem(workstation.device_id)

    assert first.payload.grant_id == str(grant.id)
    assert first.payload.session_id == second.payload.session_id
    assert first == second
    session_id = uuid.UUID(first.payload.session_id)
    assert sessions._repository.items[session_id].source == GUEST_SOURCE

    await service.stop(workstation.device_id, session_id, payment.id)
    stopped = await sessions._repository.get(session_id)
    assert stopped.status is SessionStatus.COMPLETED
    await service.stop(workstation.device_id, session_id, payment.id)
    assert await sessions._repository.get(session_id) == stopped

    for _ in range(2):
        with pytest.raises(ApplicationError) as stopped:
            await service.redeem(workstation.device_id, session_id, (grant.id,))
        assert stopped.value.code is ErrorCode.CONFLICT
        assert stopped.value.message == "Guest session is no longer active"

    sessions._repository.items[session_id] = dataclasses.replace(
        sessions._repository.items[session_id], workstation_id=uuid.uuid4()
    )
    with pytest.raises(ApplicationError) as foreign:
        await service.redeem(workstation.device_id, session_id)
    assert foreign.value.code is ErrorCode.PERMISSION_DENIED


async def test_paid_guest_redeems_only_after_operator_activates_the_linked_reservation() -> None:
    pc = Workstation(
        id=uuid.uuid4(),
        device_id="guest-booking-device",
        name="PC-01",
        status=WorkstationStatus.ONLINE,
        session_mode=WorkstationSessionMode.LOCAL_LEDGER,
    )
    workstations = FakeWorkstations(pc)
    clients = InMemoryClientRepository()
    reservations = ReservationService(InMemoryReservationRepository(), workstations, clients)
    start = datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=1)
    booking = await reservations.create([pc.id], start, start + datetime.timedelta(hours=1), "op")
    payment = dataclasses.replace(
        make_payment(pc.id, uuid.uuid4()), reservation_id=booking.id, duration_minutes=60
    )

    class Payments:
        async def get(self, payment_id: uuid.UUID) -> GuestSessionPayment:
            assert payment_id == payment.id
            return payment

    payments = Payments()
    sessions = SessionService(
        InMemorySessionRepository(),
        workstations,
        clients,
        reservations=reservations,
        guest_payments=payments,
    )
    service = V2GuestAccessService(
        payments=payments,
        workstations=workstations,
        sessions=sessions,
        grants=InMemoryGuestAccessGrantRepository(),
        signing_key_id="test-key",
        signer=FakeSigner(),
    )
    await service.prepare(payment.id)
    with pytest.raises(ApplicationError, match="guest_reservation_protected"):
        await service.redeem(pc.device_id)
    await reservations.activate(booking.id)
    access = await service.redeem(pc.device_id)
    session = await sessions.get(uuid.UUID(access.payload.session_id))
    assert session.reservation_id == booking.id


@pytest.mark.asyncio
async def test_guest_additions_keep_session_queue_order_and_cannot_survive_exit() -> None:
    workstation = Workstation(
        id=uuid.uuid4(),
        device_id="guest-device",
        name="PC-01",
        status=WorkstationStatus.ONLINE,
        session_mode=WorkstationSessionMode.LOCAL_LEDGER,
    )
    first_payment = make_payment(workstation.id, uuid.uuid4())
    payments = {first_payment.id: first_payment}

    class Payments:
        async def get(self, payment_id):
            return payments.get(payment_id)

    sessions = FakeSessions(workstation)
    grants = InMemoryGuestAccessGrantRepository()
    service = V2GuestAccessService(
        payments=Payments(),
        workstations=FakeWorkstations(workstation),
        sessions=sessions,
        grants=grants,
        signing_key_id="key",
        signer=FakeSigner(),
    )
    initial_grant = await service.prepare(first_payment.id)
    initial = await service.redeem(workstation.device_id)
    session_id = uuid.UUID(initial.payload.session_id)
    assert await service.prepare(first_payment.id) == await grants.get_by_payment(first_payment.id)
    addition = dataclasses.replace(
        make_payment(workstation.id, uuid.uuid4()),
        session_id=session_id,
        duration_minutes=90,
        tariff_name="Полтора часа",
        reservation_id=uuid.uuid4(),
        tariff_quantity=2,
    )
    payments[addition.id] = addition
    extension = await service.prepare(addition.id)
    # Initial clients must never receive a paid addition as a new access grant.
    assert (await service.redeem(workstation.device_id)).payload.schema_version == 1
    signed = await service.redeem(workstation.device_id, session_id, (initial_grant.id,))
    assert signed.payload.schema_version == 2
    assert signed.payload.session_id == str(session_id)
    assert signed.payload.duration_minutes == 90
    assert signed.payload.tariff_quantity == 2
    assert signed.payload.tariff_id == str(addition.tariff_id)
    assert await service.redeem(workstation.device_id, session_id, (initial_grant.id,)) == signed
    assert len(sessions._repository.items) == 1
    second_payment = dataclasses.replace(
        make_payment(workstation.id, uuid.uuid4()), session_id=session_id
    )
    payments[second_payment.id] = second_payment
    second_grant = await service.prepare(second_payment.id)
    assert await service.redeem(workstation.device_id, session_id, (initial_grant.id,)) == signed
    second = await service.redeem(
        workstation.device_id, session_id, (initial_grant.id, extension.id)
    )
    assert second.payload.grant_id == str(second_grant.id)
    with pytest.raises(ApplicationError, match="No pending"):
        await service.redeem(
            workstation.device_id, session_id, (initial_grant.id, extension.id, second_grant.id)
        )
    await service.stop(workstation.device_id, session_id, first_payment.id)
    with pytest.raises(ApplicationError, match="no longer active"):
        await service.redeem(workstation.device_id, session_id)
    with pytest.raises(ApplicationError, match="no longer active"):
        await service.prepare(addition.id)
    # A new guest starts with only their own paid package, despite old additions.
    new_payment = make_payment(workstation.id, uuid.uuid4())
    payments[new_payment.id] = new_payment
    new_grant = await service.prepare(new_payment.id)
    new_signed = await service.redeem(workstation.device_id)
    assert new_signed.payload.grant_id == str(new_grant.id)
    assert new_signed.payload.session_id != str(session_id)


@pytest.mark.asyncio
async def test_grpc_guest_redeem_polling_skips_group_theme_lookup() -> None:
    """
    Проверяет, что выдача гостевого доступа через gRPC не читает группу места:
    пустой запрос делает одно чтение места и запрос гранта, чужое устройство
    получает отказ, архивный и незарегистрированный ПК — NOT_FOUND,
    не-LOCAL_LEDGER ПК — конфликт, а успешный redeem заполняет зону из group_id.
    """
    repository = CountingWorkstationRepository()
    groups = CountingGroupRepository()
    await groups.save(WorkstationGroup(id="vip", name="VIP", theme="vip", accent_color="#ff0000"))
    workstations = WorkstationService(repository, groups=groups)
    workstation = await workstations.register(
        "guest-device",
        "PC-01",
        group_id="vip",
        session_mode=WorkstationSessionMode.LOCAL_LEDGER,
    )
    await workstations.register(
        "server-device",
        "PC-02",
        group_id="vip",
        session_mode=WorkstationSessionMode.SERVER_OWNED,
    )
    archived = await workstations.register(
        "archived-device",
        "PC-03",
        group_id="vip",
        session_mode=WorkstationSessionMode.LOCAL_LEDGER,
    )

    payment = make_payment(workstation.id, uuid.uuid4())
    archived_payment = make_payment(archived.id, uuid.uuid4())
    payments = {payment.id: payment, archived_payment.id: archived_payment}

    class Payments:
        async def get(self, payment_id: uuid.UUID) -> GuestSessionPayment | None:
            return payments.get(payment_id)

    sessions = FakeSessions(workstation)
    grants = CountingGrantRepository()
    service = V2GuestAccessService(
        payments=Payments(),
        workstations=workstations,
        sessions=sessions,
        grants=grants,
        signing_key_id="test-key",
        signer=FakeSigner(),
    )
    await service.prepare(archived_payment.id)
    await workstations.archive(archived.id)
    groups.reset()
    repository.reset()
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
        OfflineSessionGrpcService(None, tokens, guest_access=service), server
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            stub = offline_session_service_pb2_grpc.OfflineSessionServiceStub(channel)
            with pytest.raises(grpc.aio.AioRpcError) as missing:
                await stub.RedeemGuestAccess(
                    offline_session_service_pb2.RedeemGuestAccessRequest(device_id="guest-device"),
                    metadata=metadata("guest-device"),
                )
            assert missing.value.code() is grpc.StatusCode.NOT_FOUND
            assert (groups.get_calls, groups.list_calls) == (0, 0)
            assert (
                repository.get_by_device_calls,
                repository.get_calls,
                repository.list_calls,
            ) == (1, 0, 0)
            assert grants.pending_calls == 1

            with pytest.raises(grpc.aio.AioRpcError) as archived_error:
                await stub.RedeemGuestAccess(
                    offline_session_service_pb2.RedeemGuestAccessRequest(
                        device_id="archived-device"
                    ),
                    metadata=metadata("archived-device"),
                )
            assert archived_error.value.code() is grpc.StatusCode.NOT_FOUND
            assert (groups.get_calls, groups.list_calls) == (0, 0)
            assert (
                repository.get_by_device_calls,
                repository.get_calls,
                repository.list_calls,
            ) == (2, 0, 0)
            assert grants.pending_calls == 1

            with pytest.raises(grpc.aio.AioRpcError) as foreign:
                await stub.RedeemGuestAccess(
                    offline_session_service_pb2.RedeemGuestAccessRequest(device_id="guest-device"),
                    metadata=metadata("foreign"),
                )
            assert foreign.value.code() is grpc.StatusCode.PERMISSION_DENIED
            assert repository.get_by_device_calls == 2

            with pytest.raises(grpc.aio.AioRpcError) as not_v2:
                await stub.RedeemGuestAccess(
                    offline_session_service_pb2.RedeemGuestAccessRequest(device_id="server-device"),
                    metadata=metadata("server-device"),
                )
            assert not_v2.value.code() is grpc.StatusCode.ALREADY_EXISTS
            assert not_v2.value.details() == "Guest V2 access requires a V2 workstation"
            assert (groups.get_calls, groups.list_calls) == (0, 0)
            assert (
                repository.get_by_device_calls,
                repository.get_calls,
                repository.list_calls,
            ) == (3, 0, 0)
            assert grants.pending_calls == 1

            with pytest.raises(grpc.aio.AioRpcError) as unregistered:
                await stub.RedeemGuestAccess(
                    offline_session_service_pb2.RedeemGuestAccessRequest(device_id="missing"),
                    metadata=metadata("missing"),
                )
            assert unregistered.value.code() is grpc.StatusCode.NOT_FOUND
            assert (groups.get_calls, groups.list_calls) == (0, 0)
            assert (
                repository.get_by_device_calls,
                repository.get_calls,
                repository.list_calls,
            ) == (4, 0, 0)
            assert grants.pending_calls == 1

            grant = await service.prepare(payment.id)
            groups.reset()
            repository.reset()
            signed = await stub.RedeemGuestAccess(
                offline_session_service_pb2.RedeemGuestAccessRequest(device_id="guest-device"),
                metadata=metadata("guest-device"),
            )
            assert signed.payload.grant_id == str(grant.id)
            assert signed.payload.workstation_zone_id == "vip"
            assert (groups.get_calls, groups.list_calls) == (0, 0)
            assert (
                repository.get_by_device_calls,
                repository.get_calls,
                repository.list_calls,
            ) == (1, 0, 0)
            assert grants.pending_calls == 2
    finally:
        await server.stop(None)


@pytest.mark.integration
@pytest.mark.postgres
@pytest.mark.asyncio
async def test_postgres_guest_payment_and_queue_persist_across_repository_restart() -> None:
    from sqlalchemy import text

    from gameclub_backend.modules.direct_payments.infrastructure.postgres import (
        PostgresGuestSessionPaymentRepository,
    )
    from gameclub_backend.modules.eventing_v2.application.guest_access import GuestAccessGrant
    from gameclub_backend.modules.eventing_v2.infrastructure.guest_access_postgres import (
        PostgresGuestAccessGrantRepository,
    )

    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN to test guest queue persistence")
    engine = create_async_engine(dsn)
    workstation_id, session_id = uuid.uuid4(), uuid.uuid4()
    now = datetime.datetime.now(datetime.UTC)
    payment = dataclasses.replace(
        make_payment(workstation_id, uuid.uuid4()),
        session_id=session_id,
        idempotency_key=f"guest-queue-{uuid.uuid4()}",
        duration_minutes=90,
        tariff_name="Полтора часа",
        reservation_id=uuid.uuid4(),
    )
    grant = GuestAccessGrant(
        id=uuid.uuid4(),
        payment_id=payment.id,
        workstation_id=workstation_id,
        session_id=session_id,
        is_extension=True,
        expires_at=now - datetime.timedelta(minutes=1),
    )
    try:
        payments = PostgresGuestSessionPaymentRepository(lambda: engine)
        assert await payments.save(payment) == payment
        assert (
            await PostgresGuestSessionPaymentRepository(lambda: engine).get(payment.id) == payment
        )
        with pytest.raises(ValueError, match="another payment"):
            await payments.save(dataclasses.replace(payment, session_id=uuid.uuid4()))
        await PostgresGuestAccessGrantRepository(lambda: engine).save(grant)
        grants = PostgresGuestAccessGrantRepository(lambda: engine)
        assert await grants.get_pending_for_workstation(workstation_id, now) is None
        assert await grants.get_pending_for_workstation(workstation_id, now, session_id) == grant
        signed = dataclasses.replace(
            grant, payload=b"snapshot", signature=b"signature", signing_key_id="key"
        )
        assert await grants.save(signed) == signed
        assert (
            await PostgresGuestAccessGrantRepository(lambda: engine).get_pending_for_workstation(
                workstation_id,
                now,
                session_id,
            )
            == signed
        )
        assert (
            await grants.get_pending_for_workstation(workstation_id, now, session_id, (grant.id,))
            is None
        )
        assert await grants.get_pending_for_workstation(workstation_id, now, uuid.uuid4()) is None
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM v2_guest_access_grants WHERE id = :id"), {"id": grant.id}
            )
            await connection.execute(
                text("DELETE FROM guest_session_payments WHERE id = :id"), {"id": payment.id}
            )
        await engine.dispose()
