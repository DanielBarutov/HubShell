import dataclasses
import datetime
import typing
import uuid

import grpc
from google.protobuf import empty_pb2, timestamp_pb2

from gameclub.v1 import (
    clients_pb2,
    clients_pb2_grpc,
)
from gameclub.v2 import (
    device_control_service_pb2,
    device_control_service_pb2_grpc,
    offline_session_service_pb2,
    offline_session_service_pb2_grpc,
    offline_session_snapshot_pb2,
)
from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.auth.infrastructure.jwt import (
    InvalidTokenError,
    JwtTokenService,
)
from gameclub_backend.modules.clients.application.bonus import (
    BonusPurchaseConfirmation,
    StaleBonusQuoteError,
)
from gameclub_backend.modules.clients.application.portal import (
    ClientPortalService,
    ClientPortalSnapshot,
)
from gameclub_backend.modules.clients.domain import Client
from gameclub_backend.modules.eventing_v2.application.bonus_budget import BonusBudgetRequest
from gameclub_backend.modules.eventing_v2.application.guest_access import V2GuestAccessService
from gameclub_backend.modules.eventing_v2.application.login import V2OfflineLoginService
from gameclub_backend.modules.eventing_v2.application.transfer_commit import V2TransferCommitService
from gameclub_backend.modules.eventing_v2.application.transfer_start import V2TransferStartService
from gameclub_backend.modules.game_saves.application.ports import GameSavesSettingsProvider
from gameclub_backend.modules.notifications.application.service import NotificationRuleService
from gameclub_backend.modules.post_login_notification.application.ports import (
    PostLoginNotificationSettingsProvider,
)
from gameclub_backend.modules.reservations.application.ports import ReservationEntryLookup
from gameclub_backend.modules.sessions.application.v2_transfer import (
    V2TransferCheckpoint,
    V2TransferPreparationService,
    V2TransferReservation,
    V2TransferTargetService,
)
from gameclub_backend.modules.workstations.application.commands import (
    WorkstationCommandService,
)
from gameclub_backend.modules.workstations.application.service import WorkstationService
from gameclub_backend.modules.workstations.domain import (
    WorkstationStatus,
)
from gameclub_backend.modules.workstations.domain_commands import (
    WorkstationCommand,
)
from gameclub_backend.modules.workstations.domain_windows import (
    FAILED_REASON_CODES,
    WindowsRestrictionsReport,
)


async def require_principal(
    context: grpc.aio.ServicerContext,
    token_service: JwtTokenService | None,
) -> Principal:
    if token_service is None:
        await context.abort(grpc.StatusCode.UNAUTHENTICATED, "Authentication is not configured")
        raise AssertionError("context.abort must not return")
    metadata = dict(context.invocation_metadata())
    authorization = metadata.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        await context.abort(grpc.StatusCode.UNAUTHENTICATED, "Bearer token is required")
        raise AssertionError("context.abort must not return")
    assert token_service is not None
    try:
        principal = token_service.validate_access_token(token)
    except InvalidTokenError:
        await context.abort(grpc.StatusCode.UNAUTHENTICATED, "Invalid bearer token")
        raise AssertionError("context.abort must not return") from None
    return principal


async def require_operator(
    context: grpc.aio.ServicerContext,
    token_service: JwtTokenService | None,
    permission: str,
) -> Principal:
    principal = await require_principal(context, token_service)
    if not principal.can(permission):
        await context.abort(grpc.StatusCode.PERMISSION_DENIED, "Permission denied")
        raise AssertionError("context.abort must not return")
    return principal


async def require_session_actor(
    context: grpc.aio.ServicerContext,
    token_service: JwtTokenService | None,
    device_id: str,
) -> Principal:
    principal = await require_principal(context, token_service)
    if principal.can("sessions.manage"):
        return principal
    if (
        principal.subject_type is SubjectType.DEVICE
        and principal.subject_id == device_id
        and principal.can("workstations.connect")
    ):
        return principal
    await context.abort(grpc.StatusCode.PERMISSION_DENIED, "Session identity is not permitted")
    raise AssertionError("context.abort must not return")


async def require_device(
    context: grpc.aio.ServicerContext,
    token_service: JwtTokenService | None,
    device_id: str,
) -> Principal:
    principal = await require_principal(context, token_service)
    if (
        principal.subject_type is not SubjectType.DEVICE
        or principal.subject_id != device_id
        or not principal.can("workstations.connect")
    ):
        await context.abort(grpc.StatusCode.PERMISSION_DENIED, "Device identity is not permitted")
    return principal


async def require_client_portal(
    context: grpc.aio.ServicerContext,
    token_service: JwtTokenService | None,
    client_id: str,
    device_id: str,
    *,
    allow_password_reset: bool = False,
) -> Principal:
    principal = await require_principal(context, token_service)
    if (
        principal.subject_type is not SubjectType.CLIENT
        or principal.subject_id != client_id
        or principal.device_id != device_id
        or not principal.can("client.portal")
        or (principal.password_reset_required and not allow_password_reset)
    ):
        await context.abort(
            grpc.StatusCode.PERMISSION_DENIED,
            "Client portal identity is not permitted",
        )
    return principal


async def require_workstation_actor(
    context: grpc.aio.ServicerContext,
    token_service: JwtTokenService | None,
    device_id: str,
) -> Principal:
    principal = await require_principal(context, token_service)
    is_matching_device = (
        principal.subject_type is SubjectType.DEVICE
        and principal.subject_id == device_id
        and principal.can("workstations.connect")
    )
    if not is_matching_device and not principal.can("workstations.manage"):
        await context.abort(grpc.StatusCode.PERMISSION_DENIED, "Device identity is not permitted")
    return principal


def to_timestamp(value: datetime.datetime | None) -> timestamp_pb2.Timestamp | None:
    if value is None:
        return None
    timestamp = timestamp_pb2.Timestamp()
    timestamp.FromDatetime(value)
    return timestamp


def parse_uuid(value: str, field_name: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as error:
        raise ValueError(f"{field_name} must be a valid UUID") from error


async def abort_application_error(
    context: grpc.aio.ServicerContext,
    error: ApplicationError,
) -> typing.NoReturn:
    status_codes = {
        ErrorCode.INVALID_ARGUMENT: grpc.StatusCode.INVALID_ARGUMENT,
        ErrorCode.UNAUTHENTICATED: grpc.StatusCode.UNAUTHENTICATED,
        ErrorCode.PERMISSION_DENIED: grpc.StatusCode.PERMISSION_DENIED,
        ErrorCode.NOT_FOUND: grpc.StatusCode.NOT_FOUND,
        ErrorCode.CONFLICT: grpc.StatusCode.ALREADY_EXISTS,
        ErrorCode.DEPENDENCY_UNAVAILABLE: grpc.StatusCode.UNAVAILABLE,
        ErrorCode.INTERNAL: grpc.StatusCode.INTERNAL,
    }
    await context.abort(status_codes[error.code], error.message)
    raise AssertionError("context.abort must not return")


def to_client_proto(client: Client) -> clients_pb2.Client:
    response = clients_pb2.Client(
        id=str(client.id),
        nickname=client.nickname,
        phone=client.phone or "",
        discount_category=client.discount_category or "",
        balance_cents=client.balance_cents,
        balance_bonus=client.balance_bonus,
    )
    created_at = to_timestamp(client.created_at)
    updated_at = to_timestamp(client.updated_at)
    blocked_at = to_timestamp(client.blocked_at)
    if created_at is not None:
        response.created_at.CopyFrom(created_at)
    if updated_at is not None:
        response.updated_at.CopyFrom(updated_at)
    if blocked_at is not None:
        response.blocked_at.CopyFrom(blocked_at)
    return response


def to_portal_snapshot_proto(
    snapshot: ClientPortalSnapshot,
) -> clients_pb2.ClientPortalSnapshot:
    response = clients_pb2.ClientPortalSnapshot(
        client=to_client_proto(snapshot.client),
        balance_operations=[
            clients_pb2.PortalBalanceOperation(
                id=str(operation.id),
                operation_type=operation.operation_type.value,
                amount_cents=operation.amount_cents,
                bonus_amount=operation.bonus_amount,
                reason=operation.reason,
                created_at=to_timestamp(operation.created_at),
                payment_parts=[
                    clients_pb2.PaymentPart(
                        method=part.method,
                        amount_cents=part.amount_cents,
                        reference=part.reference or "",
                    )
                    for part in operation.payment_parts
                ],
            )
            for operation in snapshot.balance_operations
        ],
        sessions=[
            clients_pb2.PortalSession(
                id=str(session.id),
                workstation_id=str(session.workstation_id),
                status=session.status.value,
                started_at=to_timestamp(session.started_at),
                ended_at=to_timestamp(session.ended_at),
                tariff_id=str(session.tariff_id) if session.tariff_id else "",
                tariff_quantity=session.tariff_quantity,
                tariff_name=(
                    snapshot.tariff_names.get(session.tariff_id, "") if session.tariff_id else ""
                ),
                workstation_name=snapshot.workstation_names.get(session.workstation_id, ""),
                duration_minutes=snapshot.session_duration_minutes.get(session.id, 0),
            )
            for session in snapshot.sessions
        ],
        charges=[
            clients_pb2.PortalCharge(
                id=str(charge.id),
                session_id=str(charge.session_id),
                tariff_id=str(charge.tariff_id),
                duration_minutes=charge.duration_minutes,
                amount_cents=charge.amount_cents,
                created_at=to_timestamp(charge.created_at),
                tariff_name=snapshot.tariff_names.get(charge.tariff_id, ""),
            )
            for charge in snapshot.charges
        ],
        purchases=[
            clients_pb2.PortalPurchase(
                id=str(purchase.id),
                product_name=purchase.product_name,
                quantity=purchase.quantity,
                total_price_cents=purchase.total_price_cents,
                payment_method=purchase.payment_method.value,
                created_at=to_timestamp(purchase.created_at),
                payment_parts=[
                    clients_pb2.PaymentPart(
                        method=part.method,
                        amount_cents=part.amount_cents,
                        reference=part.reference or "",
                    )
                    for part in purchase.payment_parts
                ],
            )
            for purchase in snapshot.purchases
        ],
        available_time_minutes=snapshot.available_time_minutes,
        payment_methods=[
            clients_pb2.PortalPaymentMethod(key=key, name=name)
            for key, name in sorted(snapshot.payment_method_names.items())
        ],
        entitlements=[
            clients_pb2.PortalEntitlement(
                id=str(item.id),
                tariff_id=str(item.tariff_id),
                zone_id=item.zone_id or "",
                duration_minutes=item.duration_minutes,
                remaining_minutes=item.remaining_minutes,
                price_cents=item.price_cents,
                queue_position=item.queue_position,
                status=item.status.value,
                time_restricted=item.time_restricted,
                sale_window_start_minute=item.sale_window_start_minute or 0,
                sale_window_end_minute=item.sale_window_end_minute or 0,
                usage_window_start_minute=item.usage_window_start_minute or 0,
                usage_window_end_minute=item.usage_window_end_minute or 0,
                window_timezone=item.window_timezone or "",
                audience=item.audience.value,
                tariff_name=snapshot.tariff_names.get(item.tariff_id, ""),
                purchased_at=to_timestamp(item.purchased_at),
                activated_at=to_timestamp(item.activated_at),
            )
            for item in snapshot.entitlements
        ],
        tariffs=[
            clients_pb2.PortalTariff(
                id=str(tariff.id),
                name=tariff.name,
                zone_id=tariff.group_id or "",
                duration_minutes=tariff.duration_minutes,
                price_cents=tariff.price_cents,
                time_restricted=tariff.time_restricted,
                sale_window_start_minute=tariff.sale_window_start_minute or 0,
                sale_window_end_minute=tariff.sale_window_end_minute or 0,
                usage_window_start_minute=tariff.usage_window_start_minute or 0,
                usage_window_end_minute=tariff.usage_window_end_minute or 0,
                window_timezone=tariff.window_timezone or "",
                audience=tariff.audience.value,
            )
            for tariff in snapshot.tariffs
        ],
        reservations=[
            clients_pb2.PortalReservation(
                id=str(reservation.id),
                workstation_ids=[str(item) for item in reservation.workstation_ids],
                start_at=to_timestamp(reservation.start_at),
                end_at=to_timestamp(reservation.end_at),
                status=reservation.status.value,
                tariff_id=str(reservation.tariff_id) if reservation.tariff_id else "",
            )
            for reservation in snapshot.reservations
        ],
    )
    return response


def to_v2_portal_snapshot_proto(
    snapshot: ClientPortalSnapshot,
) -> offline_session_service_pb2.OfflinePortalSnapshot:
    response = offline_session_service_pb2.OfflinePortalSnapshot(
        client_id=str(snapshot.client.id),
        nickname=snapshot.client.nickname,
        phone=snapshot.client.phone or "",
        balance_cents=snapshot.client.balance_cents,
        balance_bonus=snapshot.client.balance_bonus,
        bonus_wallet=(
            offline_session_service_pb2.OfflineBonusWallet(
                **dataclasses.asdict(snapshot.bonus_wallet)
            )
            if snapshot.bonus_wallet is not None
            else None
        ),
        available_time_minutes=snapshot.available_time_minutes,
        payment_methods=[
            offline_session_service_pb2.OfflinePaymentMethod(key=key, name=name)
            for key, name in sorted(snapshot.payment_method_names.items())
        ],
    )
    response.balance_operations.extend(
        offline_session_service_pb2.OfflineBalanceOperation(
            id=str(operation.id),
            operation_type=operation.operation_type.value,
            amount_cents=operation.amount_cents,
            bonus_amount=operation.bonus_amount,
            reason=operation.reason,
            created_at=operation.created_at.isoformat(),
            payment_parts=[
                offline_session_service_pb2.OfflinePaymentPart(
                    method=part.method,
                    amount_cents=part.amount_cents,
                    reference=part.reference or "",
                )
                for part in operation.payment_parts
            ],
        )
        for operation in snapshot.balance_operations
    )
    response.sessions.extend(
        offline_session_service_pb2.OfflinePortalSession(
            id=str(session.id),
            workstation_id=str(session.workstation_id),
            status=session.status.value,
            started_at=session.started_at.isoformat(),
            ended_at=session.ended_at.isoformat() if session.ended_at else "",
            tariff_id=str(session.tariff_id) if session.tariff_id else "",
            tariff_name=(
                snapshot.tariff_names.get(session.tariff_id, "") if session.tariff_id else ""
            ),
            tariff_quantity=session.tariff_quantity,
            workstation_name=snapshot.workstation_names.get(session.workstation_id, ""),
            duration_minutes=snapshot.session_duration_minutes.get(session.id, 0),
        )
        for session in snapshot.sessions
    )
    response.charges.extend(
        offline_session_service_pb2.OfflinePortalCharge(
            id=str(charge.id),
            session_id=str(charge.session_id),
            tariff_id=str(charge.tariff_id),
            duration_minutes=charge.duration_minutes,
            amount_cents=charge.amount_cents,
            tariff_name=snapshot.tariff_names.get(charge.tariff_id, ""),
            created_at=charge.created_at.isoformat(),
        )
        for charge in snapshot.charges
    )
    response.purchases.extend(
        offline_session_service_pb2.OfflinePortalPurchase(
            id=str(purchase.id),
            product_name=purchase.product_name,
            quantity=purchase.quantity,
            total_price_cents=purchase.total_price_cents,
            payment_method=purchase.payment_method.value,
            created_at=purchase.created_at.isoformat(),
            payment_parts=[
                offline_session_service_pb2.OfflinePaymentPart(
                    method=part.method,
                    amount_cents=part.amount_cents,
                    reference=part.reference or "",
                )
                for part in purchase.payment_parts
            ],
        )
        for purchase in snapshot.purchases
    )
    response.entitlements.extend(
        offline_session_service_pb2.OfflinePortalEntitlement(
            id=str(item.id),
            tariff_id=str(item.tariff_id),
            zone_id=item.zone_id or "",
            status=item.status.value,
            duration_minutes=item.duration_minutes,
            remaining_minutes=item.remaining_minutes,
            price_cents=item.price_cents,
            queue_position=item.queue_position,
            tariff_name=snapshot.tariff_names.get(item.tariff_id, ""),
            purchased_at=item.purchased_at.isoformat(),
            activated_at=item.activated_at.isoformat() if item.activated_at else "",
            time_restricted=item.time_restricted,
            sale_window_start_minute=item.sale_window_start_minute or 0,
            sale_window_end_minute=item.sale_window_end_minute or 0,
            usage_window_start_minute=item.usage_window_start_minute or 0,
            usage_window_end_minute=item.usage_window_end_minute or 0,
            window_timezone=item.window_timezone or "",
            audience=item.audience.value,
        )
        for item in snapshot.entitlements
    )
    response.tariffs.extend(
        offline_session_service_pb2.OfflinePortalTariff(
            id=str(tariff.id),
            name=tariff.name,
            zone_id=tariff.group_id or "",
            duration_minutes=tariff.duration_minutes,
            price_cents=tariff.price_cents,
            time_restricted=tariff.time_restricted,
            sale_window_start_minute=tariff.sale_window_start_minute or 0,
            sale_window_end_minute=tariff.sale_window_end_minute or 0,
            usage_window_start_minute=tariff.usage_window_start_minute or 0,
            usage_window_end_minute=tariff.usage_window_end_minute or 0,
            window_timezone=tariff.window_timezone or "",
            audience=tariff.audience.value,
        )
        for tariff in snapshot.tariffs
    )
    response.reservations.extend(
        offline_session_service_pb2.OfflinePortalReservation(
            id=str(reservation.id),
            workstation_ids=[str(item) for item in reservation.workstation_ids],
            start_at=reservation.start_at.isoformat(),
            end_at=reservation.end_at.isoformat(),
            status=reservation.status.value,
            tariff_id=str(reservation.tariff_id) if reservation.tariff_id else "",
        )
        for reservation in snapshot.reservations
    )
    response.tasks.extend(
        offline_session_service_pb2.OfflinePortalTask(
            id=task.id,
            title=task.title,
            condition_summary=task.condition_summary,
            progress_unit=task.progress_unit,
            progress_value=task.progress_value,
            threshold_value=task.threshold_value,
            repeatable=task.repeatable,
            deadline_at=task.deadline_at,
            reward_bonus_cents=task.reward_bonus_cents,
            awarded_bonus_cents=task.awarded_bonus_cents,
            award_count=task.award_count,
        )
        for task in snapshot.tasks
    )
    return response


class ClientPortalGrpcService(clients_pb2_grpc.ClientPortalServiceServicer):
    def __init__(
        self,
        service: ClientPortalService,
        token_service: JwtTokenService | None,
    ) -> None:
        self._service = service
        self._token_service = token_service

    async def Register(
        self,
        request: clients_pb2.RegisterPortalRequest,
        context: grpc.aio.ServicerContext,
    ) -> clients_pb2.ClientPortalSession:
        await require_device(context, self._token_service, request.device_id)
        try:
            client = await self._service.register(request.nickname, request.phone, request.password)
            return await self._issue_session(client, request.device_id)
        except ApplicationError as error:
            await abort_application_error(context, error)

    async def Login(
        self,
        request: clients_pb2.LoginPortalRequest,
        context: grpc.aio.ServicerContext,
    ) -> clients_pb2.ClientPortalSession:
        await require_device(context, self._token_service, request.device_id)
        try:
            client = await self._service.authenticate(request.identifier, request.password)
            return await self._issue_session(client, request.device_id)
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")

    async def Resume(
        self,
        request: clients_pb2.ResumePortalRequest,
        context: grpc.aio.ServicerContext,
    ) -> clients_pb2.ClientPortalSession:
        await require_device(context, self._token_service, request.device_id)
        try:
            snapshot = await self._service.resume_for_device(
                request.device_id,
                request.limit or 50,
            )
            if snapshot is None:
                return clients_pb2.ClientPortalSession(resumed=False)
            return await self._issue_session(
                snapshot.client,
                request.device_id,
                snapshot=snapshot,
                resumed=True,
            )
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")

    async def ChangePassword(
        self,
        request: clients_pb2.ChangePortalPasswordRequest,
        context: grpc.aio.ServicerContext,
    ) -> clients_pb2.ClientPortalSession:
        try:
            principal = await require_principal(context, self._token_service)
            if not principal.password_reset_required:
                await context.abort(
                    grpc.StatusCode.PERMISSION_DENIED,
                    "Password reset is not pending",
                )
            await require_client_portal(
                context,
                self._token_service,
                principal.subject_id,
                request.device_id,
                allow_password_reset=True,
            )
            client = await self._service.set_password(
                parse_uuid(principal.subject_id, "client_id"),
                request.new_password,
            )
            return await self._issue_session(client, request.device_id)
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")

    async def Refresh(
        self,
        request: clients_pb2.RefreshPortalRequest,
        context: grpc.aio.ServicerContext,
    ) -> clients_pb2.ClientPortalSession:
        try:
            principal = await require_principal(context, self._token_service)
            await require_client_portal(
                context,
                self._token_service,
                principal.subject_id,
                request.device_id,
            )
            snapshot = await self._service.snapshot_for_device(
                parse_uuid(principal.subject_id, "client_id"),
                request.device_id,
                request.limit or 50,
            )
            return await self._issue_session(
                snapshot.client,
                request.device_id,
                snapshot=snapshot,
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")

    async def Get(
        self,
        request: clients_pb2.GetPortalRequest,
        context: grpc.aio.ServicerContext,
    ) -> clients_pb2.ClientPortalSnapshot:
        try:
            principal = await require_principal(context, self._token_service)
            await require_client_portal(
                context,
                self._token_service,
                principal.subject_id,
                request.device_id,
            )
            snapshot = await self._service.snapshot_for_device(
                parse_uuid(principal.subject_id, "client_id"),
                request.device_id,
                request.limit or 50,
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        return to_portal_snapshot_proto(snapshot)

    async def ActivateEntitlement(
        self,
        request: clients_pb2.ActivateEntitlementRequest,
        context: grpc.aio.ServicerContext,
    ) -> clients_pb2.ClientPortalSnapshot:
        try:
            principal = await require_principal(context, self._token_service)
            await require_client_portal(
                context,
                self._token_service,
                principal.subject_id,
                request.device_id,
            )
            snapshot = await self._service.activate_entitlement(
                parse_uuid(principal.subject_id, "client_id"),
                parse_uuid(request.entitlement_id, "entitlement_id"),
                request.device_id,
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        return to_portal_snapshot_proto(snapshot)

    async def PurchaseEntitlement(
        self,
        request: clients_pb2.PurchaseEntitlementRequest,
        context: grpc.aio.ServicerContext,
    ) -> clients_pb2.ClientPortalSnapshot:
        try:
            principal = await require_principal(context, self._token_service)
            await require_client_portal(
                context,
                self._token_service,
                principal.subject_id,
                request.device_id,
            )
            snapshot = await self._service.purchase_entitlement(
                parse_uuid(principal.subject_id, "client_id"),
                parse_uuid(request.tariff_id, "tariff_id"),
                request.idempotency_key,
                request.device_id,
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        return to_portal_snapshot_proto(snapshot)

    async def _issue_session(
        self,
        client: Client,
        device_id: str,
        snapshot: ClientPortalSnapshot | None = None,
        resumed: bool = False,
    ) -> clients_pb2.ClientPortalSession:
        if self._token_service is None:
            raise ApplicationError(
                ErrorCode.UNAUTHENTICATED,
                "Authentication is not configured",
            )
        principal = Principal(
            subject_id=str(client.id),
            subject_type=SubjectType.CLIENT,
            roles=frozenset({"client"}),
            permissions=frozenset({"client.portal"}),
            device_id=device_id,
            password_reset_required=client.password_reset_required,
        )
        access_token, expires_in = self._token_service.issue_access_token(principal)
        snapshot = snapshot or await self._service.snapshot_for_device(client.id, device_id)
        return clients_pb2.ClientPortalSession(
            access_token=access_token,
            expires_in=expires_in,
            password_reset_required=client.password_reset_required,
            snapshot=to_portal_snapshot_proto(snapshot),
            resumed=resumed,
        )


class DeviceGameProcessesProvider(typing.Protocol):
    async def device_game_processes(self) -> tuple[tuple[str, str, bool, int], ...]:
        """Return (game_key, process_name, active, revision) for every custom process."""


class DeviceControlGrpcService(device_control_service_pb2_grpc.DeviceControlServiceServicer):
    """Workstation configuration transport for the local-ledger runtime."""

    def __init__(
        self,
        service: WorkstationService,
        token_service: JwtTokenService | None,
        command_service: WorkstationCommandService | None = None,
        reservations: ReservationEntryLookup | None = None,
        notifications: NotificationRuleService | None = None,
        game_processes: DeviceGameProcessesProvider | None = None,
        game_saves: GameSavesSettingsProvider | None = None,
        post_login_notification: PostLoginNotificationSettingsProvider | None = None,
    ) -> None:
        self._service = service
        self._token_service = token_service
        self._command_service = command_service
        self._reservations = reservations
        self._notifications = notifications
        self._game_processes = game_processes
        self._game_saves = game_saves
        self._post_login_notification = post_login_notification

    async def GetHealth(
        self,
        request: device_control_service_pb2.DeviceHealthRequest,
        context: grpc.aio.ServicerContext,
    ) -> device_control_service_pb2.DeviceHealthResponse:
        del request, context
        return device_control_service_pb2.DeviceHealthResponse(
            service="gameclub-backend",
            status="ok",
            version="2.0.0",
        )

    async def Enroll(
        self,
        request: device_control_service_pb2.DeviceEnrollmentRequest,
        context: grpc.aio.ServicerContext,
    ) -> device_control_service_pb2.DeviceEnrollmentResponse:
        if self._token_service is None:
            await context.abort(grpc.StatusCode.UNAVAILABLE, "Authentication is not configured")
        try:
            workstation = await self._service.enroll_by_mac(
                request.mac_addresses,
                request.installation_id,
            )
        except ApplicationError as error:
            await abort_application_error(context, error)
        if workstation is None:
            return device_control_service_pb2.DeviceEnrollmentResponse(state="pending")
        if workstation.status is WorkstationStatus.DISABLED:
            return device_control_service_pb2.DeviceEnrollmentResponse(
                state="disabled",
                device_id=workstation.device_id,
                workstation_id=str(workstation.id),
                workstation_name=workstation.name,
            )
        assert self._token_service is not None
        access_token, expires_in = self._token_service.issue_access_token(
            Principal(
                subject_id=workstation.device_id,
                subject_type=SubjectType.DEVICE,
                roles=frozenset({"device"}),
                permissions=frozenset({"workstations.connect"}),
                installation_id=workstation.installation_id,
            )
        )
        return device_control_service_pb2.DeviceEnrollmentResponse(
            state="approved",
            device_id=workstation.device_id,
            workstation_id=str(workstation.id),
            workstation_name=workstation.name,
            access_token=access_token,
            expires_in=expires_in,
        )

    async def RequestMaintenanceLift(
        self,
        request: device_control_service_pb2.DeviceMaintenanceLiftRequest,
        context: grpc.aio.ServicerContext,
    ) -> device_control_service_pb2.DeviceMaintenanceLiftResponse:
        principal = await require_device(context, self._token_service, request.device_id)
        try:
            expires_at = await self._service.request_maintenance_lift(
                request.device_id, principal.installation_id
            )
        except ApplicationError as error:
            await abort_application_error(context, error)
        return device_control_service_pb2.DeviceMaintenanceLiftResponse(
            expires_at=to_timestamp(expires_at)
        )

    async def ReportMaintenanceRestore(
        self,
        request: device_control_service_pb2.DeviceMaintenanceRestoreRequest,
        context: grpc.aio.ServicerContext,
    ) -> empty_pb2.Empty:
        principal = await require_device(context, self._token_service, request.device_id)
        try:
            await self._service.verify_maintenance_restore(
                request.device_id, principal.installation_id
            )
        except ApplicationError as error:
            await abort_application_error(context, error)
        if not request.restored:
            await context.abort(
                grpc.StatusCode.FAILED_PRECONDITION, "Restrictions were not restored"
            )
        return empty_pb2.Empty()

    async def Heartbeat(
        self,
        request: device_control_service_pb2.DeviceHeartbeatRequest,
        context: grpc.aio.ServicerContext,
    ) -> device_control_service_pb2.DeviceHeartbeatResponse:
        principal = await require_device(context, self._token_service, request.device_id)
        report = None
        if request.HasField("windows_restrictions_report"):
            status_report = request.windows_restrictions_report
            failed_reason = status_report.failed_reason or None
            if failed_reason is not None and failed_reason not in FAILED_REASON_CODES:
                await context.abort(
                    grpc.StatusCode.INVALID_ARGUMENT,
                    "Invalid Windows restrictions failed reason",
                )
            try:
                report = WindowsRestrictionsReport(
                    applied_version=str(uuid.UUID(status_report.applied_version))
                    if status_report.applied_version
                    else None,
                    failed_version=str(uuid.UUID(status_report.failed_version))
                    if status_report.failed_version
                    else None,
                    failed_reason=failed_reason,
                )
            except ValueError:
                await context.abort(
                    grpc.StatusCode.INVALID_ARGUMENT, "Invalid Windows restrictions version"
                )
        try:
            workstation = await self._service.heartbeat(
                request.device_id,
                request.client_version or None,
                request.capabilities,
                installation_id=principal.installation_id,
                windows_restrictions_report=report,
            )
            reservation = (
                await self._reservations.check_entry(workstation.id, workstation=workstation)
                if self._reservations is not None
                else None
            )
        except ApplicationError as error:
            await abort_application_error(context, error)
        policy = workstation.lockdown_policy
        rules = (
            await self._notifications.list()
            if self._notifications is not None and "v2.time-notifications" in request.capabilities
            else []
        )
        processes = (
            await self._game_processes.device_game_processes()
            if self._game_processes is not None
            else ()
        )
        saves = await self._game_saves.current_settings() if self._game_saves is not None else None
        notification = (
            await self._post_login_notification.current_settings()
            if self._post_login_notification is not None
            else None
        )
        return device_control_service_pb2.DeviceHeartbeatResponse(
            game_saves=device_control_service_pb2.GameSavesSettings(
                enabled=saves.enabled if saves is not None else False,
                smb_folder=saves.smb_folder if saves is not None else "",
                local_path=saves.local_path if saves is not None else "",
                process_names=list(saves.process_names) if saves is not None else [],
                revision=saves.revision if saves is not None else 0,
            ),
            post_login_notification=device_control_service_pb2.PostLoginNotificationSettings(
                enabled=notification.enabled if notification is not None else False,
                account_text=notification.account_text if notification is not None else "",
                guest_text=notification.guest_text if notification is not None else "",
                account_qr_png=(
                    self._post_login_notification.account_qr_png(notification)
                    if notification is not None and self._post_login_notification is not None
                    else b""
                ),
                revision=notification.revision if notification is not None else 0,
            ),
            windows_restrictions=device_control_service_pb2.WindowsRestrictions(
                version=workstation.windows_restrictions.version(
                    workstation.group_id,
                    workstation.wallpaper.id if workstation.wallpaper else None,
                ),
                **dataclasses.asdict(workstation.windows_restrictions),
            ),
            wallpaper=(
                device_control_service_pb2.DeviceWallpaperState(
                    assigned=device_control_service_pb2.DeviceWallpaper(
                        id=str(workstation.wallpaper.id), sha256=workstation.wallpaper.sha256
                    )
                )
                if workstation.wallpaper is not None
                else device_control_service_pb2.DeviceWallpaperState(unassigned=empty_pb2.Empty())
            ),
            time_notification_rules=[
                device_control_service_pb2.TimeNotificationRule(
                    id=str(rule.id),
                    threshold_minutes=rule.threshold_minutes,
                    message=rule.message,
                    play_sound=rule.play_sound,
                    sound=rule.sound.value,
                    custom_sound_path=rule.custom_sound_path or "",
                    show_system_notification=rule.show_system_notification,
                )
                for rule in rules
                if rule.enabled
            ],
            custom_game_processes=[
                device_control_service_pb2.CustomGameProcess(
                    game_key=game_key,
                    process_name=process_name,
                    active=active,
                    revision=revision,
                )
                for game_key, process_name, active, revision in processes
            ],
            device_id=workstation.device_id,
            workstation_id=str(workstation.id),
            workstation_name=workstation.name,
            group_id=workstation.group_id or "",
            theme=workstation.theme,
            accent_color=workstation.accent_color or "",
            maintenance_lift_enabled=workstation.maintenance_lift_enabled,
            manager_password_verifier=workstation.manager_password_verifier or "",
            reservation_starts_at=to_timestamp(reservation.starts_at) if reservation else None,
            reservation_ends_at=to_timestamp(reservation.ends_at) if reservation else None,
            lockdown_policy=device_control_service_pb2.WorkstationLockdownPolicy(
                deployment_mode=policy.deployment_mode.value,
                shell_enabled=policy.shell_enabled,
                user_self_login_enabled=policy.user_self_login_enabled,
                lock_after_session=policy.lock_after_session,
                restart_after_session=policy.restart_after_session,
                hidden_drives=list(policy.hidden_drives),
                block_external_storage=policy.block_external_storage,
                disable_start_menu=policy.disable_start_menu,
                disable_desktop_switching=policy.disable_desktop_switching,
                blocked_window_rules=list(policy.blocked_window_rules),
                allowed_application_ids=list(policy.allowed_application_ids),
                version=policy.version,
            ),
        )

    async def DownloadWallpaper(
        self,
        request: device_control_service_pb2.DeviceWallpaperRequest,
        context: grpc.aio.ServicerContext,
    ) -> device_control_service_pb2.DeviceWallpaperResponse:
        principal = await require_device(context, self._token_service, request.device_id)
        try:
            wallpaper, content = await self._service.download_wallpaper(
                principal, parse_uuid(request.wallpaper_id, "wallpaper_id")
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        return device_control_service_pb2.DeviceWallpaperResponse(
            media_type=wallpaper.media_type, content=content
        )

    async def WatchCommands(
        self,
        request: device_control_service_pb2.DeviceCommandWatchRequest,
        context: grpc.aio.ServicerContext,
    ) -> typing.AsyncIterator[device_control_service_pb2.DeviceCommand]:
        await require_device(context, self._token_service, request.device_id)
        if self._command_service is None:
            await context.abort(grpc.StatusCode.UNIMPLEMENTED, "Command delivery is not configured")
            raise AssertionError("context.abort must not return")
        sent_ids: set[uuid.UUID] = set()
        while True:
            try:
                pending = await self._command_service.pending_v2_for_device(request.device_id)
            except ApplicationError as error:
                await abort_application_error(context, error)
            fresh = [command for command in pending if command.id not in sent_ids]
            if fresh:
                for command in fresh:
                    sent_ids.add(command.id)
                    yield to_v2_device_command_proto(command)
                continue
            await self._command_service.wait_for_commands(request.device_id)

    async def AcknowledgeCommand(
        self,
        request: device_control_service_pb2.DeviceCommandAcknowledgementRequest,
        context: grpc.aio.ServicerContext,
    ) -> device_control_service_pb2.DeviceCommand:
        await require_device(context, self._token_service, request.device_id)
        if self._command_service is None:
            await context.abort(grpc.StatusCode.UNIMPLEMENTED, "Command delivery is not configured")
            raise AssertionError("context.abort must not return")
        try:
            command = await self._command_service.acknowledge_v2(
                command_id=parse_uuid(request.command_id, "command_id"),
                device_id=request.device_id,
                success=request.success,
                message=request.message,
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        return to_v2_device_command_proto(command)


def to_v2_device_command_proto(
    command: WorkstationCommand,
) -> device_control_service_pb2.DeviceCommand:
    return device_control_service_pb2.DeviceCommand(
        id=str(command.id),
        command_type=command.command_type,
        payload_json=command.payload_json,
        idempotency_key=command.idempotency_key,
        status=command.status.value,
        acknowledgement_message=command.acknowledgement_message or "",
        expires_at=command.expires_at.isoformat(),
    )


class OfflineSessionGrpcService(offline_session_service_pb2_grpc.OfflineSessionServiceServicer):
    """Transport for the local client portal."""

    def __init__(
        self,
        service: V2OfflineLoginService | None,
        token_service: JwtTokenService | None,
        guest_access: V2GuestAccessService | None = None,
        transfer_targets: V2TransferTargetService | None = None,
        transfer_preparation: V2TransferPreparationService | None = None,
        transfer_start: V2TransferStartService | None = None,
        transfer_commit: V2TransferCommitService | None = None,
    ) -> None:
        self._service = service
        self._token_service = token_service
        self._guest_access = guest_access
        self._transfer_targets = transfer_targets
        self._transfer_preparation = transfer_preparation
        self._transfer_start = transfer_start
        self._transfer_commit = transfer_commit

    async def ListTransferTargets(
        self,
        request: offline_session_service_pb2.ListTransferTargetsRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_service_pb2.ListTransferTargetsResponse:
        await require_device(context, self._token_service, request.device_id)
        if self._transfer_targets is None:
            await context.abort(
                grpc.StatusCode.UNAVAILABLE, "V2 transfer target lookup is not configured"
            )
            raise AssertionError("context.abort must not return")
        try:
            targets = await self._transfer_targets.list_targets(
                request.device_id, parse_uuid(request.session_id, "session_id")
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        return offline_session_service_pb2.ListTransferTargetsResponse(
            targets=[
                offline_session_service_pb2.TransferTarget(
                    workstation_id=str(item.workstation_id),
                    name=item.name,
                    group_id=item.group_id or "",
                )
                for item in targets
            ]
        )

    async def _require_transfer_commit(
        self, device_id: str, context: grpc.aio.ServicerContext
    ) -> V2TransferCommitService:
        await require_device(context, self._token_service, device_id)
        if self._transfer_commit is None:
            await context.abort(grpc.StatusCode.UNAVAILABLE, "V2 transfer commit is not configured")
            raise AssertionError("context.abort must not return")
        return self._transfer_commit

    async def CommitTransfer(
        self,
        request: offline_session_service_pb2.TransferOperationRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_service_pb2.TransferOperation:
        service = await self._require_transfer_commit(request.device_id, context)
        try:
            operation = await service.commit(
                request.device_id, parse_uuid(request.operation_id, "operation_id")
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        return self._transfer_operation_response(operation)

    async def GetTransferredSnapshot(
        self,
        request: offline_session_service_pb2.TransferOperationRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_snapshot_pb2.SignedOfflineSessionSnapshot:
        service = await self._require_transfer_commit(request.device_id, context)
        try:
            return await service.get_snapshot(
                request.device_id, parse_uuid(request.operation_id, "operation_id")
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)

    async def _require_transfer_start(
        self, device_id: str, context: grpc.aio.ServicerContext
    ) -> V2TransferStartService:
        await require_device(context, self._token_service, device_id)
        if self._transfer_start is None:
            await context.abort(grpc.StatusCode.UNAVAILABLE, "V2 transfer start is not configured")
            raise AssertionError("context.abort must not return")
        return self._transfer_start

    async def QuoteTransfer(
        self,
        request: offline_session_service_pb2.QuoteTransferRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_service_pb2.TransferQuote:
        service = await self._require_transfer_start(request.device_id, context)
        try:
            quote = await service.quote(
                request.device_id,
                parse_uuid(request.session_id, "session_id"),
                parse_uuid(request.target_workstation_id, "target_workstation_id"),
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        return offline_session_service_pb2.TransferQuote(
            token=quote.token,
            per_minute_price_cents=quote.per_minute_price_cents,
            burned_package_id=str(quote.burned_package_id) if quote.burned_package_id else "",
            burned_package_name=quote.burned_package_name or "",
            burned_package_minutes=quote.burned_package_minutes,
            fallback_grant_minutes=quote.fallback_grant_minutes,
        )

    async def BeginTransfer(
        self,
        request: offline_session_service_pb2.BeginTransferRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_service_pb2.TransferOperation:
        service = await self._require_transfer_start(request.device_id, context)
        try:
            operation = await service.begin(
                request.device_id,
                parse_uuid(request.session_id, "session_id"),
                parse_uuid(request.target_workstation_id, "target_workstation_id"),
                parse_uuid(request.operation_id, "operation_id"),
                request.quote_token,
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        return self._transfer_operation_response(operation)

    async def _require_transfer_preparation(
        self, device_id: str, context: grpc.aio.ServicerContext
    ) -> V2TransferPreparationService:
        await require_device(context, self._token_service, device_id)
        if self._transfer_preparation is None:
            await context.abort(
                grpc.StatusCode.UNAVAILABLE, "V2 transfer preparation is not configured"
            )
            raise AssertionError("context.abort must not return")
        return self._transfer_preparation

    @staticmethod
    def _transfer_operation_response(
        operation: V2TransferReservation,
    ) -> offline_session_service_pb2.TransferOperation:
        response = offline_session_service_pb2.TransferOperation(
            operation_id=str(operation.operation_id),
            session_id=str(operation.session_id),
            source_workstation_id=str(operation.source_workstation_id),
            target_workstation_id=str(operation.target_workstation_id),
            status=operation.status.value,
            target_ready=operation.target_ready,
        )
        response.expires_at.FromDatetime(operation.expires_at)
        if operation.source_checkpoint is not None:
            response.source_checkpoint.sequence = operation.source_checkpoint.sequence
            response.source_checkpoint.payload_hash = operation.source_checkpoint.payload_hash or ""
        return response

    async def GetPendingTransfer(
        self,
        request: offline_session_service_pb2.GetPendingTransferRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_service_pb2.GetPendingTransferResponse:
        service = await self._require_transfer_preparation(request.device_id, context)
        try:
            operation = await service.pending_for_target(request.device_id)
        except ApplicationError as error:
            await abort_application_error(context, error)
        return offline_session_service_pb2.GetPendingTransferResponse(
            operation=self._transfer_operation_response(operation)
            if operation is not None
            else None
        )

    async def GetTransferOperation(
        self,
        request: offline_session_service_pb2.TransferOperationRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_service_pb2.TransferOperation:
        service = await self._require_transfer_preparation(request.device_id, context)
        try:
            operation_id = parse_uuid(request.operation_id, "operation_id")
            return self._transfer_operation_response(
                await service.get(request.device_id, operation_id)
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)

    async def ReadyTransferTarget(
        self,
        request: offline_session_service_pb2.TransferOperationRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_service_pb2.TransferOperation:
        service = await self._require_transfer_preparation(request.device_id, context)
        try:
            operation_id = parse_uuid(request.operation_id, "operation_id")
            return self._transfer_operation_response(
                await service.ready_target(request.device_id, operation_id)
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)

    async def ConfirmTransferSource(
        self,
        request: offline_session_service_pb2.ConfirmTransferSourceRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_service_pb2.TransferOperation:
        service = await self._require_transfer_preparation(request.device_id, context)
        if not request.HasField("checkpoint"):
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, "Transfer checkpoint is required")
        try:
            operation_id = parse_uuid(request.operation_id, "operation_id")
            checkpoint = V2TransferCheckpoint(
                request.checkpoint.sequence, request.checkpoint.payload_hash or None
            )
            return self._transfer_operation_response(
                await service.record_source_checkpoint(request.device_id, operation_id, checkpoint)
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)

    async def CancelTransfer(
        self,
        request: offline_session_service_pb2.TransferOperationRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_service_pb2.TransferOperation:
        service = await self._require_transfer_preparation(request.device_id, context)
        try:
            operation_id = parse_uuid(request.operation_id, "operation_id")
            return self._transfer_operation_response(
                await service.cancel(request.device_id, operation_id)
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)

    async def Login(
        self,
        request: offline_session_service_pb2.LoginOfflineSessionRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_snapshot_pb2.SignedOfflineSessionSnapshot:
        await require_device(context, self._token_service, request.device_id)
        if self._service is None:
            await context.abort(
                grpc.StatusCode.UNAVAILABLE,
                "V2 offline login is not configured",
            )
            raise AssertionError("context.abort must not return")
        try:
            return await self._service.login(
                device_id=request.device_id,
                identifier=request.identifier,
                password=request.password,
                idempotency_key=request.idempotency_key,
            )
        except ApplicationError as error:
            await abort_application_error(context, error)
        except ValueError as error:
            message = str(error)
            status = (
                grpc.StatusCode.ALREADY_EXISTS
                if "active V2 lease" in message
                else grpc.StatusCode.INVALID_ARGUMENT
            )
            await context.abort(status, message)
        raise AssertionError("unreachable after gRPC abort")

    async def Register(
        self,
        request: offline_session_service_pb2.RegisterOfflineSessionRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_snapshot_pb2.SignedOfflineSessionSnapshot:
        await require_device(context, self._token_service, request.device_id)
        if self._service is None:
            await context.abort(
                grpc.StatusCode.UNAVAILABLE,
                "V2 offline login is not configured",
            )
            raise AssertionError("context.abort must not return")
        try:
            return await self._service.register(
                device_id=request.device_id,
                nickname=request.nickname,
                phone=request.phone,
                password=request.password,
                idempotency_key=request.idempotency_key,
            )
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")

    async def ResumePortal(
        self,
        request: offline_session_service_pb2.ResumeOfflinePortalRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_service_pb2.ResumeOfflinePortalResponse:
        await require_device(context, self._token_service, request.device_id)
        if self._service is None:
            await context.abort(
                grpc.StatusCode.UNAVAILABLE,
                "V2 offline login is not configured",
            )
            raise AssertionError("context.abort must not return")
        try:
            result = await self._service.resume_portal(
                device_id=request.device_id,
                session_id=parse_uuid(request.session_id, "session_id"),
                client_id=parse_uuid(request.client_id, "client_id"),
            )
            return offline_session_service_pb2.ResumeOfflinePortalResponse(
                client_id=str(result.client_id),
                portal_access_token=result.portal_access_token,
                portal_access_expires_in=result.portal_access_expires_in,
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")

    async def StopSession(
        self,
        request: offline_session_service_pb2.StopOfflineSessionRequest,
        context: grpc.aio.ServicerContext,
    ) -> empty_pb2.Empty:
        await require_device(context, self._token_service, request.device_id)
        if self._service is None:
            await context.abort(
                grpc.StatusCode.UNAVAILABLE,
                "V2 offline login is not configured",
            )
            raise AssertionError("context.abort must not return")
        try:
            await self._service.stop_session(
                device_id=request.device_id,
                session_id=parse_uuid(request.session_id, "session_id"),
                client_id=parse_uuid(request.client_id, "client_id"),
            )
            return empty_pb2.Empty()
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")

    async def RedeemGuestAccess(
        self,
        request: offline_session_service_pb2.RedeemGuestAccessRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_snapshot_pb2.SignedGuestSessionAccess:
        await require_device(context, self._token_service, request.device_id)
        if self._guest_access is None:
            await context.abort(grpc.StatusCode.UNAVAILABLE, "V2 guest access is not configured")
        try:
            return await self._guest_access.redeem(
                request.device_id,
                uuid.UUID(request.session_id) if request.session_id else None,
                tuple(uuid.UUID(value) for value in request.applied_grant_ids),
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")

    async def StopGuestAccess(
        self,
        request: offline_session_service_pb2.StopGuestAccessRequest,
        context: grpc.aio.ServicerContext,
    ) -> empty_pb2.Empty:
        await require_device(context, self._token_service, request.device_id)
        if self._guest_access is None:
            await context.abort(grpc.StatusCode.UNAVAILABLE, "V2 guest access is not configured")
        try:
            await self._guest_access.stop(
                request.device_id,
                parse_uuid(request.session_id, "session_id"),
                parse_uuid(request.payment_id, "payment_id"),
            )
            return empty_pb2.Empty()
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")

    async def ChangePassword(
        self,
        request: offline_session_service_pb2.ChangeOfflinePasswordRequest,
        context: grpc.aio.ServicerContext,
    ) -> empty_pb2.Empty:
        if self._service is None:
            await context.abort(
                grpc.StatusCode.UNAVAILABLE,
                "V2 offline login is not configured",
            )
            raise AssertionError("context.abort must not return")
        try:
            principal = await require_principal(context, self._token_service)
            if (
                principal.subject_type is not SubjectType.CLIENT
                or not principal.password_reset_required
            ):
                await context.abort(
                    grpc.StatusCode.PERMISSION_DENIED,
                    "V2 password reset identity is not permitted",
                )
            await require_client_portal(
                context,
                self._token_service,
                principal.subject_id,
                request.device_id,
                allow_password_reset=True,
            )
            await self._service.change_password(
                client_id=parse_uuid(principal.subject_id, "client_id"),
                device_id=request.device_id,
                new_password=request.new_password,
            )
            return empty_pb2.Empty()
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")

    async def GetPortalSnapshot(
        self,
        request: offline_session_service_pb2.GetOfflinePortalSnapshotRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_service_pb2.OfflinePortalSnapshot:
        if self._service is None:
            await context.abort(grpc.StatusCode.UNAVAILABLE, "V2 offline login is not configured")
        try:
            principal = await require_principal(context, self._token_service)
            await require_client_portal(
                context,
                self._token_service,
                principal.subject_id,
                request.device_id,
            )
            snapshot = await self._service.get_portal_snapshot(
                client_id=parse_uuid(principal.subject_id, "client_id"),
                device_id=request.device_id,
                limit=request.limit or 50,
            )
            response = to_v2_portal_snapshot_proto(snapshot)
            active_package = await self._service.get_active_package_snapshot(
                client_id=parse_uuid(principal.subject_id, "client_id"),
                device_id=request.device_id,
            )
            if active_package is not None:
                response.active_package.CopyFrom(active_package)
            return response
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")

    async def ActivateEntitlement(
        self,
        request: offline_session_service_pb2.ActivateOfflineEntitlementRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_service_pb2.OfflinePortalSnapshot:
        if self._service is None:
            await context.abort(grpc.StatusCode.UNAVAILABLE, "V2 offline login is not configured")
        try:
            principal = await require_principal(context, self._token_service)
            await require_client_portal(
                context,
                self._token_service,
                principal.subject_id,
                request.device_id,
            )
            snapshot = await self._service.activate_entitlement(
                client_id=parse_uuid(principal.subject_id, "client_id"),
                device_id=request.device_id,
                entitlement_id=parse_uuid(request.entitlement_id, "entitlement_id"),
            )
            response = to_v2_portal_snapshot_proto(snapshot)
            active_package = await self._service.get_active_package_snapshot(
                client_id=parse_uuid(principal.subject_id, "client_id"),
                device_id=request.device_id,
            )
            if active_package is not None:
                response.active_package.CopyFrom(active_package)
            return response
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")

    async def PurchaseEntitlement(
        self,
        request: offline_session_service_pb2.PurchaseOfflineEntitlementRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_service_pb2.OfflinePortalSnapshot:
        if self._service is None:
            await context.abort(grpc.StatusCode.UNAVAILABLE, "V2 offline login is not configured")
        try:
            principal = await require_principal(context, self._token_service)
            await require_client_portal(
                context,
                self._token_service,
                principal.subject_id,
                request.device_id,
            )
            purchase = await self._service.purchase_entitlement(
                client_id=parse_uuid(principal.subject_id, "client_id"),
                device_id=request.device_id,
                tariff_id=parse_uuid(request.tariff_id, "tariff_id"),
                idempotency_key=request.idempotency_key,
                **(
                    {
                        "bonus_confirmation": BonusPurchaseConfirmation(
                            request.bonus_confirmation.price_cents,
                            request.bonus_confirmation.bonus_cents,
                            request.bonus_confirmation.money_cents,
                            request.bonus_confirmation.earned_bonus_cents,
                        ),
                        "principal": principal,
                    }
                    if request.HasField("bonus_confirmation")
                    else {}
                ),
            )
            response = to_v2_portal_snapshot_proto(purchase.portal)
            response.purchased_package.CopyFrom(purchase.purchased_package)
            return response
        except StaleBonusQuoteError as error:
            await context.abort(grpc.StatusCode.FAILED_PRECONDITION, error.message)
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")

    async def EnableMinuteBonus(
        self,
        request: offline_session_service_pb2.EnableMinuteBonusRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_service_pb2.SignedMinuteBonusBudget:
        if self._service is None:
            await context.abort(grpc.StatusCode.UNAVAILABLE, "V2 offline login is not configured")
        try:
            principal = await require_principal(context, self._token_service)
            await require_client_portal(
                context, self._token_service, principal.subject_id, request.device_id
            )
            return await self._service.enable_minute_bonus(
                BonusBudgetRequest(
                    parse_uuid(principal.subject_id, "client_id"),
                    parse_uuid(request.session_id, "session_id"),
                    request.device_id,
                    parse_uuid(request.snapshot_id, "snapshot_id"),
                    request.snapshot_version,
                    request.last_sequence,
                    request.last_payload_hash if request.HasField("last_payload_hash") else None,
                    request.idempotency_key,
                ),
                principal,
            )
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")

    async def CancelMinuteBonus(
        self,
        request: offline_session_service_pb2.EnableMinuteBonusRequest,
        context: grpc.aio.ServicerContext,
    ) -> empty_pb2.Empty:
        if self._service is None:
            await context.abort(grpc.StatusCode.UNAVAILABLE, "V2 offline login is not configured")
        try:
            principal = await require_principal(context, self._token_service)
            await require_client_portal(
                context, self._token_service, principal.subject_id, request.device_id
            )
            await self._service.cancel_minute_bonus(
                BonusBudgetRequest(
                    parse_uuid(principal.subject_id, "client_id"),
                    parse_uuid(request.session_id, "session_id"),
                    request.device_id,
                    parse_uuid(request.snapshot_id, "snapshot_id"),
                    request.snapshot_version,
                    request.last_sequence,
                    request.last_payload_hash if request.HasField("last_payload_hash") else None,
                    request.idempotency_key,
                ),
                principal,
            )
            return empty_pb2.Empty()
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")

    async def QuoteMinuteBonus(
        self,
        request: offline_session_service_pb2.EnableMinuteBonusRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_service_pb2.OfflineBonusGameQuote:
        if self._service is None:
            await context.abort(grpc.StatusCode.UNAVAILABLE, "V2 offline login is not configured")
        try:
            principal = await require_principal(context, self._token_service)
            await require_client_portal(
                context, self._token_service, principal.subject_id, request.device_id
            )
            quote = await self._service.quote_minute_bonus(
                BonusBudgetRequest(
                    parse_uuid(principal.subject_id, "client_id"),
                    parse_uuid(request.session_id, "session_id"),
                    request.device_id,
                    parse_uuid(request.snapshot_id, "snapshot_id"),
                    request.snapshot_version,
                    request.last_sequence,
                    request.last_payload_hash if request.HasField("last_payload_hash") else None,
                    request.idempotency_key,
                ),
                principal,
            )
            return offline_session_service_pb2.OfflineBonusGameQuote(**dataclasses.asdict(quote))
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")

    async def QuoteEntitlement(
        self,
        request: offline_session_service_pb2.QuoteOfflineEntitlementRequest,
        context: grpc.aio.ServicerContext,
    ) -> offline_session_service_pb2.OfflineBonusGameQuote:
        if self._service is None:
            await context.abort(grpc.StatusCode.UNAVAILABLE, "V2 offline login is not configured")
        try:
            principal = await require_principal(context, self._token_service)
            await require_client_portal(
                context, self._token_service, principal.subject_id, request.device_id
            )
            quote = await self._service.quote_entitlement(
                client_id=parse_uuid(principal.subject_id, "client_id"),
                device_id=request.device_id,
                tariff_id=parse_uuid(request.tariff_id, "tariff_id"),
                use_bonus=request.use_bonus,
            )
            return offline_session_service_pb2.OfflineBonusGameQuote(**dataclasses.asdict(quote))
        except ValueError as error:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(error))
        except ApplicationError as error:
            await abort_application_error(context, error)
        raise AssertionError("unreachable after gRPC abort")
