import datetime
from collections.abc import Iterable as _Iterable
from collections.abc import Mapping as _Mapping
from typing import ClassVar as _ClassVar

from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from google.protobuf import timestamp_pb2 as _timestamp_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper

DESCRIPTOR: _descriptor.FileDescriptor

class OfflinePackageStatus(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    OFFLINE_PACKAGE_STATUS_UNSPECIFIED: _ClassVar[OfflinePackageStatus]
    OFFLINE_PACKAGE_STATUS_ACTIVE: _ClassVar[OfflinePackageStatus]
    OFFLINE_PACKAGE_STATUS_QUEUED: _ClassVar[OfflinePackageStatus]
    OFFLINE_PACKAGE_STATUS_EXHAUSTED: _ClassVar[OfflinePackageStatus]
    OFFLINE_PACKAGE_STATUS_BURNED: _ClassVar[OfflinePackageStatus]
OFFLINE_PACKAGE_STATUS_UNSPECIFIED: OfflinePackageStatus
OFFLINE_PACKAGE_STATUS_ACTIVE: OfflinePackageStatus
OFFLINE_PACKAGE_STATUS_QUEUED: OfflinePackageStatus
OFFLINE_PACKAGE_STATUS_EXHAUSTED: OfflinePackageStatus
OFFLINE_PACKAGE_STATUS_BURNED: OfflinePackageStatus

class OfflinePackageSnapshot(_message.Message):
    __slots__ = ("package_id", "tariff_id", "zone_id", "remaining_minutes", "status", "usage_window_start_minute", "usage_window_end_minute", "window_timezone", "usage_window_closes_at")
    PACKAGE_ID_FIELD_NUMBER: _ClassVar[int]
    TARIFF_ID_FIELD_NUMBER: _ClassVar[int]
    ZONE_ID_FIELD_NUMBER: _ClassVar[int]
    REMAINING_MINUTES_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    USAGE_WINDOW_START_MINUTE_FIELD_NUMBER: _ClassVar[int]
    USAGE_WINDOW_END_MINUTE_FIELD_NUMBER: _ClassVar[int]
    WINDOW_TIMEZONE_FIELD_NUMBER: _ClassVar[int]
    USAGE_WINDOW_CLOSES_AT_FIELD_NUMBER: _ClassVar[int]
    package_id: str
    tariff_id: str
    zone_id: str
    remaining_minutes: int
    status: OfflinePackageStatus
    usage_window_start_minute: int
    usage_window_end_minute: int
    window_timezone: str
    usage_window_closes_at: _timestamp_pb2.Timestamp
    def __init__(self, package_id: str | None = ..., tariff_id: str | None = ..., zone_id: str | None = ..., remaining_minutes: int | None = ..., status: OfflinePackageStatus | str | None = ..., usage_window_start_minute: int | None = ..., usage_window_end_minute: int | None = ..., window_timezone: str | None = ..., usage_window_closes_at: datetime.datetime | _timestamp_pb2.Timestamp | _Mapping | None = ...) -> None: ...

class OfflineTariffSnapshot(_message.Message):
    __slots__ = ("tariff_id", "name", "zone_id", "package_minutes", "package_price_cents", "per_minute_price_cents", "is_purchasable", "usage_window_start_minute", "usage_window_end_minute", "window_timezone", "is_per_minute")
    TARIFF_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    ZONE_ID_FIELD_NUMBER: _ClassVar[int]
    PACKAGE_MINUTES_FIELD_NUMBER: _ClassVar[int]
    PACKAGE_PRICE_CENTS_FIELD_NUMBER: _ClassVar[int]
    PER_MINUTE_PRICE_CENTS_FIELD_NUMBER: _ClassVar[int]
    IS_PURCHASABLE_FIELD_NUMBER: _ClassVar[int]
    USAGE_WINDOW_START_MINUTE_FIELD_NUMBER: _ClassVar[int]
    USAGE_WINDOW_END_MINUTE_FIELD_NUMBER: _ClassVar[int]
    WINDOW_TIMEZONE_FIELD_NUMBER: _ClassVar[int]
    IS_PER_MINUTE_FIELD_NUMBER: _ClassVar[int]
    tariff_id: str
    name: str
    zone_id: str
    package_minutes: int
    package_price_cents: int
    per_minute_price_cents: int
    is_purchasable: bool
    usage_window_start_minute: int
    usage_window_end_minute: int
    window_timezone: str
    is_per_minute: bool
    def __init__(self, tariff_id: str | None = ..., name: str | None = ..., zone_id: str | None = ..., package_minutes: int | None = ..., package_price_cents: int | None = ..., per_minute_price_cents: int | None = ..., is_purchasable: bool | None = ..., usage_window_start_minute: int | None = ..., usage_window_end_minute: int | None = ..., window_timezone: str | None = ..., is_per_minute: bool | None = ...) -> None: ...

class OfflineSessionSnapshotPayload(_message.Message):
    __slots__ = ("snapshot_id", "schema_version", "snapshot_version", "issued_at", "client_id", "session_id", "device_id", "workstation_zone_id", "balance_cents", "debt_limit_cents", "login_grant_remaining_minutes", "packages", "tariffs", "policy_version", "purchase_idempotency_key", "purchase_money_cents", "purchase_bonus_cents", "transfer_handoff")
    SNAPSHOT_ID_FIELD_NUMBER: _ClassVar[int]
    SCHEMA_VERSION_FIELD_NUMBER: _ClassVar[int]
    SNAPSHOT_VERSION_FIELD_NUMBER: _ClassVar[int]
    ISSUED_AT_FIELD_NUMBER: _ClassVar[int]
    CLIENT_ID_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    WORKSTATION_ZONE_ID_FIELD_NUMBER: _ClassVar[int]
    BALANCE_CENTS_FIELD_NUMBER: _ClassVar[int]
    DEBT_LIMIT_CENTS_FIELD_NUMBER: _ClassVar[int]
    LOGIN_GRANT_REMAINING_MINUTES_FIELD_NUMBER: _ClassVar[int]
    PACKAGES_FIELD_NUMBER: _ClassVar[int]
    TARIFFS_FIELD_NUMBER: _ClassVar[int]
    POLICY_VERSION_FIELD_NUMBER: _ClassVar[int]
    PURCHASE_IDEMPOTENCY_KEY_FIELD_NUMBER: _ClassVar[int]
    PURCHASE_MONEY_CENTS_FIELD_NUMBER: _ClassVar[int]
    PURCHASE_BONUS_CENTS_FIELD_NUMBER: _ClassVar[int]
    TRANSFER_HANDOFF_FIELD_NUMBER: _ClassVar[int]
    snapshot_id: str
    schema_version: int
    snapshot_version: int
    issued_at: _timestamp_pb2.Timestamp
    client_id: str
    session_id: str
    device_id: str
    workstation_zone_id: str
    balance_cents: int
    debt_limit_cents: int
    login_grant_remaining_minutes: int
    packages: _containers.RepeatedCompositeFieldContainer[OfflinePackageSnapshot]
    tariffs: _containers.RepeatedCompositeFieldContainer[OfflineTariffSnapshot]
    policy_version: str
    purchase_idempotency_key: str
    purchase_money_cents: int
    purchase_bonus_cents: int
    transfer_handoff: OfflineTransferHandoff
    def __init__(self, snapshot_id: str | None = ..., schema_version: int | None = ..., snapshot_version: int | None = ..., issued_at: datetime.datetime | _timestamp_pb2.Timestamp | _Mapping | None = ..., client_id: str | None = ..., session_id: str | None = ..., device_id: str | None = ..., workstation_zone_id: str | None = ..., balance_cents: int | None = ..., debt_limit_cents: int | None = ..., login_grant_remaining_minutes: int | None = ..., packages: _Iterable[OfflinePackageSnapshot | _Mapping] | None = ..., tariffs: _Iterable[OfflineTariffSnapshot | _Mapping] | None = ..., policy_version: str | None = ..., purchase_idempotency_key: str | None = ..., purchase_money_cents: int | None = ..., purchase_bonus_cents: int | None = ..., transfer_handoff: OfflineTransferHandoff | _Mapping | None = ...) -> None: ...

class OfflineTransferHandoff(_message.Message):
    __slots__ = ("operation_id", "last_sequence", "last_payload_hash", "minute_bonus", "guest")
    OPERATION_ID_FIELD_NUMBER: _ClassVar[int]
    LAST_SEQUENCE_FIELD_NUMBER: _ClassVar[int]
    LAST_PAYLOAD_HASH_FIELD_NUMBER: _ClassVar[int]
    MINUTE_BONUS_FIELD_NUMBER: _ClassVar[int]
    GUEST_FIELD_NUMBER: _ClassVar[int]
    operation_id: str
    last_sequence: int
    last_payload_hash: str
    minute_bonus: OfflineTransferMinuteBonus
    guest: OfflineTransferGuest
    def __init__(self, operation_id: str | None = ..., last_sequence: int | None = ..., last_payload_hash: str | None = ..., minute_bonus: OfflineTransferMinuteBonus | _Mapping | None = ..., guest: OfflineTransferGuest | _Mapping | None = ...) -> None: ...

class OfflineTransferGuest(_message.Message):
    __slots__ = ("payment_id", "name", "applied_grant_ids")
    PAYMENT_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    APPLIED_GRANT_IDS_FIELD_NUMBER: _ClassVar[int]
    payment_id: str
    name: str
    applied_grant_ids: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, payment_id: str | None = ..., name: str | None = ..., applied_grant_ids: _Iterable[str] | None = ...) -> None: ...

class OfflineTransferMinuteBonus(_message.Message):
    __slots__ = ("grant_id", "version", "remaining_cents", "payment_limit_bps")
    GRANT_ID_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    REMAINING_CENTS_FIELD_NUMBER: _ClassVar[int]
    PAYMENT_LIMIT_BPS_FIELD_NUMBER: _ClassVar[int]
    grant_id: str
    version: int
    remaining_cents: int
    payment_limit_bps: int
    def __init__(self, grant_id: str | None = ..., version: int | None = ..., remaining_cents: int | None = ..., payment_limit_bps: int | None = ...) -> None: ...

class SignedOfflineSessionSnapshot(_message.Message):
    __slots__ = ("payload", "signing_key_id", "signature", "password_reset_required", "password_reset_token", "portal_access_token", "portal_access_expires_in")
    PAYLOAD_FIELD_NUMBER: _ClassVar[int]
    SIGNING_KEY_ID_FIELD_NUMBER: _ClassVar[int]
    SIGNATURE_FIELD_NUMBER: _ClassVar[int]
    PASSWORD_RESET_REQUIRED_FIELD_NUMBER: _ClassVar[int]
    PASSWORD_RESET_TOKEN_FIELD_NUMBER: _ClassVar[int]
    PORTAL_ACCESS_TOKEN_FIELD_NUMBER: _ClassVar[int]
    PORTAL_ACCESS_EXPIRES_IN_FIELD_NUMBER: _ClassVar[int]
    payload: OfflineSessionSnapshotPayload
    signing_key_id: str
    signature: bytes
    password_reset_required: bool
    password_reset_token: str
    portal_access_token: str
    portal_access_expires_in: int
    def __init__(self, payload: OfflineSessionSnapshotPayload | _Mapping | None = ..., signing_key_id: str | None = ..., signature: bytes | None = ..., password_reset_required: bool | None = ..., password_reset_token: str | None = ..., portal_access_token: str | None = ..., portal_access_expires_in: int | None = ...) -> None: ...

class GuestSessionAccessPayload(_message.Message):
    __slots__ = ("grant_id", "schema_version", "issued_at", "expires_at", "payment_id", "session_id", "device_id", "workstation_zone_id", "guest_name", "tariff_id", "tariff_name", "duration_minutes", "tariff_quantity")
    GRANT_ID_FIELD_NUMBER: _ClassVar[int]
    SCHEMA_VERSION_FIELD_NUMBER: _ClassVar[int]
    ISSUED_AT_FIELD_NUMBER: _ClassVar[int]
    EXPIRES_AT_FIELD_NUMBER: _ClassVar[int]
    PAYMENT_ID_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    WORKSTATION_ZONE_ID_FIELD_NUMBER: _ClassVar[int]
    GUEST_NAME_FIELD_NUMBER: _ClassVar[int]
    TARIFF_ID_FIELD_NUMBER: _ClassVar[int]
    TARIFF_NAME_FIELD_NUMBER: _ClassVar[int]
    DURATION_MINUTES_FIELD_NUMBER: _ClassVar[int]
    TARIFF_QUANTITY_FIELD_NUMBER: _ClassVar[int]
    grant_id: str
    schema_version: int
    issued_at: _timestamp_pb2.Timestamp
    expires_at: _timestamp_pb2.Timestamp
    payment_id: str
    session_id: str
    device_id: str
    workstation_zone_id: str
    guest_name: str
    tariff_id: str
    tariff_name: str
    duration_minutes: int
    tariff_quantity: int
    def __init__(self, grant_id: str | None = ..., schema_version: int | None = ..., issued_at: datetime.datetime | _timestamp_pb2.Timestamp | _Mapping | None = ..., expires_at: datetime.datetime | _timestamp_pb2.Timestamp | _Mapping | None = ..., payment_id: str | None = ..., session_id: str | None = ..., device_id: str | None = ..., workstation_zone_id: str | None = ..., guest_name: str | None = ..., tariff_id: str | None = ..., tariff_name: str | None = ..., duration_minutes: int | None = ..., tariff_quantity: int | None = ...) -> None: ...

class SignedGuestSessionAccess(_message.Message):
    __slots__ = ("payload", "signing_key_id", "signature")
    PAYLOAD_FIELD_NUMBER: _ClassVar[int]
    SIGNING_KEY_ID_FIELD_NUMBER: _ClassVar[int]
    SIGNATURE_FIELD_NUMBER: _ClassVar[int]
    payload: GuestSessionAccessPayload
    signing_key_id: str
    signature: bytes
    def __init__(self, payload: GuestSessionAccessPayload | _Mapping | None = ..., signing_key_id: str | None = ..., signature: bytes | None = ...) -> None: ...
