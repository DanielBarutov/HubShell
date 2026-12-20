"""Проверка фактических стадий Alloy на Linux: python3 check_pipeline.py /path/to/alloy."""

import json
import re
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


def test_club_bundle_matches_pc9():
    """Проверяет восемь конфигов: свои пять меток, общие правила PC9, прежний адрес и MDM по выбору."""
    directory = Path(__file__).parent
    expected_hosts = {f"pc{number}.alloy": f"PC{number}" for number in (1, 2, 3, 4, 6, 7, 8, 9)}
    actual_files = {path.name for path in directory.glob("*.alloy")}
    assert actual_files == expected_hosts.keys(), (
        f"Не хватает: {sorted(expected_hosts.keys() - actual_files)}; "
        f"лишние: {sorted(actual_files - expected_hosts.keys())}"
    )
    reference = (directory / "pc9.alloy").read_text(encoding="utf-8")
    assert re.findall(r'^\s*url\s*=\s*"([^"]+)"', reference, re.M) == [
        "http://192.168.0.21:8443/loki/api/v1/push"
    ], "Изменился адрес коллектора PC9"
    assert "Microsoft-Windows-DeviceManagement-Enterprise-Diagnostics-Provider/" not in reference, (
        "Канал MDM не должен входить в основной конфиг PC9"
    )
    host_label = re.compile(r'(\bhost\s*=\s*)"([^"]*)"')
    for filename, host in expected_hosts.items():
        config = (directory / filename).read_text(encoding="utf-8")
        labels = [value for _, value in host_label.findall(config)]
        assert labels == [host] * 5, f"{filename}: метки host {labels!r}, ожидались пять {host}"
        normalized = host_label.sub(r'\1"PC9"', config)
        assert normalized == reference, f"{filename}: отличается от PC9 не только метками host"


def check(alloy, pipeline, streams, expected, *, input_time_ns=None):
    """Запускает конфигурацию из репозитория, меняя только вход и выход."""
    if input_time_ns is None:
        input_time_ns = time.time_ns()
    config = Path(__file__).with_name("pc9.alloy").read_text(encoding="utf-8")
    block = re.search(rf'^loki\.process "{pipeline}" \{{\n.*?^\}}', config, re.M | re.S)[0]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        with socket.socket() as listener, socket.socket() as admin:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            admin.bind(("127.0.0.1", 0))
            admin_port = admin.getsockname()[1]
        # shortcut: порты между bind и запуском не заняты; пересмотреть при параллельных прогонах.
        path = root / "test.alloy"
        path.write_text(
            block.replace("loki.write.pc9.receiver", "loki.echo.result.receiver")
            + f"""
logging {{
  format = "json"
}}
loki.echo "result" {{}}
loki.source.api "fixture" {{
  use_incoming_timestamp = true
  http {{
    listen_address = "127.0.0.1"
    listen_port = {port}
  }}
  grpc {{
    listen_address = "127.0.0.1"
  }}
  forward_to = [loki.process.{pipeline}.receiver]
}}
""",
            encoding="utf-8",
        )
        base = f"http://127.0.0.1:{port}"
        output = root / "alloy.log"
        with (
            output.open("w") as log,
            subprocess.Popen(
                [
                    alloy,
                    "run",
                    "--disable-reporting",
                    f"--server.http.listen-addr=127.0.0.1:{admin_port}",
                    f"--storage.path={root}",
                    str(path),
                ],
                stderr=log,
            ) as process,
        ):
            try:
                deadline = time.monotonic() + 10
                while True:
                    try:
                        with urlopen(f"{base}/ready", timeout=1):
                            break
                    except URLError:
                        if process.poll() is not None or time.monotonic() >= deadline:
                            raise
                        time.sleep(0.05)
                data = {
                    "streams": [
                        {
                            "stream": labels,
                            "values": [[str(input_time_ns), line] for line in lines],
                        }
                        for labels, lines in streams
                    ]
                }
                request = Request(
                    f"{base}/loki/api/v1/push",
                    json.dumps(data).encode(),
                    {
                        "Content-Type": "application/json",
                    },
                )
                with urlopen(request, timeout=1):
                    pass
                while time.monotonic() < deadline:
                    actual = output.read_text(encoding="utf-8")
                    if actual.count('"msg":"received log entry"') >= len(expected):
                        break
                    time.sleep(0.05)
            finally:
                process.terminate()
                process.wait(timeout=10)
        actual = [
            event
            for line in output.read_text(encoding="utf-8").splitlines()
            if (event := json.loads(line)).get("msg") == "received log entry"
        ]
        assert sorted(event["entry"] for event in actual) == sorted(expected), actual
        return actual


def test_events(alloy):
    """Передаёт код ошибки SCM и результат GP, но не имя неизвестной службы, SID и сырой XML."""
    scm = {
        "source": "Service Control Manager",
        "event_id": 7023,
        "level": 2,
        "eventRecordID": 42,
        "event_data": '\n<Data Name="param1">HubShell.Watchdog</Data>'
        '\n<Data Name="param2">%%5</Data>'
        "<Binary>SECRET</Binary>",
        "message": "SECRET",
        "security": {"userName": "SECRET", "userId": "S-1-5-21-99"},
    }
    gp = {
        "source": "Microsoft-Windows-GroupPolicy",
        "event_id": 7016,
        "level": 2,
        "eventRecordID": 43,
        "event_data": '<Data Name="CSEExtensionName">SECRET</Data>'
        '<Data Name="ErrorCode">2147942405</Data>'
        '<Data Name="DCName">SECRET</Data>',
    }
    check(
        alloy,
        "pc9_events",
        [
            (
                {"job": "windows-event", "channel": "System"},
                [
                    json.dumps(scm),
                    json.dumps(
                        dict(
                            scm,
                            eventRecordID=44,
                            event_data=(
                                '<Data Name="param1">SECRET</Data><Data Name="param2">SECRET</Data>'
                            ),
                        )
                    ),
                    json.dumps(dict(scm, eventRecordID=45, event_id=7000)),
                    json.dumps(dict(scm, eventRecordID="SECRET")),
                    "malformed SECRET",
                    json.dumps(dict(scm, eventRecordID=46, source="SECRET")),
                ],
            ),
            (
                {"job": "windows-event", "channel": "Microsoft-Windows-GroupPolicy/Operational"},
                [
                    json.dumps(gp),
                    json.dumps(
                        dict(
                            gp, eventRecordID=47, event_data='<Data Name="ErrorCode">SECRET</Data>'
                        )
                    ),
                ],
            ),
        ],
        [
            "source=Service Control Manager event_id=7023 level=2 record_id=42"
            ' service="HubShell.Watchdog" win32_code=5',
            "source=Microsoft-Windows-GroupPolicy event_id=7016 level=2 record_id=43"
            " error_code=2147942405",
            "source=Service Control Manager event_id=7023 level=2 record_id=44",
            "source=Service Control Manager event_id=7000 level=2 record_id=45",
            "source=other event_id=7023 level=2 record_id=46",
            "source=Microsoft-Windows-GroupPolicy event_id=7016 level=2 record_id=47",
        ],
    )


def test_files(alloy):
    """Передаёт только целиком распознанную диагностику обоев и оставляет старые исходы."""
    prefix = "2026-12-15T12:00:00.0000000+00:00 level=INFO category=wallpaper thread=4 "
    diagnostic = (
        "outcome=desktop_failed stage=desktop_apply exception=COMException hresult=0x80070005"
    )
    check(
        alloy,
        "pc9_files",
        [
            (
                {"job": "hubshell-client"},
                [
                    prefix + diagnostic + "\r",
                    prefix + diagnostic + " token=SECRET",
                    prefix + "outcome=desktop_failed stage=desktop_apply exception=SECRET",
                    prefix + "outcome=applied",
                ],
            )
        ],
        ["category=wallpaper " + diagnostic, "category=wallpaper outcome=applied"],
    )


def test_restrictions(alloy):
    """Передаёт исход применения и код ошибки, не выпуская сырой текст и неизвестные значения."""
    header = "2026-12-18T12:00:00+00:00 level=INFO category=windows-restrictions thread=4 "
    version = "2e77fe85-8fd1-4a2a-a994-50c78843a387"
    applied = f"outcome=applied operation=reconcile stage=complete version={version}"
    failed = (
        f"outcome=failed operation=reconcile stage=public_desktop_acl version={version}"
        ' reason=access_denied hresult=0x80070005 win32=5 path="C:/Users/Public/Desktop"'
    )
    setting_failed = (
        f"outcome=failed operation=reconcile stage=wallpaper_policy setting=no_changing_wallpaper "
        f"version={version} reason=access_denied hresult=0x80070005 win32=5"
    )
    applied_settings = (
        f"outcome=applied operation=reconcile stage=complete "
        f"settings=desktop_acl,no_changing_wallpaper version={version}"
    )
    check(
        alloy,
        "pc9_files",
        [
            (
                {"job": "hubshell-client", "host": "PC9"},
                [
                    header + failed + r" token=SECRET path=C:\Users\Player",
                    header + failed.replace("access_denied", "SECRET"),
                    header + failed.replace(version, "PLAYER"),
                    header + failed.replace("C:/Users/Public/Desktop", "//server/private"),
                    "category=windows-restrictions " + failed + " token=SECRET",
                    header.replace("INFO", "ERROR") + "local policy reconciliation message=SECRET",
                    header + setting_failed.replace("no_changing_wallpaper", "SECRET"),
                    header + applied_settings.replace("settings=desktop_acl,no_changing_wallpaper", "settings=SECRET"),
                    header + applied_settings.replace(
                        "settings=desktop_acl,no_changing_wallpaper", "settings=none,SECRET"
                    ),
                    header + failed,
                    header + applied,
                    header + setting_failed,
                    header + applied_settings,
                ],
            ),
        ],
        [
            f"category=windows-restrictions {line}"
            for line in (failed, applied, setting_failed, applied_settings)
        ],
    )


def test_client_diagnostics(alloy):
    """Передаёт цепочку и место сбоя без сообщений исключений и произвольных полей."""
    header = "2026-12-18T12:00:00.1234567+00:00 level=ERROR category=client-diagnostic thread=4 "
    diagnostic = (
        "area=auth caller=LoginV2Async errors=RpcException:0x80131500,IOException:0x80131620"
        " rpc=14 frames=LoginHandler.Send,MainViewModel.LoginV2Async"
    )
    actual = check(
        alloy,
        "pc9_files",
        [
            (
                {"job": "hubshell-client", "host": "PC9"},
                [
                    header + diagnostic + ' detail="Authorization: Bearer SECRET"',
                    header + diagnostic.replace("rpc=14", "rpc=999"),
                    header + diagnostic.replace("area=auth", "area=unknown"),
                    "category=client-diagnostic " + diagnostic + " Cookie=SECRET",
                    header.replace("client-diagnostic", "auth") + "login failed message=SECRET",
                    header + diagnostic,
                ],
            ),
        ],
        ["category=client-diagnostic " + diagnostic],
    )
    assert datetime.fromisoformat(actual[0]["entry_timestamp"]) == datetime(
        2026, 12, 18, 12, 0, 0, 123456, tzinfo=timezone.utc
    ), actual


def test_only_valid_diagnostic_timestamp_replaces_input_time(alloy):
    """Heartbeat и startup сохраняют время приёма; диагностика берёт время строки только при валидной дате."""
    received = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
    old = "2000-01-02T03:04:05.123456+03:00"
    diagnostic = "area=auth caller=Login errors=IOException:0x80131620"
    invalid_date_diagnostic = diagnostic.replace("caller=Login", "caller=RetryLogin")
    expected_times = {
        "category=heartbeat level=WARN": received,
        "level=INFO event=Avalonia Windows startup": received,
        f"category=client-diagnostic {diagnostic}": datetime.fromisoformat(old),
        f"category=client-diagnostic {invalid_date_diagnostic}": received,
    }
    actual = check(
        alloy,
        "pc9_files",
        [
            (
                {"job": "hubshell-client", "host": "PC9"},
                [
                    f"{old} level=WARN category=heartbeat thread=4 reconnecting",
                    f"{old} level=ERROR category=client-diagnostic thread=4 {diagnostic}",
                    f"2000-13-02T00:00:00Z level=ERROR category=client-diagnostic thread=4 "
                    f"{invalid_date_diagnostic}",
                ],
            ),
            (
                {"job": "hubshell-startup", "host": "PC9"},
                [f"{old} [INFO] Avalonia Windows startup: test"],
            ),
        ],
        expected_times,
        input_time_ns=int(received.timestamp()) * 1_000_000_000,
    )
    assert {
        event["entry"]: datetime.fromisoformat(event["entry_timestamp"]) for event in actual
    } == expected_times, actual


def test_update_results(alloy):
    """Пропускает итог Watchdog, но отбрасывает неизвестную причину и лишние данные."""
    event = {"source": "HubShell.Watchdog", "event_id": 3801, "level": 3, "eventRecordID": 1}
    line = (
        "update_result attempt_id=7b262c900b18409a91f4b39b6aa2baca watchdog=commit-116d8e1 "
        "old=unknown target=commit-56ee8e5 source=startup stage=readiness result=rolled_back "
        "reason=gui_exited elapsed_ms=1200 exit_code=-1"
    )
    updated_service = line.replace(
        "stage=readiness result=rolled_back reason=gui_exited elapsed_ms=1200 exit_code=-1",
        "stage=completed result=updated reason=service_ready elapsed_ms=1200",
    )
    updated_client = line.replace(
        "stage=readiness result=rolled_back reason=gui_exited elapsed_ms=1200 exit_code=-1",
        "stage=completed result=updated reason=client_ready elapsed_ms=1200",
    )
    rejected = [
        f"<Data>{line} token=SECRET</Data>",
        f"<Data>{line}</Data><Data>player</Data>",
        f"<Data>{line.replace('gui_exited', 'OTHER')}</Data>",
        f"<Data>{line.replace('commit-56ee8e5', 'SECRET')}</Data>",
        f"<Data>{updated_client.replace('client_ready', 'SECRET')}</Data>",
    ]
    check(
        alloy,
        "pc9_events",
        [
            (
                {"job": "windows-event", "channel": "Application", "host": "PC9"},
                [
                    *(json.dumps(dict(event, event_data=data)) for data in rejected),
                    json.dumps(dict(event, event_data=f"<Data>{line}</Data>", source="Unknown")),
                    json.dumps(
                        dict(event, event_data=f"\n<Data>{line}</Data>\n",
                             message=r"token=SECRET C:\Users\Player data=player")
                    ),
                    json.dumps(dict(event, event_data=f"<Data>{updated_service}</Data>")),
                    json.dumps(dict(event, event_data=f"<Data>{updated_client}</Data>")),
                ],
            ),
        ],
        ["source=other event_id=3801 level=3 record_id=1", line, updated_service, updated_client],
    )


if __name__ == "__main__":
    test_club_bundle_matches_pc9()
    test_events(sys.argv[1])
    test_files(sys.argv[1])
    test_restrictions(sys.argv[1])
    test_client_diagnostics(sys.argv[1])
    test_only_valid_diagnostic_timestamp_replaces_input_time(sys.argv[1])
    test_update_results(sys.argv[1])
