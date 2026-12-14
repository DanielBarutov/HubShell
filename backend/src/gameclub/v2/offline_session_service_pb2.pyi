import datetime
from collections.abc import Iterable as _Iterable
from collections.abc import Mapping as _Mapping
from typing import ClassVar as _ClassVar

from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from google.protobuf import timestamp_pb2 as _timestamp_pb2
from google.protobuf.internal import containers as _containers

from gameclub.v2 import offline_session_snapshot_pb2 as _offline_session_snapshot_pb2

DESCRIPTOR: _descriptor.FileDescriptor

class ListTransferTargetsRequest(_message.Message):
    __slots__ = ("device_id", "session_id")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    session_id: str
    def __init__(self, device_id: str | None = ..., session_id: str | None = ...) -> None: ...

class TransferTarget(_message.Message):
    __slots__ = ("workstation_id", "name", "group_id")
    WORKSTATION_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    GROUP_ID_FIELD_NUMBER: _ClassVar[int]
    workstation_id: str
    name: str
    group_id: str
    def __init__(self, workstation_id: str | None = ..., name: str | None = ..., group_id: str | None = ...) -> None: ...

class ListTransferTargetsResponse(_message.Message):
    __slots__ = ("targets",)
    TARGETS_FIELD_NUMBER: _ClassVar[int]
    targets: _containers.RepeatedCompositeFieldContainer[TransferTarget]
    def __init__(self, targets: _Iterable[TransferTarget | _Mapping] | None = ...) -> None: ...

class QuoteTransferRequest(_message.Message):
    __slots__ = ("device_id", "session_id", "target_workstation_id")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    TARGET_WORKSTATION_ID_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    session_id: str
    target_workstation_id: str
    def __init__(self, device_id: str | None = ..., session_id: str | None = ..., target_workstation_id: str | None = ...) -> None: ...

class TransferQuote(_message.Message):
    __slots__ = ("token", "per_minute_price_cents", "burned_package_id", "burned_package_name", "burned_package_minutes", "fallback_grant_minutes")
    TOKEN_FIELD_NUMBER: _ClassVar[int]
    PER_MINUTE_PRICE_CENTS_FIELD_NUMBER: _ClassVar[int]
    BURNED_PACKAGE_ID_FIELD_NUMBER: _ClassVar[int]
    BURNED_PACKAGE_NAME_FIELD_NUMBER: _ClassVar[int]
    BURNED_PACKAGE_MINUTES_FIELD_NUMBER: _ClassVar[int]
    FALLBACK_GRANT_MINUTES_FIELD_NUMBER: _ClassVar[int]
    token: str
    per_minute_price_cents: int
    burned_package_id: str
    burned_package_name: str
    burned_package_minutes: int
    fallback_grant_minutes: int
    def __init__(self, token: str | None = ..., per_minute_price_cents: int | None = ..., burned_package_id: str | None = ..., burned_package_name: str | None = ..., burned_package_minutes: int | None = ..., fallback_grant_minutes: int | None = ...) -> None: ...

class BeginTransferRequest(_message.Message):
    __slots__ = ("device_id", "session_id", "target_workstation_id", "operation_id", "quote_token")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    TARGET_WORKSTATION_ID_FIELD_NUMBER: _ClassVar[int]
    OPERATION_ID_FIELD_NUMBER: _ClassVar[int]
    QUOTE_TOKEN_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    session_id: str
    target_workstation_id: str
    operation_id: str
    quote_token: str
    def __init__(self, device_id: str | None = ..., session_id: str | None = ..., target_workstation_id: str | None = ..., operation_id: str | None = ..., quote_token: str | None = ...) -> None: ...

class GetPendingTransferRequest(_message.Message):
    __slots__ = ("device_id",)
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    def __init__(self, device_id: str | None = ...) -> None: ...

class GetPendingTransferResponse(_message.Message):
    __slots__ = ("operation",)
    OPERATION_FIELD_NUMBER: _ClassVar[int]
    operation: TransferOperation
    def __init__(self, operation: TransferOperation | _Mapping | None = ...) -> None: ...

class TransferOperationRequest(_message.Message):
    __slots__ = ("device_id", "operation_id")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    OPERATION_ID_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    operation_id: str
    def __init__(self, device_id: str | None = ..., operation_id: str | None = ...) -> None: ...

class TransferSourceCheckpoint(_message.Message):
    __slots__ = ("sequence", "payload_hash")
    SEQUENCE_FIELD_NUMBER: _ClassVar[int]
    PAYLOAD_HASH_FIELD_NUMBER: _ClassVar[int]
    sequence: int
    payload_hash: str
    def __init__(self, sequence: int | None = ..., payload_hash: str | None = ...) -> None: ...

class ConfirmTransferSourceRequest(_message.Message):
    __slots__ = ("device_id", "operation_id", "checkpoint")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    OPERATION_ID_FIELD_NUMBER: _ClassVar[int]
    CHECKPOINT_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    operation_id: str
    checkpoint: TransferSourceCheckpoint
    def __init__(self, device_id: str | None = ..., operation_id: str | None = ..., checkpoint: TransferSourceCheckpoint | _Mapping | None = ...) -> None: ...

class TransferOperation(_message.Message):
    __slots__ = ("operation_id", "session_id", "source_workstation_id", "target_workstation_id", "status", "expires_at", "target_ready", "source_checkpoint")
    OPERATION_ID_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_WORKSTATION_ID_FIELD_NUMBER: _ClassVar[int]
    TARGET_WORKSTATION_ID_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    EXPIRES_AT_FIELD_NUMBER: _ClassVar[int]
    TARGET_READY_FIELD_NUMBER: _ClassVar[int]
    SOURCE_CHECKPOINT_FIELD_NUMBER: _ClassVar[int]
    operation_id: str
    session_id: str
    source_workstation_id: str
    target_workstation_id: str
    status: str
    expires_at: _timestamp_pb2.Timestamp
    target_ready: bool
    source_checkpoint: TransferSourceCheckpoint
    def __init__(self, operation_id: str | None = ..., session_id: str | None = ..., source_workstation_id: str | None = ..., target_workstation_id: str | None = ..., status: str | None = ..., expires_at: datetime.datetime | _timestamp_pb2.Timestamp | _Mapping | None = ..., target_ready: bool | None = ..., source_checkpoint: TransferSourceCheckpoint | _Mapping | None = ...) -> None: ...

class ResumeOfflinePortalRequest(_message.Message):
    __slots__ = ("device_id", "session_id", "client_id")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    CLIENT_ID_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    session_id: str
    client_id: str
    def __init__(self, device_id: str | None = ..., session_id: str | None = ..., client_id: str | None = ...) -> None: ...

class ResumeOfflinePortalResponse(_message.Message):
    __slots__ = ("client_id", "portal_access_token", "portal_access_expires_in")
    CLIENT_ID_FIELD_NUMBER: _ClassVar[int]
    PORTAL_ACCESS_TOKEN_FIELD_NUMBER: _ClassVar[int]
    PORTAL_ACCESS_EXPIRES_IN_FIELD_NUMBER: _ClassVar[int]
    client_id: str
    portal_access_token: str
    portal_access_expires_in: int
    def __init__(self, client_id: str | None = ..., portal_access_token: str | None = ..., portal_access_expires_in: int | None = ...) -> None: ...

class StopOfflineSessionRequest(_message.Message):
    __slots__ = ("device_id", "session_id", "client_id")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    CLIENT_ID_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    session_id: str
    client_id: str
    def __init__(self, device_id: str | None = ..., session_id: str | None = ..., client_id: str | None = ...) -> None: ...

class RedeemGuestAccessRequest(_message.Message):
    __slots__ = ("device_id", "session_id", "applied_grant_ids")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    APPLIED_GRANT_IDS_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    session_id: str
    applied_grant_ids: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, device_id: str | None = ..., session_id: str | None = ..., applied_grant_ids: _Iterable[str] | None = ...) -> None: ...

class StopGuestAccessRequest(_message.Message):
    __slots__ = ("device_id", "session_id", "payment_id")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    PAYMENT_ID_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    session_id: str
    payment_id: str
    def __init__(self, device_id: str | None = ..., session_id: str | None = ..., payment_id: str | None = ...) -> None: ...

class LoginOfflineSessionRequest(_message.Message):
    __slots__ = ("device_id", "identifier", "password", "idempotency_key")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    IDENTIFIER_FIELD_NUMBER: _ClassVar[int]
    PASSWORD_FIELD_NUMBER: _ClassVar[int]
    IDEMPOTENCY_KEY_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    identifier: str
    password: str
    idempotency_key: str
    def __init__(self, device_id: str | None = ..., identifier: str | None = ..., password: str | None = ..., idempotency_key: str | None = ...) -> None: ...

class RegisterOfflineSessionRequest(_message.Message):
    __slots__ = ("device_id", "nickname", "phone", "password", "idempotency_key")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    NICKNAME_FIELD_NUMBER: _ClassVar[int]
    PHONE_FIELD_NUMBER: _ClassVar[int]
    PASSWORD_FIELD_NUMBER: _ClassVar[int]
    IDEMPOTENCY_KEY_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    nickname: str
    phone: str
    password: str
    idempotency_key: str
    def __init__(self, device_id: str | None = ..., nickname: str | None = ..., phone: str | None = ..., password: str | None = ..., idempotency_key: str | None = ...) -> None: ...

class ChangeOfflinePasswordRequest(_message.Message):
    __slots__ = ("device_id", "new_password")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    NEW_PASSWORD_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    new_password: str
    def __init__(self, device_id: str | None = ..., new_password: str | None = ...) -> None: ...

class GetOfflinePortalSnapshotRequest(_message.Message):
    __slots__ = ("device_id", "limit")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    limit: int
    def __init__(self, device_id: str | None = ..., limit: int | None = ...) -> None: ...

class ActivateOfflineEntitlementRequest(_message.Message):
    __slots__ = ("device_id", "entitlement_id")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    ENTITLEMENT_ID_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    entitlement_id: str
    def __init__(self, device_id: str | None = ..., entitlement_id: str | None = ...) -> None: ...

class PurchaseOfflineEntitlementRequest(_message.Message):
    __slots__ = ("device_id", "tariff_id", "idempotency_key", "bonus_confirmation")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    TARIFF_ID_FIELD_NUMBER: _ClassVar[int]
    IDEMPOTENCY_KEY_FIELD_NUMBER: _ClassVar[int]
    BONUS_CONFIRMATION_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    tariff_id: str
    idempotency_key: str
    bonus_confirmation: OfflineBonusPurchaseConfirmation
    def __init__(self, device_id: str | None = ..., tariff_id: str | None = ..., idempotency_key: str | None = ..., bonus_confirmation: OfflineBonusPurchaseConfirmation | _Mapping | None = ...) -> None: ...

class QuoteOfflineEntitlementRequest(_message.Message):
    __slots__ = ("device_id", "tariff_id", "use_bonus")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    TARIFF_ID_FIELD_NUMBER: _ClassVar[int]
    USE_BONUS_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    tariff_id: str
    use_bonus: bool
    def __init__(self, device_id: str | None = ..., tariff_id: str | None = ..., use_bonus: bool | None = ...) -> None: ...

class OfflineBonusPurchaseConfirmation(_message.Message):
    __slots__ = ("price_cents", "bonus_cents", "money_cents", "earned_bonus_cents")
    PRICE_CENTS_FIELD_NUMBER: _ClassVar[int]
    BONUS_CENTS_FIELD_NUMBER: _ClassVar[int]
    MONEY_CENTS_FIELD_NUMBER: _ClassVar[int]
    EARNED_BONUS_CENTS_FIELD_NUMBER: _ClassVar[int]
    price_cents: int
    bonus_cents: int
    money_cents: int
    earned_bonus_cents: int
    def __init__(self, price_cents: int | None = ..., bonus_cents: int | None = ..., money_cents: int | None = ..., earned_bonus_cents: int | None = ...) -> None: ...

class OfflineBonusGameQuote(_message.Message):
    __slots__ = ("price_cents", "bonus_cents", "money_cents", "earned_bonus_cents", "earning_rate_bps", "payment_limit_bps", "available_bonus_cents", "reserved_bonus_cents", "bonus_allowed", "can_pay")
    PRICE_CENTS_FIELD_NUMBER: _ClassVar[int]
    BONUS_CENTS_FIELD_NUMBER: _ClassVar[int]
    MONEY_CENTS_FIELD_NUMBER: _ClassVar[int]
    EARNED_BONUS_CENTS_FIELD_NUMBER: _ClassVar[int]
    EARNING_RATE_BPS_FIELD_NUMBER: _ClassVar[int]
    PAYMENT_LIMIT_BPS_FIELD_NUMBER: _ClassVar[int]
    AVAILABLE_BONUS_CENTS_FIELD_NUMBER: _ClassVar[int]
    RESERVED_BONUS_CENTS_FIELD_NUMBER: _ClassVar[int]
    BONUS_ALLOWED_FIELD_NUMBER: _ClassVar[int]
    CAN_PAY_FIELD_NUMBER: _ClassVar[int]
    price_cents: int
    bonus_cents: int
    money_cents: int
    earned_bonus_cents: int
    earning_rate_bps: int
    payment_limit_bps: int
    available_bonus_cents: int
    reserved_bonus_cents: int
    bonus_allowed: bool
    can_pay: bool
    def __init__(self, price_cents: int | None = ..., bonus_cents: int | None = ..., money_cents: int | None = ..., earned_bonus_cents: int | None = ..., earning_rate_bps: int | None = ..., payment_limit_bps: int | None = ..., available_bonus_cents: int | None = ..., reserved_bonus_cents: int | None = ..., bonus_allowed: bool | None = ..., can_pay: bool | None = ...) -> None: ...

class EnableMinuteBonusRequest(_message.Message):
    __slots__ = ("device_id", "session_id", "snapshot_id", "snapshot_version", "last_sequence", "last_payload_hash", "idempotency_key")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    SNAPSHOT_ID_FIELD_NUMBER: _ClassVar[int]
    SNAPSHOT_VERSION_FIELD_NUMBER: _ClassVar[int]
    LAST_SEQUENCE_FIELD_NUMBER: _ClassVar[int]
    LAST_PAYLOAD_HASH_FIELD_NUMBER: _ClassVar[int]
    IDEMPOTENCY_KEY_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    session_id: str
    snapshot_id: str
    snapshot_version: int
    last_sequence: int
    last_payload_hash: str
    idempotency_key: str
    def __init__(self, device_id: str | None = ..., session_id: str | None = ..., snapshot_id: str | None = ..., snapshot_version: int | None = ..., last_sequence: int | None = ..., last_payload_hash: str | None = ..., idempotency_key: str | None = ...) -> None: ...

class MinuteBonusBudgetPayload(_message.Message):
    __slots__ = ("grant_id", "schema_version", "grant_version", "client_id", "session_id", "device_id", "snapshot_id", "snapshot_version", "checkpoint_sequence", "checkpoint_hash", "budget_cents", "payment_limit_bps", "issued_at", "idempotency_key")
    GRANT_ID_FIELD_NUMBER: _ClassVar[int]
    SCHEMA_VERSION_FIELD_NUMBER: _ClassVar[int]
    GRANT_VERSION_FIELD_NUMBER: _ClassVar[int]
    CLIENT_ID_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    SNAPSHOT_ID_FIELD_NUMBER: _ClassVar[int]
    SNAPSHOT_VERSION_FIELD_NUMBER: _ClassVar[int]
    CHECKPOINT_SEQUENCE_FIELD_NUMBER: _ClassVar[int]
    CHECKPOINT_HASH_FIELD_NUMBER: _ClassVar[int]
    BUDGET_CENTS_FIELD_NUMBER: _ClassVar[int]
    PAYMENT_LIMIT_BPS_FIELD_NUMBER: _ClassVar[int]
    ISSUED_AT_FIELD_NUMBER: _ClassVar[int]
    IDEMPOTENCY_KEY_FIELD_NUMBER: _ClassVar[int]
    grant_id: str
    schema_version: int
    grant_version: int
    client_id: str
    session_id: str
    device_id: str
    snapshot_id: str
    snapshot_version: int
    checkpoint_sequence: int
    checkpoint_hash: str
    budget_cents: int
    payment_limit_bps: int
    issued_at: _timestamp_pb2.Timestamp
    idempotency_key: str
    def __init__(self, grant_id: str | None = ..., schema_version: int | None = ..., grant_version: int | None = ..., client_id: str | None = ..., session_id: str | None = ..., device_id: str | None = ..., snapshot_id: str | None = ..., snapshot_version: int | None = ..., checkpoint_sequence: int | None = ..., checkpoint_hash: str | None = ..., budget_cents: int | None = ..., payment_limit_bps: int | None = ..., issued_at: datetime.datetime | _timestamp_pb2.Timestamp | _Mapping | None = ..., idempotency_key: str | None = ...) -> None: ...

class SignedMinuteBonusBudget(_message.Message):
    __slots__ = ("payload", "signing_key_id", "signature")
    PAYLOAD_FIELD_NUMBER: _ClassVar[int]
    SIGNING_KEY_ID_FIELD_NUMBER: _ClassVar[int]
    SIGNATURE_FIELD_NUMBER: _ClassVar[int]
    payload: MinuteBonusBudgetPayload
    signing_key_id: str
    signature: bytes
    def __init__(self, payload: MinuteBonusBudgetPayload | _Mapping | None = ..., signing_key_id: str | None = ..., signature: bytes | None = ...) -> None: ...

class OfflinePortalSnapshot(_message.Message):
    __slots__ = ("client_id", "nickname", "phone", "balance_cents", "balance_bonus", "available_time_minutes", "balance_operations", "sessions", "charges", "purchases", "entitlements", "tariffs", "reservations", "payment_methods", "purchased_package", "bonus_wallet", "active_package")
    CLIENT_ID_FIELD_NUMBER: _ClassVar[int]
    NICKNAME_FIELD_NUMBER: _ClassVar[int]
    PHONE_FIELD_NUMBER: _ClassVar[int]
    BALANCE_CENTS_FIELD_NUMBER: _ClassVar[int]
    BALANCE_BONUS_FIELD_NUMBER: _ClassVar[int]
    AVAILABLE_TIME_MINUTES_FIELD_NUMBER: _ClassVar[int]
    BALANCE_OPERATIONS_FIELD_NUMBER: _ClassVar[int]
    SESSIONS_FIELD_NUMBER: _ClassVar[int]
    CHARGES_FIELD_NUMBER: _ClassVar[int]
    PURCHASES_FIELD_NUMBER: _ClassVar[int]
    ENTITLEMENTS_FIELD_NUMBER: _ClassVar[int]
    TARIFFS_FIELD_NUMBER: _ClassVar[int]
    RESERVATIONS_FIELD_NUMBER: _ClassVar[int]
    PAYMENT_METHODS_FIELD_NUMBER: _ClassVar[int]
    PURCHASED_PACKAGE_FIELD_NUMBER: _ClassVar[int]
    BONUS_WALLET_FIELD_NUMBER: _ClassVar[int]
    ACTIVE_PACKAGE_FIELD_NUMBER: _ClassVar[int]
    client_id: str
    nickname: str
    phone: str
    balance_cents: int
    balance_bonus: int
    available_time_minutes: int
    balance_operations: _containers.RepeatedCompositeFieldContainer[OfflineBalanceOperation]
    sessions: _containers.RepeatedCompositeFieldContainer[OfflinePortalSession]
    charges: _containers.RepeatedCompositeFieldContainer[OfflinePortalCharge]
    purchases: _containers.RepeatedCompositeFieldContainer[OfflinePortalPurchase]
    entitlements: _containers.RepeatedCompositeFieldContainer[OfflinePortalEntitlement]
    tariffs: _containers.RepeatedCompositeFieldContainer[OfflinePortalTariff]
    reservations: _containers.RepeatedCompositeFieldContainer[OfflinePortalReservation]
    payment_methods: _containers.RepeatedCompositeFieldContainer[OfflinePaymentMethod]
    purchased_package: _offline_session_snapshot_pb2.SignedOfflineSessionSnapshot
    bonus_wallet: OfflineBonusWallet
    active_package: _offline_session_snapshot_pb2.SignedOfflineSessionSnapshot
    def __init__(self, client_id: str | None = ..., nickname: str | None = ..., phone: str | None = ..., balance_cents: int | None = ..., balance_bonus: int | None = ..., available_time_minutes: int | None = ..., balance_operations: _Iterable[OfflineBalanceOperation | _Mapping] | None = ..., sessions: _Iterable[OfflinePortalSession | _Mapping] | None = ..., charges: _Iterable[OfflinePortalCharge | _Mapping] | None = ..., purchases: _Iterable[OfflinePortalPurchase | _Mapping] | None = ..., entitlements: _Iterable[OfflinePortalEntitlement | _Mapping] | None = ..., tariffs: _Iterable[OfflinePortalTariff | _Mapping] | None = ..., reservations: _Iterable[OfflinePortalReservation | _Mapping] | None = ..., payment_methods: _Iterable[OfflinePaymentMethod | _Mapping] | None = ..., purchased_package: _offline_session_snapshot_pb2.SignedOfflineSessionSnapshot | _Mapping | None = ..., bonus_wallet: OfflineBonusWallet | _Mapping | None = ..., active_package: _offline_session_snapshot_pb2.SignedOfflineSessionSnapshot | _Mapping | None = ...) -> None: ...

class OfflineBonusWallet(_message.Message):
    __slots__ = ("total_cents", "available_cents", "reserved_cents", "pending_cents")
    TOTAL_CENTS_FIELD_NUMBER: _ClassVar[int]
    AVAILABLE_CENTS_FIELD_NUMBER: _ClassVar[int]
    RESERVED_CENTS_FIELD_NUMBER: _ClassVar[int]
    PENDING_CENTS_FIELD_NUMBER: _ClassVar[int]
    total_cents: int
    available_cents: int
    reserved_cents: int
    pending_cents: int
    def __init__(self, total_cents: int | None = ..., available_cents: int | None = ..., reserved_cents: int | None = ..., pending_cents: int | None = ...) -> None: ...

class OfflinePaymentPart(_message.Message):
    __slots__ = ("method", "amount_cents", "reference")
    METHOD_FIELD_NUMBER: _ClassVar[int]
    AMOUNT_CENTS_FIELD_NUMBER: _ClassVar[int]
    REFERENCE_FIELD_NUMBER: _ClassVar[int]
    method: str
    amount_cents: int
    reference: str
    def __init__(self, method: str | None = ..., amount_cents: int | None = ..., reference: str | None = ...) -> None: ...

class OfflineBalanceOperation(_message.Message):
    __slots__ = ("id", "operation_type", "amount_cents", "bonus_amount", "reason", "created_at", "payment_parts")
    ID_FIELD_NUMBER: _ClassVar[int]
    OPERATION_TYPE_FIELD_NUMBER: _ClassVar[int]
    AMOUNT_CENTS_FIELD_NUMBER: _ClassVar[int]
    BONUS_AMOUNT_FIELD_NUMBER: _ClassVar[int]
    REASON_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    PAYMENT_PARTS_FIELD_NUMBER: _ClassVar[int]
    id: str
    operation_type: str
    amount_cents: int
    bonus_amount: int
    reason: str
    created_at: str
    payment_parts: _containers.RepeatedCompositeFieldContainer[OfflinePaymentPart]
    def __init__(self, id: str | None = ..., operation_type: str | None = ..., amount_cents: int | None = ..., bonus_amount: int | None = ..., reason: str | None = ..., created_at: str | None = ..., payment_parts: _Iterable[OfflinePaymentPart | _Mapping] | None = ...) -> None: ...

class OfflinePortalSession(_message.Message):
    __slots__ = ("id", "workstation_id", "status", "started_at", "ended_at", "tariff_id", "tariff_name", "tariff_quantity", "workstation_name", "duration_minutes")
    ID_FIELD_NUMBER: _ClassVar[int]
    WORKSTATION_ID_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    STARTED_AT_FIELD_NUMBER: _ClassVar[int]
    ENDED_AT_FIELD_NUMBER: _ClassVar[int]
    TARIFF_ID_FIELD_NUMBER: _ClassVar[int]
    TARIFF_NAME_FIELD_NUMBER: _ClassVar[int]
    TARIFF_QUANTITY_FIELD_NUMBER: _ClassVar[int]
    WORKSTATION_NAME_FIELD_NUMBER: _ClassVar[int]
    DURATION_MINUTES_FIELD_NUMBER: _ClassVar[int]
    id: str
    workstation_id: str
    status: str
    started_at: str
    ended_at: str
    tariff_id: str
    tariff_name: str
    tariff_quantity: int
    workstation_name: str
    duration_minutes: int
    def __init__(self, id: str | None = ..., workstation_id: str | None = ..., status: str | None = ..., started_at: str | None = ..., ended_at: str | None = ..., tariff_id: str | None = ..., tariff_name: str | None = ..., tariff_quantity: int | None = ..., workstation_name: str | None = ..., duration_minutes: int | None = ...) -> None: ...

class OfflinePortalCharge(_message.Message):
    __slots__ = ("id", "session_id", "tariff_id", "duration_minutes", "amount_cents", "tariff_name", "created_at")
    ID_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    TARIFF_ID_FIELD_NUMBER: _ClassVar[int]
    DURATION_MINUTES_FIELD_NUMBER: _ClassVar[int]
    AMOUNT_CENTS_FIELD_NUMBER: _ClassVar[int]
    TARIFF_NAME_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    id: str
    session_id: str
    tariff_id: str
    duration_minutes: int
    amount_cents: int
    tariff_name: str
    created_at: str
    def __init__(self, id: str | None = ..., session_id: str | None = ..., tariff_id: str | None = ..., duration_minutes: int | None = ..., amount_cents: int | None = ..., tariff_name: str | None = ..., created_at: str | None = ...) -> None: ...

class OfflinePortalPurchase(_message.Message):
    __slots__ = ("id", "product_name", "quantity", "total_price_cents", "payment_method", "created_at", "payment_parts")
    ID_FIELD_NUMBER: _ClassVar[int]
    PRODUCT_NAME_FIELD_NUMBER: _ClassVar[int]
    QUANTITY_FIELD_NUMBER: _ClassVar[int]
    TOTAL_PRICE_CENTS_FIELD_NUMBER: _ClassVar[int]
    PAYMENT_METHOD_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    PAYMENT_PARTS_FIELD_NUMBER: _ClassVar[int]
    id: str
    product_name: str
    quantity: int
    total_price_cents: int
    payment_method: str
    created_at: str
    payment_parts: _containers.RepeatedCompositeFieldContainer[OfflinePaymentPart]
    def __init__(self, id: str | None = ..., product_name: str | None = ..., quantity: int | None = ..., total_price_cents: int | None = ..., payment_method: str | None = ..., created_at: str | None = ..., payment_parts: _Iterable[OfflinePaymentPart | _Mapping] | None = ...) -> None: ...

class OfflinePortalEntitlement(_message.Message):
    __slots__ = ("id", "tariff_id", "zone_id", "status", "duration_minutes", "remaining_minutes", "price_cents", "queue_position", "tariff_name", "purchased_at", "activated_at", "time_restricted", "sale_window_start_minute", "sale_window_end_minute", "usage_window_start_minute", "usage_window_end_minute", "window_timezone", "audience")
    ID_FIELD_NUMBER: _ClassVar[int]
    TARIFF_ID_FIELD_NUMBER: _ClassVar[int]
    ZONE_ID_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    DURATION_MINUTES_FIELD_NUMBER: _ClassVar[int]
    REMAINING_MINUTES_FIELD_NUMBER: _ClassVar[int]
    PRICE_CENTS_FIELD_NUMBER: _ClassVar[int]
    QUEUE_POSITION_FIELD_NUMBER: _ClassVar[int]
    TARIFF_NAME_FIELD_NUMBER: _ClassVar[int]
    PURCHASED_AT_FIELD_NUMBER: _ClassVar[int]
    ACTIVATED_AT_FIELD_NUMBER: _ClassVar[int]
    TIME_RESTRICTED_FIELD_NUMBER: _ClassVar[int]
    SALE_WINDOW_START_MINUTE_FIELD_NUMBER: _ClassVar[int]
    SALE_WINDOW_END_MINUTE_FIELD_NUMBER: _ClassVar[int]
    USAGE_WINDOW_START_MINUTE_FIELD_NUMBER: _ClassVar[int]
    USAGE_WINDOW_END_MINUTE_FIELD_NUMBER: _ClassVar[int]
    WINDOW_TIMEZONE_FIELD_NUMBER: _ClassVar[int]
    AUDIENCE_FIELD_NUMBER: _ClassVar[int]
    id: str
    tariff_id: str
    zone_id: str
    status: str
    duration_minutes: int
    remaining_minutes: int
    price_cents: int
    queue_position: int
    tariff_name: str
    purchased_at: str
    activated_at: str
    time_restricted: bool
    sale_window_start_minute: int
    sale_window_end_minute: int
    usage_window_start_minute: int
    usage_window_end_minute: int
    window_timezone: str
    audience: str
    def __init__(self, id: str | None = ..., tariff_id: str | None = ..., zone_id: str | None = ..., status: str | None = ..., duration_minutes: int | None = ..., remaining_minutes: int | None = ..., price_cents: int | None = ..., queue_position: int | None = ..., tariff_name: str | None = ..., purchased_at: str | None = ..., activated_at: str | None = ..., time_restricted: bool | None = ..., sale_window_start_minute: int | None = ..., sale_window_end_minute: int | None = ..., usage_window_start_minute: int | None = ..., usage_window_end_minute: int | None = ..., window_timezone: str | None = ..., audience: str | None = ...) -> None: ...

class OfflinePortalTariff(_message.Message):
    __slots__ = ("id", "name", "zone_id", "duration_minutes", "price_cents", "time_restricted", "sale_window_start_minute", "sale_window_end_minute", "usage_window_start_minute", "usage_window_end_minute", "window_timezone", "audience")
    ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    ZONE_ID_FIELD_NUMBER: _ClassVar[int]
    DURATION_MINUTES_FIELD_NUMBER: _ClassVar[int]
    PRICE_CENTS_FIELD_NUMBER: _ClassVar[int]
    TIME_RESTRICTED_FIELD_NUMBER: _ClassVar[int]
    SALE_WINDOW_START_MINUTE_FIELD_NUMBER: _ClassVar[int]
    SALE_WINDOW_END_MINUTE_FIELD_NUMBER: _ClassVar[int]
    USAGE_WINDOW_START_MINUTE_FIELD_NUMBER: _ClassVar[int]
    USAGE_WINDOW_END_MINUTE_FIELD_NUMBER: _ClassVar[int]
    WINDOW_TIMEZONE_FIELD_NUMBER: _ClassVar[int]
    AUDIENCE_FIELD_NUMBER: _ClassVar[int]
    id: str
    name: str
    zone_id: str
    duration_minutes: int
    price_cents: int
    time_restricted: bool
    sale_window_start_minute: int
    sale_window_end_minute: int
    usage_window_start_minute: int
    usage_window_end_minute: int
    window_timezone: str
    audience: str
    def __init__(self, id: str | None = ..., name: str | None = ..., zone_id: str | None = ..., duration_minutes: int | None = ..., price_cents: int | None = ..., time_restricted: bool | None = ..., sale_window_start_minute: int | None = ..., sale_window_end_minute: int | None = ..., usage_window_start_minute: int | None = ..., usage_window_end_minute: int | None = ..., window_timezone: str | None = ..., audience: str | None = ...) -> None: ...

class OfflinePortalReservation(_message.Message):
    __slots__ = ("id", "workstation_ids", "start_at", "end_at", "status", "tariff_id")
    ID_FIELD_NUMBER: _ClassVar[int]
    WORKSTATION_IDS_FIELD_NUMBER: _ClassVar[int]
    START_AT_FIELD_NUMBER: _ClassVar[int]
    END_AT_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    TARIFF_ID_FIELD_NUMBER: _ClassVar[int]
    id: str
    workstation_ids: _containers.RepeatedScalarFieldContainer[str]
    start_at: str
    end_at: str
    status: str
    tariff_id: str
    def __init__(self, id: str | None = ..., workstation_ids: _Iterable[str] | None = ..., start_at: str | None = ..., end_at: str | None = ..., status: str | None = ..., tariff_id: str | None = ...) -> None: ...

class OfflinePaymentMethod(_message.Message):
    __slots__ = ("key", "name")
    KEY_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    key: str
    name: str
    def __init__(self, key: str | None = ..., name: str | None = ...) -> None: ...
