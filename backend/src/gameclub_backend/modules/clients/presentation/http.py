import dataclasses
import datetime
import logging
import typing
import uuid

from fastapi import APIRouter, Depends, Header, Query, status
from pydantic import AwareDatetime, BaseModel, Field

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.auth.domain import Principal
from gameclub_backend.modules.client_groups.application.service import ClientGroupService
from gameclub_backend.modules.client_groups.domain import ClientGroup
from gameclub_backend.modules.clients.application.bonus import BonusOperation
from gameclub_backend.modules.clients.application.guests import GuestService
from gameclub_backend.modules.clients.application.history import (
    HistoryEntry,
    HistoryKind,
    HistoryPosition,
    MinuteSessionHistory,
    PackageHistory,
    ProductSaleHistory,
    SessionHistory,
)
from gameclub_backend.modules.clients.application.service import ClientService
from gameclub_backend.modules.clients.bonus import BonusPolicy, BonusWallet
from gameclub_backend.modules.clients.domain import BalanceOperation, Client, Guest
from gameclub_backend.modules.eventing_v2.application.deposit import (
    V2DepositCreditCommand,
    V2DepositCreditService,
)
from gameclub_backend.modules.payment_methods.domain import PaymentPart
from gameclub_backend.presentation.http.auth import require_permissions

Operator = typing.Annotated[Principal, Depends(require_permissions("clients.manage"))]
logger = logging.getLogger(__name__)


class CreateClientRequest(BaseModel):
    nickname: str = Field(min_length=3, max_length=64)
    phone: str | None = Field(default=None, max_length=32)
    discount_category: str | None = Field(default=None, max_length=64)
    client_group_id: str | None = Field(default=None, max_length=128)


class UpdateClientRequest(CreateClientRequest):
    pass


class ResetPasswordResponse(BaseModel):
    password_reset_required: bool = True


class TopUpRequest(BaseModel):
    amount_cents: int = Field(default=0, ge=0)
    bonus_amount: int = Field(default=0, ge=0)
    reason: str = Field(min_length=1, max_length=255)
    payment_parts: list["PaymentPartRequest"] = Field(default_factory=list)


class BonusWalletResponse(BaseModel):
    total_cents: int
    reserved_cents: int
    available_cents: int

    @classmethod
    def from_domain(cls, wallet: BonusWallet) -> "BonusWalletResponse":
        return cls(
            total_cents=wallet.total_cents,
            reserved_cents=wallet.reserved_cents,
            available_cents=wallet.available_cents,
        )


class BonusSummaryResponse(BonusWalletResponse):
    pending_cents: int


class BonusAdjustmentRequest(BaseModel):
    amount_cents: int = Field(
        strict=True, ge=-9_223_372_036_854_775_807, le=9_223_372_036_854_775_807
    )
    reason: str = Field(min_length=1, max_length=255)


class BonusOperationResponse(BaseModel):
    id: uuid.UUID
    client_id: uuid.UUID
    kind: str
    amount_cents: int
    actor_id: str
    reason: str
    idempotency_key: str
    session_id: uuid.UUID | None
    wallet_after: BonusWalletResponse
    total_delta_cents: int
    reserved_delta_cents: int
    created_at: str

    @classmethod
    def from_domain(cls, operation: BonusOperation) -> "BonusOperationResponse":
        command = operation.command
        return cls(
            id=operation.id,
            client_id=command.client_id,
            kind=command.kind.value,
            amount_cents=command.amount_cents,
            actor_id=command.actor_id,
            reason=command.reason,
            idempotency_key=command.idempotency_key,
            session_id=command.session_id,
            wallet_after=BonusWalletResponse.from_domain(operation.wallet_after),
            total_delta_cents=operation.total_delta_cents,
            reserved_delta_cents=operation.reserved_delta_cents,
            created_at=operation.created_at.isoformat(),
        )


class V2DepositRequest(BaseModel):
    session_id: uuid.UUID
    device_id: str = Field(min_length=1, max_length=128)
    amount_cents: int = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3)
    reason: str = Field(min_length=1, max_length=255)
    payment_parts: list["PaymentPartRequest"] = Field(min_length=1)
    cash_shift_id: uuid.UUID | None = None


class PaymentPartRequest(BaseModel):
    method: str = Field(min_length=1, max_length=64)
    amount_cents: int = Field(gt=0)
    reference: str | None = Field(default=None, max_length=256)


class PaymentPartResponse(BaseModel):
    method: str
    amount_cents: int
    reference: str | None

    @classmethod
    def from_domain(cls, part: PaymentPart) -> "PaymentPartResponse":
        return cls(
            method=part.method,
            amount_cents=part.amount_cents,
            reference=part.reference,
        )


class ClientResponse(BaseModel):
    id: uuid.UUID
    nickname: str
    phone: str | None
    discount_category: str | None
    balance_cents: int
    balance_bonus: int
    client_group_id: str | None
    created_at: str
    updated_at: str

    @classmethod
    def from_domain(cls, client: Client) -> "ClientResponse":
        return cls(
            id=client.id,
            nickname=client.nickname,
            phone=client.phone,
            discount_category=client.discount_category,
            balance_cents=client.balance_cents,
            balance_bonus=client.balance_bonus,
            client_group_id=client.client_group_id,
            created_at=client.created_at.isoformat(),
            updated_at=client.updated_at.isoformat(),
        )


class CreateGuestRequest(BaseModel):
    nickname: str = Field(min_length=3, max_length=64)
    phone: str | None = Field(default=None, max_length=32)
    discount_category: str | None = Field(default=None, max_length=64)


class GuestResponse(BaseModel):
    id: uuid.UUID
    nickname: str
    phone: str | None
    discount_category: str | None
    created_at: str
    updated_at: str

    @classmethod
    def from_domain(cls, guest: Guest) -> "GuestResponse":
        return cls(
            id=guest.id,
            nickname=guest.nickname,
            phone=guest.phone,
            discount_category=guest.discount_category,
            created_at=guest.created_at.isoformat(),
            updated_at=guest.updated_at.isoformat(),
        )


class TopUpResponse(BaseModel):
    client: ClientResponse
    operation_id: uuid.UUID
    idempotency_key: str


class V2DepositResponse(BaseModel):
    payment_operation_id: uuid.UUID
    balance_operation_id: uuid.UUID
    client_delivery_event_id: uuid.UUID
    confirmed_domain_event_id: uuid.UUID
    amount_delta_cents: int
    currency: str
    accepted_at: str
    delivery_status: str = "pending_delivery"
    is_duplicate: bool


class BalanceOperationResponse(BaseModel):
    id: uuid.UUID
    client_id: uuid.UUID
    operation_type: str
    amount_cents: int
    bonus_amount: int
    reason: str
    actor_id: str
    idempotency_key: str
    created_at: str
    payment_parts: list[PaymentPartResponse]

    @classmethod
    def from_domain(cls, operation: BalanceOperation) -> "BalanceOperationResponse":
        return cls(
            id=operation.id,
            client_id=operation.client_id,
            operation_type=operation.operation_type.value,
            amount_cents=operation.amount_cents,
            bonus_amount=operation.bonus_amount,
            reason=operation.reason,
            actor_id=operation.actor_id,
            idempotency_key=operation.idempotency_key,
            created_at=operation.created_at.isoformat(),
            payment_parts=[
                PaymentPartResponse.from_domain(part) for part in operation.payment_parts
            ],
        )


class HistoryEntryResponse(BaseModel):
    id: uuid.UUID
    occurred_at: datetime.datetime
    kind: HistoryKind
    amount_cents: int | None
    session_id: uuid.UUID | None
    operation_count: int
    reason: str | None
    actor_id: str | None
    payment_parts: list[PaymentPartResponse]
    session_started_at: datetime.datetime | None
    session_ended_at: datetime.datetime | None
    session_status: str | None
    workstation_id: uuid.UUID | None
    tariff_id: uuid.UUID | None
    product_name: str | None
    quantity: int | None
    duration_minutes: int | None
    bonus_amount_cents: int | None

    @classmethod
    def from_domain(cls, entry: HistoryEntry) -> "HistoryEntryResponse":
        return cls(
            id=entry.id,
            occurred_at=entry.occurred_at,
            kind=entry.kind,
            amount_cents=entry.amount_cents,
            session_id=entry.session_id,
            operation_count=entry.operation_count,
            reason=entry.reason,
            actor_id=entry.actor_id,
            payment_parts=[PaymentPartResponse.from_domain(part) for part in entry.payment_parts],
            session_started_at=entry.session_started_at,
            session_ended_at=entry.session_ended_at,
            session_status=entry.session_status,
            workstation_id=entry.workstation_id,
            tariff_id=entry.tariff_id,
            product_name=entry.product_name,
            quantity=entry.quantity,
            duration_minutes=entry.duration_minutes,
            bonus_amount_cents=entry.bonus_amount_cents,
        )


class ClientHistoryResponse(BaseModel):
    items: list[HistoryEntryResponse]
    next_cursor: HistoryPosition | None


def create_router(
    service: ClientService,
    v2_deposit_credits: V2DepositCreditService | None = None,
    *,
    read_sessions: SessionHistory | None = None,
    read_product_sales: ProductSaleHistory | None = None,
    read_packages: PackageHistory | None = None,
    read_minute_sessions: MinuteSessionHistory | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/clients", tags=["clients"])

    @router.get("", response_model=list[ClientResponse])
    async def list_clients(principal: Operator) -> list[ClientResponse]:
        del principal
        return [ClientResponse.from_domain(client) for client in await service.list_clients()]

    @router.post("", response_model=ClientResponse, status_code=status.HTTP_201_CREATED)
    async def create_client(
        body: CreateClientRequest,
        principal: Operator,
    ) -> ClientResponse:
        del principal
        return ClientResponse.from_domain(await service.create(**body.model_dump()))

    @router.put("/{client_id}", response_model=ClientResponse)
    async def update_client(
        client_id: uuid.UUID,
        body: UpdateClientRequest,
        principal: Operator,
    ) -> ClientResponse:
        del principal
        return ClientResponse.from_domain(
            await service.update(client_id=client_id, **body.model_dump())
        )

    @router.delete("/{client_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_client(client_id: uuid.UUID, principal: Operator) -> None:
        del principal
        await service.delete(client_id)

    @router.post("/{client_id}/reset-password", response_model=ResetPasswordResponse)
    async def reset_client_password(
        client_id: uuid.UUID,
        principal: Operator,
    ) -> ResetPasswordResponse:
        del principal
        await service.reset_password(client_id)
        return ResetPasswordResponse()

    @router.get("/search", response_model=list[ClientResponse])
    async def search_clients(
        principal: Operator,
        q: str,
        field: str = "nickname",
    ) -> list[ClientResponse]:
        del principal
        clients = await service.search(q, field)
        return [ClientResponse.from_domain(client) for client in clients]

    @router.get("/{client_id}", response_model=ClientResponse)
    async def get_client(
        client_id: uuid.UUID,
        principal: Operator,
    ) -> ClientResponse:
        del principal
        return ClientResponse.from_domain(await service.get(client_id))

    @router.get("/{client_id}/balance-operations", response_model=list[BalanceOperationResponse])
    async def list_balance_operations(
        client_id: uuid.UUID,
        principal: Operator,
        limit: int = Query(default=50, ge=1, le=100),
    ) -> list[BalanceOperationResponse]:
        del principal
        operations = await service.list_operations(client_id, limit)
        return [BalanceOperationResponse.from_domain(operation) for operation in operations]

    @router.get("/{client_id}/history", response_model=ClientHistoryResponse)
    async def read_history(
        client_id: uuid.UUID,
        principal: Operator,
        start_at: AwareDatetime,
        end_at: AwareDatetime,
        kind: HistoryKind | None = None,
        session_id: uuid.UUID | None = None,
        before_at: AwareDatetime | None = None,
        before_id: uuid.UUID | None = None,
        limit: int = Query(default=50, ge=1, le=100),
    ) -> ClientHistoryResponse:
        if (before_at is None) != (before_id is None):
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Both cursor fields are required")
        before = (
            HistoryPosition(before_at, before_id)
            if before_at is not None and before_id is not None
            else None
        )
        entries, cursor = await service.read_history(
            principal,
            client_id,
            start_at,
            end_at,
            kind,
            session_id,
            before,
            limit,
            read_sessions=read_sessions,
            read_product_sales=read_product_sales,
            read_packages=read_packages,
            read_minute_sessions=read_minute_sessions,
        )
        return ClientHistoryResponse(
            items=[HistoryEntryResponse.from_domain(entry) for entry in entries],
            next_cursor=cursor,
        )

    @router.post("/{client_id}/top-up", response_model=TopUpResponse)
    async def top_up(
        client_id: uuid.UUID,
        body: TopUpRequest,
        principal: Operator,
        idempotency_key: str = Header(min_length=1, alias="Idempotency-Key"),
    ) -> TopUpResponse:
        if v2_deposit_credits is not None and await v2_deposit_credits.has_active_lease_for_client(
            client_id
        ):
            logger.warning(
                "client_top_up_rejected_active_v2 client_id=%s actor_id=%s",
                client_id,
                principal.subject_id,
            )
            raise ApplicationError(
                ErrorCode.CONFLICT,
                "У клиента активна V2-сессия; используйте пополнение V2-сессии.",
            )
        client, operation = await service.top_up(
            client_id=client_id,
            actor_id=principal.subject_id,
            idempotency_key=idempotency_key,
            **body.model_dump(),
        )
        return TopUpResponse(
            client=ClientResponse.from_domain(client),
            operation_id=operation.id,
            idempotency_key=operation.idempotency_key,
        )

    @router.get("/{client_id}/bonuses", response_model=BonusSummaryResponse)
    async def get_bonus_wallet(client_id: uuid.UUID, principal: Operator) -> BonusSummaryResponse:
        del principal
        wallet = BonusWalletResponse.from_domain(await service.get_bonus_wallet(client_id))
        return BonusSummaryResponse(
            **wallet.model_dump(), pending_cents=await service.get_pending_bonus_cents(client_id)
        )

    @router.get("/{client_id}/bonus-operations", response_model=list[BonusOperationResponse])
    async def get_bonus_operations(
        client_id: uuid.UUID, principal: Operator, limit: int = Query(default=100, ge=1, le=100)
    ) -> list[BonusOperationResponse]:
        del principal
        return [
            BonusOperationResponse.from_domain(operation)
            for operation in await service.list_bonus_operations(client_id, limit)
        ]

    @router.post("/{client_id}/bonus-adjustments", response_model=BonusOperationResponse)
    async def adjust_bonus(
        client_id: uuid.UUID,
        body: BonusAdjustmentRequest,
        principal: Operator,
        idempotency_key: str = Header(min_length=1, max_length=113, alias="Idempotency-Key"),
    ) -> BonusOperationResponse:
        operation = await service.adjust_bonus(
            client_id=client_id,
            amount_cents=body.amount_cents,
            principal=principal,
            reason=body.reason,
            idempotency_key=idempotency_key,
        )
        return BonusOperationResponse.from_domain(operation)

    @router.get("/{client_id}/v2-deposits/{operation_id}/delivery")
    async def get_v2_deposit_delivery(
        client_id: uuid.UUID, operation_id: uuid.UUID, principal: Operator
    ) -> dict[str, bool]:
        del principal
        if v2_deposit_credits is None:
            raise ApplicationError(
                ErrorCode.DEPENDENCY_UNAVAILABLE,
                "V2 deposit service is not configured",
            )
        acknowledged = await v2_deposit_credits.delivery_acknowledged(client_id, operation_id)
        if acknowledged is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Deposit not found")
        return {"acknowledged": acknowledged}

    @router.post("/{client_id}/v2-deposits", response_model=V2DepositResponse)
    async def create_v2_deposit(
        client_id: uuid.UUID,
        body: V2DepositRequest,
        principal: Operator,
        idempotency_key: str = Header(min_length=1, alias="Idempotency-Key"),
    ) -> V2DepositResponse:
        if v2_deposit_credits is None:
            raise ApplicationError(
                ErrorCode.DEPENDENCY_UNAVAILABLE,
                "V2 deposit service is not configured",
            )
        payment_operation_id = uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"gameclub:v2-deposit:{client_id}:{idempotency_key}",
        )
        try:
            result = await v2_deposit_credits.apply(
                V2DepositCreditCommand(
                    payment_operation_id=payment_operation_id,
                    client_id=client_id,
                    session_id=body.session_id,
                    device_id=body.device_id,
                    amount_delta_cents=body.amount_cents,
                    currency=body.currency,
                    reason=body.reason,
                    actor_id=principal.subject_id,
                    payment_parts=tuple(
                        PaymentPart(
                            method=part.method,
                            amount_cents=part.amount_cents,
                            reference=part.reference,
                        )
                        for part in body.payment_parts
                    ),
                    cash_shift_id=body.cash_shift_id,
                )
            )
        except ValueError as error:
            logger.warning(
                "v2_deposit_rejected client_id=%s session_id=%s device_id=%s reason=%s",
                client_id,
                body.session_id,
                body.device_id,
                str(error),
            )
            raise ApplicationError(ErrorCode.CONFLICT, str(error)) from error
        logger.info(
            "v2_deposit_applied client_id=%s session_id=%s device_id=%s "
            "payment_operation_id=%s amount_cents=%s duplicate=%s",
            client_id,
            body.session_id,
            body.device_id,
            result.payment_operation_id,
            result.amount_delta_cents,
            result.is_duplicate,
        )
        return V2DepositResponse(
            payment_operation_id=result.payment_operation_id,
            balance_operation_id=result.balance_operation_id,
            client_delivery_event_id=result.client_delivery_event_id,
            confirmed_domain_event_id=result.confirmed_domain_event_id,
            amount_delta_cents=result.amount_delta_cents,
            currency=result.currency,
            accepted_at=result.accepted_at.isoformat(),
            is_duplicate=result.is_duplicate,
        )

    return router


class ClientGroupRequest(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=128)
    allow_negative_balance: bool = False
    negative_balance_limit_cents: int = Field(default=0, ge=0)
    active: bool = True
    is_default: bool | None = None


class ClientGroupResponse(BaseModel):
    id: str
    name: str
    allow_negative_balance: bool
    negative_balance_limit_cents: int
    active: bool
    is_default: bool
    updated_at: str | None

    @classmethod
    def from_domain(cls, group: ClientGroup) -> "ClientGroupResponse":
        return cls(
            id=group.id,
            name=group.name,
            allow_negative_balance=group.allow_negative_balance,
            negative_balance_limit_cents=group.negative_balance_limit_cents,
            active=group.active,
            is_default=bool(group.is_default),
            updated_at=group.updated_at.isoformat() if group.updated_at else None,
        )


def create_client_groups_router(service: ClientGroupService) -> APIRouter:
    router = APIRouter(prefix="/api/v1/client-groups", tags=["client-groups"])

    @router.get("", response_model=list[ClientGroupResponse])
    async def list_client_groups(principal: Operator) -> list[ClientGroupResponse]:
        del principal
        return [ClientGroupResponse.from_domain(item) for item in await service.list()]

    @router.post("", response_model=ClientGroupResponse, status_code=status.HTTP_201_CREATED)
    async def create_client_group(
        body: ClientGroupRequest,
        principal: Operator,
    ) -> ClientGroupResponse:
        return ClientGroupResponse.from_domain(
            await service.create(**body.model_dump(), actor_id=principal.subject_id)
        )

    @router.put("/{group_id}", response_model=ClientGroupResponse)
    async def update_client_group(
        group_id: str,
        body: ClientGroupRequest,
        principal: Operator,
    ) -> ClientGroupResponse:
        return ClientGroupResponse.from_domain(
            await service.update(
                group_id,
                **body.model_dump(exclude={"id"}),
                actor_id=principal.subject_id,
            )
        )

    @router.delete("/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_client_group(group_id: str, principal: Operator) -> None:
        await service.delete(group_id, actor_id=principal.subject_id)

    return router


def create_guest_router(service: GuestService) -> APIRouter:
    router = APIRouter(prefix="/api/v1/guests", tags=["guests"])

    @router.get("", response_model=list[GuestResponse])
    async def list_guests(principal: Operator) -> list[GuestResponse]:
        del principal
        return [GuestResponse.from_domain(guest) for guest in await service.list_guests()]

    @router.post("", response_model=GuestResponse, status_code=status.HTTP_201_CREATED)
    async def create_guest(
        body: CreateGuestRequest,
        principal: Operator,
    ) -> GuestResponse:
        del principal
        return GuestResponse.from_domain(await service.create(**body.model_dump()))

    @router.get("/search", response_model=list[GuestResponse])
    async def search_guests(
        principal: Operator,
        q: str,
        field: str = "nickname",
    ) -> list[GuestResponse]:
        del principal
        guests = await service.search(q, field)
        return [GuestResponse.from_domain(guest) for guest in guests]

    @router.get("/{guest_id}", response_model=GuestResponse)
    async def get_guest(guest_id: uuid.UUID, principal: Operator) -> GuestResponse:
        del principal
        return GuestResponse.from_domain(await service.get(guest_id))

    return router


class BonusProgramBody(BaseModel):
    enabled: bool = Field(strict=True)
    game_rate_bps: int = Field(strict=True, ge=0, le=10000)
    product_rate_bps: int = Field(strict=True, ge=0, le=10000)
    payment_limit_bps: int = Field(strict=True, ge=0, le=10000)


def create_bonus_program_router(service: ClientService) -> APIRouter:
    router = APIRouter(prefix="/api/v1/bonus-program", tags=["bonus-program"])
    settings_operator = typing.Annotated[Principal, Depends(require_permissions("settings.manage"))]

    @router.get("", response_model=BonusProgramBody)
    async def get_program(principal: settings_operator) -> BonusProgramBody:
        del principal
        return BonusProgramBody(**dataclasses.asdict(await service.get_bonus_policy()))

    @router.put("", response_model=BonusProgramBody)
    async def update_program(
        body: BonusProgramBody,
        principal: settings_operator,
        idempotency_key: str = Header(min_length=1, max_length=128, alias="Idempotency-Key"),
    ) -> BonusProgramBody:
        policy = await service.update_bonus_policy(
            BonusPolicy(**body.model_dump()), principal, idempotency_key
        )
        return BonusProgramBody(**dataclasses.asdict(policy))

    return router
