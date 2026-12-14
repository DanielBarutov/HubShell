import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"


@pytest.mark.contract
@pytest.mark.parametrize(
    "module",
    [
        "gameclub.v2.device_control_service_pb2",
        "gameclub.v2.device_control_service_pb2_grpc",
        "gameclub.v2.events_pb2",
        "gameclub.v2.events_pb2_grpc",
        "gameclub.v2.offline_session_service_pb2",
        "gameclub.v2.offline_session_service_pb2_grpc",
        "gameclub.v2.offline_session_snapshot_pb2",
        "gameclub.v2.offline_session_snapshot_pb2_grpc",
        "gameclub_backend.presentation.http.app",
    ],
)
def test_v2_bindings_and_http_app_import_without_preload(module: str, tmp_path: Path) -> None:
    """Модуль V2 или HTTP-приложение импортируется первым в чистом процессе без предзагрузки."""
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import importlib, sys; sys.path.insert(0, sys.argv[1]); "
            "importlib.import_module(sys.argv[2])",
            str(SRC),
            module,
        ],
        cwd=tmp_path,
        env={},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, f"{module}:\n{result.stderr}"
