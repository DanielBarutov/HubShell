import datetime
from collections.abc import Iterable as _Iterable
from collections.abc import Mapping as _Mapping
from typing import ClassVar as _ClassVar

from google.protobuf import descriptor as _descriptor
from google.protobuf import empty_pb2 as _empty_pb2
from google.protobuf import message as _message
from google.protobuf import timestamp_pb2 as _timestamp_pb2
from google.protobuf.internal import containers as _containers

DESCRIPTOR: _descriptor.FileDescriptor

class DeviceHealthRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class DeviceHealthResponse(_message.Message):
    __slots__ = ("service", "status", "version")
    SERVICE_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    service: str
    status: str
    version: str
    def __init__(self, service: str | None = ..., status: str | None = ..., version: str | None = ...) -> None: ...

class DeviceEnrollmentRequest(_message.Message):
    __slots__ = ("mac_addresses", "installation_id")
    MAC_ADDRESSES_FIELD_NUMBER: _ClassVar[int]
    INSTALLATION_ID_FIELD_NUMBER: _ClassVar[int]
    mac_addresses: _containers.RepeatedScalarFieldContainer[str]
    installation_id: str
    def __init__(self, mac_addresses: _Iterable[str] | None = ..., installation_id: str | None = ...) -> None: ...

class DeviceEnrollmentResponse(_message.Message):
    __slots__ = ("state", "device_id", "workstation_id", "workstation_name", "access_token", "expires_in")
    STATE_FIELD_NUMBER: _ClassVar[int]
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    WORKSTATION_ID_FIELD_NUMBER: _ClassVar[int]
    WORKSTATION_NAME_FIELD_NUMBER: _ClassVar[int]
    ACCESS_TOKEN_FIELD_NUMBER: _ClassVar[int]
    EXPIRES_IN_FIELD_NUMBER: _ClassVar[int]
    state: str
    device_id: str
    workstation_id: str
    workstation_name: str
    access_token: str
    expires_in: int
    def __init__(self, state: str | None = ..., device_id: str | None = ..., workstation_id: str | None = ..., workstation_name: str | None = ..., access_token: str | None = ..., expires_in: int | None = ...) -> None: ...

class DeviceHeartbeatRequest(_message.Message):
    __slots__ = ("device_id", "client_version", "capabilities")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    CLIENT_VERSION_FIELD_NUMBER: _ClassVar[int]
    CAPABILITIES_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    client_version: str
    capabilities: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, device_id: str | None = ..., client_version: str | None = ..., capabilities: _Iterable[str] | None = ...) -> None: ...

class DeviceHeartbeatResponse(_message.Message):
    __slots__ = ("device_id", "workstation_id", "workstation_name", "group_id", "theme", "manager_password_verifier", "lockdown_policy", "reservation_starts_at", "reservation_ends_at", "time_notification_rules", "wallpaper")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    WORKSTATION_ID_FIELD_NUMBER: _ClassVar[int]
    WORKSTATION_NAME_FIELD_NUMBER: _ClassVar[int]
    GROUP_ID_FIELD_NUMBER: _ClassVar[int]
    THEME_FIELD_NUMBER: _ClassVar[int]
    MANAGER_PASSWORD_VERIFIER_FIELD_NUMBER: _ClassVar[int]
    LOCKDOWN_POLICY_FIELD_NUMBER: _ClassVar[int]
    RESERVATION_STARTS_AT_FIELD_NUMBER: _ClassVar[int]
    RESERVATION_ENDS_AT_FIELD_NUMBER: _ClassVar[int]
    TIME_NOTIFICATION_RULES_FIELD_NUMBER: _ClassVar[int]
    WALLPAPER_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    workstation_id: str
    workstation_name: str
    group_id: str
    theme: str
    manager_password_verifier: str
    lockdown_policy: WorkstationLockdownPolicy
    reservation_starts_at: _timestamp_pb2.Timestamp
    reservation_ends_at: _timestamp_pb2.Timestamp
    time_notification_rules: _containers.RepeatedCompositeFieldContainer[TimeNotificationRule]
    wallpaper: DeviceWallpaperState
    def __init__(self, device_id: str | None = ..., workstation_id: str | None = ..., workstation_name: str | None = ..., group_id: str | None = ..., theme: str | None = ..., manager_password_verifier: str | None = ..., lockdown_policy: WorkstationLockdownPolicy | _Mapping | None = ..., reservation_starts_at: datetime.datetime | _timestamp_pb2.Timestamp | _Mapping | None = ..., reservation_ends_at: datetime.datetime | _timestamp_pb2.Timestamp | _Mapping | None = ..., time_notification_rules: _Iterable[TimeNotificationRule | _Mapping] | None = ..., wallpaper: DeviceWallpaperState | _Mapping | None = ...) -> None: ...

class DeviceWallpaperState(_message.Message):
    __slots__ = ("assigned", "unassigned")
    ASSIGNED_FIELD_NUMBER: _ClassVar[int]
    UNASSIGNED_FIELD_NUMBER: _ClassVar[int]
    assigned: DeviceWallpaper
    unassigned: _empty_pb2.Empty
    def __init__(self, assigned: DeviceWallpaper | _Mapping | None = ..., unassigned: _empty_pb2.Empty | _Mapping | None = ...) -> None: ...

class DeviceWallpaper(_message.Message):
    __slots__ = ("id", "sha256")
    ID_FIELD_NUMBER: _ClassVar[int]
    SHA256_FIELD_NUMBER: _ClassVar[int]
    id: str
    sha256: str
    def __init__(self, id: str | None = ..., sha256: str | None = ...) -> None: ...

class DeviceWallpaperRequest(_message.Message):
    __slots__ = ("device_id", "wallpaper_id")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    WALLPAPER_ID_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    wallpaper_id: str
    def __init__(self, device_id: str | None = ..., wallpaper_id: str | None = ...) -> None: ...

class DeviceWallpaperResponse(_message.Message):
    __slots__ = ("media_type", "content")
    MEDIA_TYPE_FIELD_NUMBER: _ClassVar[int]
    CONTENT_FIELD_NUMBER: _ClassVar[int]
    media_type: str
    content: bytes
    def __init__(self, media_type: str | None = ..., content: bytes | None = ...) -> None: ...

class TimeNotificationRule(_message.Message):
    __slots__ = ("id", "threshold_minutes", "message", "play_sound", "sound", "custom_sound_path", "show_system_notification")
    ID_FIELD_NUMBER: _ClassVar[int]
    THRESHOLD_MINUTES_FIELD_NUMBER: _ClassVar[int]
    MESSAGE_FIELD_NUMBER: _ClassVar[int]
    PLAY_SOUND_FIELD_NUMBER: _ClassVar[int]
    SOUND_FIELD_NUMBER: _ClassVar[int]
    CUSTOM_SOUND_PATH_FIELD_NUMBER: _ClassVar[int]
    SHOW_SYSTEM_NOTIFICATION_FIELD_NUMBER: _ClassVar[int]
    id: str
    threshold_minutes: int
    message: str
    play_sound: bool
    sound: str
    custom_sound_path: str
    show_system_notification: bool
    def __init__(self, id: str | None = ..., threshold_minutes: int | None = ..., message: str | None = ..., play_sound: bool | None = ..., sound: str | None = ..., custom_sound_path: str | None = ..., show_system_notification: bool | None = ...) -> None: ...

class DeviceCommandWatchRequest(_message.Message):
    __slots__ = ("device_id",)
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    def __init__(self, device_id: str | None = ...) -> None: ...

class DeviceCommandAcknowledgementRequest(_message.Message):
    __slots__ = ("command_id", "device_id", "success", "message")
    COMMAND_ID_FIELD_NUMBER: _ClassVar[int]
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    SUCCESS_FIELD_NUMBER: _ClassVar[int]
    MESSAGE_FIELD_NUMBER: _ClassVar[int]
    command_id: str
    device_id: str
    success: bool
    message: str
    def __init__(self, command_id: str | None = ..., device_id: str | None = ..., success: bool | None = ..., message: str | None = ...) -> None: ...

class DeviceCommand(_message.Message):
    __slots__ = ("id", "command_type", "payload_json", "idempotency_key", "status", "acknowledgement_message", "expires_at")
    ID_FIELD_NUMBER: _ClassVar[int]
    COMMAND_TYPE_FIELD_NUMBER: _ClassVar[int]
    PAYLOAD_JSON_FIELD_NUMBER: _ClassVar[int]
    IDEMPOTENCY_KEY_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    ACKNOWLEDGEMENT_MESSAGE_FIELD_NUMBER: _ClassVar[int]
    EXPIRES_AT_FIELD_NUMBER: _ClassVar[int]
    id: str
    command_type: str
    payload_json: str
    idempotency_key: str
    status: str
    acknowledgement_message: str
    expires_at: str
    def __init__(self, id: str | None = ..., command_type: str | None = ..., payload_json: str | None = ..., idempotency_key: str | None = ..., status: str | None = ..., acknowledgement_message: str | None = ..., expires_at: str | None = ...) -> None: ...

class WorkstationLockdownPolicy(_message.Message):
    __slots__ = ("deployment_mode", "shell_enabled", "user_self_login_enabled", "lock_after_session", "restart_after_session", "hidden_drives", "block_external_storage", "disable_start_menu", "disable_desktop_switching", "blocked_window_rules", "allowed_application_ids", "version")
    DEPLOYMENT_MODE_FIELD_NUMBER: _ClassVar[int]
    SHELL_ENABLED_FIELD_NUMBER: _ClassVar[int]
    USER_SELF_LOGIN_ENABLED_FIELD_NUMBER: _ClassVar[int]
    LOCK_AFTER_SESSION_FIELD_NUMBER: _ClassVar[int]
    RESTART_AFTER_SESSION_FIELD_NUMBER: _ClassVar[int]
    HIDDEN_DRIVES_FIELD_NUMBER: _ClassVar[int]
    BLOCK_EXTERNAL_STORAGE_FIELD_NUMBER: _ClassVar[int]
    DISABLE_START_MENU_FIELD_NUMBER: _ClassVar[int]
    DISABLE_DESKTOP_SWITCHING_FIELD_NUMBER: _ClassVar[int]
    BLOCKED_WINDOW_RULES_FIELD_NUMBER: _ClassVar[int]
    ALLOWED_APPLICATION_IDS_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    deployment_mode: str
    shell_enabled: bool
    user_self_login_enabled: bool
    lock_after_session: bool
    restart_after_session: bool
    hidden_drives: _containers.RepeatedScalarFieldContainer[str]
    block_external_storage: bool
    disable_start_menu: bool
    disable_desktop_switching: bool
    blocked_window_rules: _containers.RepeatedScalarFieldContainer[str]
    allowed_application_ids: _containers.RepeatedScalarFieldContainer[str]
    version: int
    def __init__(self, deployment_mode: str | None = ..., shell_enabled: bool | None = ..., user_self_login_enabled: bool | None = ..., lock_after_session: bool | None = ..., restart_after_session: bool | None = ..., hidden_drives: _Iterable[str] | None = ..., block_external_storage: bool | None = ..., disable_start_menu: bool | None = ..., disable_desktop_switching: bool | None = ..., blocked_window_rules: _Iterable[str] | None = ..., allowed_application_ids: _Iterable[str] | None = ..., version: int | None = ...) -> None: ...
