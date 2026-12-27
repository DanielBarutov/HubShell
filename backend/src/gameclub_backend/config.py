import functools
from typing import Annotated

from pydantic import (
    Field,
    SecretStr,
    StrictInt,
    TypeAdapter,
    ValidationError,
    ValidationInfo,
    field_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_BOT_SERVICE_TOKENS = TypeAdapter(dict[str, SecretStr])


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="GAMECLUB_",
        env_file=".env",
        env_ignore_empty=True,
        extra="ignore",
    )

    environment: str = "dev"
    client_release_root: str | None = None
    client_release_public_key: str | None = None
    server_release_id: str | None = None
    postgres_dsn: str | None = None
    redis_url: str | None = None
    http_host: str = "127.0.0.1"
    http_port: int = 8100
    grpc_host: str = "127.0.0.1"
    grpc_port: int = 51051
    grpc_max_connection_age_ms: int = Field(default=0, ge=0, le=86_400_000)
    grpc_tls_cert_file: str | None = None
    grpc_tls_key_file: str | None = None
    grpc_tls_client_ca_file: str | None = None
    grpc_tls_require_client_certificate: bool = False
    jwt_secret: str | None = None
    jwt_issuer: str = "gameclub-backend"
    jwt_audience: str = "gameclub-clients"
    jwt_access_ttl_seconds: int = 900
    jwt_refresh_ttl_seconds: int = 7_776_000
    dev_operator_username: str | None = None
    dev_operator_password: str | None = None
    device_bootstrap_token: str | None = None
    bot_occupancy_tokens: Annotated[dict[str, SecretStr], NoDecode] = Field(default_factory=dict)
    bot_auth_tokens: Annotated[dict[str, SecretStr], NoDecode] = Field(default_factory=dict)
    bot_auth_jwt_secret: SecretStr | None = None
    bot_max_staff_token: SecretStr | None = None
    bot_max_staff_chat_id: int | None = None
    bot_max_staff_user_ids: frozenset[StrictInt] = Field(default_factory=frozenset)
    workstation_command_ttl_seconds: int = 120
    workstation_stale_after_seconds: int = 45
    workstation_offline_after_seconds: int = 120
    login_grant_minutes: int = Field(default=1, ge=0, le=4_294_967_295)
    reservation_grace_period_minutes: int = 15
    reservation_sweep_interval_seconds: int = 60
    billing_reconciliation_interval_seconds: int = 60
    kafka_bootstrap_servers: str | None = None
    pyroscope_server_address: str | None = None
    pyroscope_application_name: str = "gameclub-backend-http"
    pyroscope_sample_rate: int = 100
    v2_snapshot_signing_key_id: str | None = None
    v2_snapshot_signing_private_key_b64: str | None = None
    v2_snapshot_policy_version: str = "v2-local-ledger-1"
    v2_observability_enabled: bool = False
    v2_metrics_port: int = 9108
    v2_client_facts_metrics_port: int = 9109
    v2_confirmed_analytics_metrics_port: int = 9110
    server_metrics_port: int = 9111
    otel_exporter_otlp_endpoint: str | None = None

    @field_validator("bot_occupancy_tokens", "bot_auth_tokens", mode="plain")
    @classmethod
    def _parse_bot_tokens(cls, value: object, info: ValidationInfo) -> dict[str, SecretStr]:
        try:
            if isinstance(value, str):
                return _BOT_SERVICE_TOKENS.validate_json(value, strict=True)
            return _BOT_SERVICE_TOKENS.validate_python(value, strict=True)
        except ValidationError:
            pass
        # ValueError would be wrapped by Pydantic with the original input attached.
        raise RuntimeError(
            f"GAMECLUB_{info.field_name.upper()} must be a JSON object of string tokens"
        )


@functools.lru_cache
def get_settings() -> Settings:
    return Settings()
