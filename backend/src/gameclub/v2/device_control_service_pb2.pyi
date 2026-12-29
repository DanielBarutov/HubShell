import datetime

from google.protobuf import timestamp_pb2 as _timestamp_pb2
from google.protobuf import empty_pb2 as _empty_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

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
    def __init__(self, service: _Optional[str] = ..., status: _Optional[str] = ..., version: _Optional[str] = ...) -> None: ...

class DeviceEnrollmentRequest(_message.Message):
    __slots__ = ("mac_addresses", "installation_id")
    MAC_ADDRESSES_FIELD_NUMBER: _ClassVar[int]
    INSTALLATION_ID_FIELD_NUMBER: _ClassVar[int]
    mac_addresses: _containers.RepeatedScalarFieldContainer[str]
    installation_id: str
    def __init__(self, mac_addresses: _Optional[_Iterable[str]] = ..., installation_id: _Optional[str] = ...) -> None: ...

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
    def __init__(self, state: _Optional[str] = ..., device_id: _Optional[str] = ..., workstation_id: _Optional[str] = ..., workstation_name: _Optional[str] = ..., access_token: _Optional[str] = ..., expires_in: _Optional[int] = ...) -> None: ...

class DeviceHeartbeatRequest(_message.Message):
    __slots__ = ("device_id", "client_version", "capabilities", "windows_restrictions_report")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    CLIENT_VERSION_FIELD_NUMBER: _ClassVar[int]
    CAPABILITIES_FIELD_NUMBER: _ClassVar[int]
    WINDOWS_RESTRICTIONS_REPORT_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    client_version: str
    capabilities: _containers.RepeatedScalarFieldContainer[str]
    windows_restrictions_report: WindowsRestrictionsReport
    def __init__(self, device_id: _Optional[str] = ..., client_version: _Optional[str] = ..., capabilities: _Optional[_Iterable[str]] = ..., windows_restrictions_report: _Optional[_Union[WindowsRestrictionsReport, _Mapping]] = ...) -> None: ...

class DeviceHeartbeatResponse(_message.Message):
    __slots__ = ("device_id", "workstation_id", "workstation_name", "group_id", "theme", "manager_password_verifier", "lockdown_policy", "reservation_starts_at", "reservation_ends_at", "time_notification_rules", "wallpaper", "accent_color", "windows_restrictions", "maintenance_lift_enabled", "custom_game_processes", "game_saves", "widget_notifications")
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
    ACCENT_COLOR_FIELD_NUMBER: _ClassVar[int]
    WINDOWS_RESTRICTIONS_FIELD_NUMBER: _ClassVar[int]
    MAINTENANCE_LIFT_ENABLED_FIELD_NUMBER: _ClassVar[int]
    CUSTOM_GAME_PROCESSES_FIELD_NUMBER: _ClassVar[int]
    GAME_SAVES_FIELD_NUMBER: _ClassVar[int]
    WIDGET_NOTIFICATIONS_FIELD_NUMBER: _ClassVar[int]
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
    accent_color: str
    windows_restrictions: WindowsRestrictions
    maintenance_lift_enabled: bool
    custom_game_processes: _containers.RepeatedCompositeFieldContainer[CustomGameProcess]
    game_saves: GameSavesSettings
    widget_notifications: _containers.RepeatedCompositeFieldContainer[WidgetNotification]
    def __init__(self, device_id: _Optional[str] = ..., workstation_id: _Optional[str] = ..., workstation_name: _Optional[str] = ..., group_id: _Optional[str] = ..., theme: _Optional[str] = ..., manager_password_verifier: _Optional[str] = ..., lockdown_policy: _Optional[_Union[WorkstationLockdownPolicy, _Mapping]] = ..., reservation_starts_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., reservation_ends_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., time_notification_rules: _Optional[_Iterable[_Union[TimeNotificationRule, _Mapping]]] = ..., wallpaper: _Optional[_Union[DeviceWallpaperState, _Mapping]] = ..., accent_color: _Optional[str] = ..., windows_restrictions: _Optional[_Union[WindowsRestrictions, _Mapping]] = ..., maintenance_lift_enabled: _Optional[bool] = ..., custom_game_processes: _Optional[_Iterable[_Union[CustomGameProcess, _Mapping]]] = ..., game_saves: _Optional[_Union[GameSavesSettings, _Mapping]] = ..., widget_notifications: _Optional[_Iterable[_Union[WidgetNotification, _Mapping]]] = ...) -> None: ...

class GameSavesSettings(_message.Message):
    __slots__ = ("enabled", "smb_folder", "local_path", "process_names", "revision")
    ENABLED_FIELD_NUMBER: _ClassVar[int]
    SMB_FOLDER_FIELD_NUMBER: _ClassVar[int]
    LOCAL_PATH_FIELD_NUMBER: _ClassVar[int]
    PROCESS_NAMES_FIELD_NUMBER: _ClassVar[int]
    REVISION_FIELD_NUMBER: _ClassVar[int]
    enabled: bool
    smb_folder: str
    local_path: str
    process_names: _containers.RepeatedScalarFieldContainer[str]
    revision: int
    def __init__(self, enabled: _Optional[bool] = ..., smb_folder: _Optional[str] = ..., local_path: _Optional[str] = ..., process_names: _Optional[_Iterable[str]] = ..., revision: _Optional[int] = ...) -> None: ...

class WidgetNotification(_message.Message):
    __slots__ = ("id", "revision", "audience_clients", "audience_guests", "duration_seconds", "text", "qr_png")
    ID_FIELD_NUMBER: _ClassVar[int]
    REVISION_FIELD_NUMBER: _ClassVar[int]
    AUDIENCE_CLIENTS_FIELD_NUMBER: _ClassVar[int]
    AUDIENCE_GUESTS_FIELD_NUMBER: _ClassVar[int]
    DURATION_SECONDS_FIELD_NUMBER: _ClassVar[int]
    TEXT_FIELD_NUMBER: _ClassVar[int]
    QR_PNG_FIELD_NUMBER: _ClassVar[int]
    id: str
    revision: int
    audience_clients: bool
    audience_guests: bool
    duration_seconds: int
    text: str
    qr_png: bytes
    def __init__(self, id: _Optional[str] = ..., revision: _Optional[int] = ..., audience_clients: _Optional[bool] = ..., audience_guests: _Optional[bool] = ..., duration_seconds: _Optional[int] = ..., text: _Optional[str] = ..., qr_png: _Optional[bytes] = ...) -> None: ...

class CustomGameProcess(_message.Message):
    __slots__ = ("game_key", "process_name", "active", "revision")
    GAME_KEY_FIELD_NUMBER: _ClassVar[int]
    PROCESS_NAME_FIELD_NUMBER: _ClassVar[int]
    ACTIVE_FIELD_NUMBER: _ClassVar[int]
    REVISION_FIELD_NUMBER: _ClassVar[int]
    game_key: str
    process_name: str
    active: bool
    revision: int
    def __init__(self, game_key: _Optional[str] = ..., process_name: _Optional[str] = ..., active: _Optional[bool] = ..., revision: _Optional[int] = ...) -> None: ...

class WindowsRestrictions(_message.Message):
    __slots__ = ("version", "lock_wallpaper", "lock_theme", "read_only_desktop", "restore_shortcut_layout", "block_chrome_downloads", "clean_chrome_profile")
    VERSION_FIELD_NUMBER: _ClassVar[int]
    LOCK_WALLPAPER_FIELD_NUMBER: _ClassVar[int]
    LOCK_THEME_FIELD_NUMBER: _ClassVar[int]
    READ_ONLY_DESKTOP_FIELD_NUMBER: _ClassVar[int]
    RESTORE_SHORTCUT_LAYOUT_FIELD_NUMBER: _ClassVar[int]
    BLOCK_CHROME_DOWNLOADS_FIELD_NUMBER: _ClassVar[int]
    CLEAN_CHROME_PROFILE_FIELD_NUMBER: _ClassVar[int]
    version: str
    lock_wallpaper: bool
    lock_theme: bool
    read_only_desktop: bool
    restore_shortcut_layout: bool
    block_chrome_downloads: bool
    clean_chrome_profile: bool
    def __init__(self, version: _Optional[str] = ..., lock_wallpaper: _Optional[bool] = ..., lock_theme: _Optional[bool] = ..., read_only_desktop: _Optional[bool] = ..., restore_shortcut_layout: _Optional[bool] = ..., block_chrome_downloads: _Optional[bool] = ..., clean_chrome_profile: _Optional[bool] = ...) -> None: ...

class DeviceMaintenanceLiftRequest(_message.Message):
    __slots__ = ("device_id",)
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    def __init__(self, device_id: _Optional[str] = ...) -> None: ...

class DeviceMaintenanceLiftResponse(_message.Message):
    __slots__ = ("expires_at",)
    EXPIRES_AT_FIELD_NUMBER: _ClassVar[int]
    expires_at: _timestamp_pb2.Timestamp
    def __init__(self, expires_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class DeviceMaintenanceRestoreRequest(_message.Message):
    __slots__ = ("device_id", "restored")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    RESTORED_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    restored: bool
    def __init__(self, device_id: _Optional[str] = ..., restored: _Optional[bool] = ...) -> None: ...

class WindowsRestrictionsReport(_message.Message):
    __slots__ = ("applied_version", "failed_version", "failed_reason")
    APPLIED_VERSION_FIELD_NUMBER: _ClassVar[int]
    FAILED_VERSION_FIELD_NUMBER: _ClassVar[int]
    FAILED_REASON_FIELD_NUMBER: _ClassVar[int]
    applied_version: str
    failed_version: str
    failed_reason: str
    def __init__(self, applied_version: _Optional[str] = ..., failed_version: _Optional[str] = ..., failed_reason: _Optional[str] = ...) -> None: ...

class DeviceWallpaperState(_message.Message):
    __slots__ = ("assigned", "unassigned")
    ASSIGNED_FIELD_NUMBER: _ClassVar[int]
    UNASSIGNED_FIELD_NUMBER: _ClassVar[int]
    assigned: DeviceWallpaper
    unassigned: _empty_pb2.Empty
    def __init__(self, assigned: _Optional[_Union[DeviceWallpaper, _Mapping]] = ..., unassigned: _Optional[_Union[_empty_pb2.Empty, _Mapping]] = ...) -> None: ...

class DeviceWallpaper(_message.Message):
    __slots__ = ("id", "sha256")
    ID_FIELD_NUMBER: _ClassVar[int]
    SHA256_FIELD_NUMBER: _ClassVar[int]
    id: str
    sha256: str
    def __init__(self, id: _Optional[str] = ..., sha256: _Optional[str] = ...) -> None: ...

class DeviceWallpaperRequest(_message.Message):
    __slots__ = ("device_id", "wallpaper_id")
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    WALLPAPER_ID_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    wallpaper_id: str
    def __init__(self, device_id: _Optional[str] = ..., wallpaper_id: _Optional[str] = ...) -> None: ...

class DeviceWallpaperResponse(_message.Message):
    __slots__ = ("media_type", "content")
    MEDIA_TYPE_FIELD_NUMBER: _ClassVar[int]
    CONTENT_FIELD_NUMBER: _ClassVar[int]
    media_type: str
    content: bytes
    def __init__(self, media_type: _Optional[str] = ..., content: _Optional[bytes] = ...) -> None: ...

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
    def __init__(self, id: _Optional[str] = ..., threshold_minutes: _Optional[int] = ..., message: _Optional[str] = ..., play_sound: _Optional[bool] = ..., sound: _Optional[str] = ..., custom_sound_path: _Optional[str] = ..., show_system_notification: _Optional[bool] = ...) -> None: ...

class DeviceCommandWatchRequest(_message.Message):
    __slots__ = ("device_id",)
    DEVICE_ID_FIELD_NUMBER: _ClassVar[int]
    device_id: str
    def __init__(self, device_id: _Optional[str] = ...) -> None: ...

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
    def __init__(self, command_id: _Optional[str] = ..., device_id: _Optional[str] = ..., success: _Optional[bool] = ..., message: _Optional[str] = ...) -> None: ...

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
    def __init__(self, id: _Optional[str] = ..., command_type: _Optional[str] = ..., payload_json: _Optional[str] = ..., idempotency_key: _Optional[str] = ..., status: _Optional[str] = ..., acknowledgement_message: _Optional[str] = ..., expires_at: _Optional[str] = ...) -> None: ...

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
    def __init__(self, deployment_mode: _Optional[str] = ..., shell_enabled: _Optional[bool] = ..., user_self_login_enabled: _Optional[bool] = ..., lock_after_session: _Optional[bool] = ..., restart_after_session: _Optional[bool] = ..., hidden_drives: _Optional[_Iterable[str]] = ..., block_external_storage: _Optional[bool] = ..., disable_start_menu: _Optional[bool] = ..., disable_desktop_switching: _Optional[bool] = ..., blocked_window_rules: _Optional[_Iterable[str]] = ..., allowed_application_ids: _Optional[_Iterable[str]] = ..., version: _Optional[int] = ...) -> None: ...
