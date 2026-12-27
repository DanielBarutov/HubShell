from unittest.mock import Mock

import grpc
import pytest
from pydantic import ValidationError

from gameclub_backend.config import Settings
from gameclub_backend.presentation.grpc import server as grpc_server_module
from gameclub_backend.presentation.grpc.server import create_server, grpc_server_options

pytestmark = pytest.mark.api


def test_grpc_server_options_empty_when_rotation_disabled() -> None:
    assert grpc_server_options(Settings()) == []
    assert grpc_server_options(Settings(grpc_max_connection_age_ms=0)) == []


@pytest.mark.parametrize(
    ("age_ms", "expected_grace_ms"),
    [(5_000, 5_000), (300_000, 60_000), (86_400_000, 60_000)],
)
def test_grpc_server_options_sets_age_and_caps_grace(age_ms: int, expected_grace_ms: int) -> None:
    assert grpc_server_options(Settings(grpc_max_connection_age_ms=age_ms)) == [
        ("grpc.max_connection_age_ms", age_ms),
        ("grpc.max_connection_age_grace_ms", expected_grace_ms),
    ]


@pytest.mark.parametrize("age_ms", [-1, 86_400_001])
def test_settings_rejects_out_of_range_connection_age(age_ms: int) -> None:
    with pytest.raises(ValidationError):
        Settings(grpc_max_connection_age_ms=age_ms)


def test_settings_reads_connection_age_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GAMECLUB_GRPC_MAX_CONNECTION_AGE_MS", "120000")
    assert Settings().grpc_max_connection_age_ms == 120_000


def test_create_server_passes_options_to_grpc_aio_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    class FakeServer:
        def add_insecure_port(self, address: str) -> int:
            captured["address"] = address
            return 1

    def fake_aio_server(**kwargs: object) -> FakeServer:
        captured["options"] = kwargs["options"]
        return FakeServer()

    registrars = (
        (grpc_server_module.system_pb2_grpc, "add_SystemServiceServicer_to_server"),
        (grpc_server_module.clients_pb2_grpc, "add_ClientPortalServiceServicer_to_server"),
        (
            grpc_server_module.offline_session_service_pb2_grpc,
            "add_OfflineSessionServiceServicer_to_server",
        ),
        (
            grpc_server_module.device_control_service_pb2_grpc,
            "add_DeviceControlServiceServicer_to_server",
        ),
    )
    monkeypatch.setattr(grpc.aio, "server", fake_aio_server)
    monkeypatch.setattr(grpc_server_module, "create_tracer_provider", lambda *args: None)
    monkeypatch.setattr(grpc_server_module, "GrpcAuditInterceptor", lambda *args: None)
    for service in (
        "ClientPortalGrpcService",
        "OfflineSessionGrpcService",
        "DeviceControlGrpcService",
    ):
        monkeypatch.setattr(grpc_server_module, service, lambda *args: None)
    for module, name in registrars:
        monkeypatch.setattr(module, name, lambda *args: None)

    settings = Settings(grpc_max_connection_age_ms=300_000)
    server = create_server(settings, services=Mock())
    assert server is not None
    assert captured["options"] == grpc_server_options(settings)
