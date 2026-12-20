"""Проверка фактических стадий Alloy на Linux: python3 check_pipeline.py /path/to/alloy."""

import functools
import http.server
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


def test_hubshell_module_bundle():
    """Проверяет модуль, локальную обёртку, MDM-пример и отсутствие per-PC копий."""
    directory = Path(__file__).parent
    alloy_files = {path.name for path in directory.glob("*.alloy")}
    assert alloy_files == {"hubshell.alloy"}, (
        f"Остались per-PC копии: {sorted(alloy_files - {'hubshell.alloy'})}"
    )
    assert not list(directory.glob("pc*.alloy"))
    assert not (directory / "vip3.alloy").exists()

    module = (directory / "hubshell.alloy").read_text(encoding="utf-8")
    assert module.startswith('declare "hubshell" {')
    assert set(re.findall(r'^\s*argument\s+"([^"]+)"', module, re.M)) == {
        "host", "client_log_path", "startup_log_path",
    }
    assert len(re.findall(r'^\s*argument\s+"[^"]+"\s*\{\s*\}\s*$', module, re.M)) == 3
    assert module.count("argument.host.value") == 5
    assert re.findall(r'__path__\s*=\s*argument\.([a-z_]+)\.value', module) == [
        "client_log_path",
        "startup_log_path",
    ]
    assert '"PC9"' not in module
    assert re.findall(r'^\s*url\s*=\s*"([^"]+)"', module, re.M) == [
        "http://192.168.0.21:8443/loki/api/v1/push"
    ], "Изменился адрес коллектора"
    assert "Microsoft-Windows-DeviceManagement-Enterprise-Diagnostics-Provider/" not in module, (
        "Канал MDM не должен входить в основной модуль"
    )
    assert re.search(
        r'export\s+"events_input"\s*\{\s*value\s*=\s*loki\.process\.pc9_events\.receiver\s*\}',
        module,
        re.S,
    ), "Модуль должен экспортировать вход событий"

    wrapper = (directory / "config.alloy.example").read_text(encoding="utf-8")
    assert re.search(r'import\.http\s+"hubshell"\s*\{', wrapper)
    assert re.search(r'^\s*url\s*=\s*"http://192\.168\.0\.21:8443/alloy/hubshell\.alloy"', wrapper, re.M)
    assert re.search(r'^\s*poll_frequency\s*=\s*"5m"', wrapper, re.M)
    assert re.search(r'hubshell\.hubshell\s+"default"\s*\{', wrapper)
    assert re.search(r'^\s*host\s*=\s*sys\.env\("COMPUTERNAME"\)', wrapper, re.M)
    assert re.search(
        r'^\s*client_log_path\s*=\s*sys\.env\("HUBSHELL_ALLOY_CLIENT_LOG_PATH"\)', wrapper, re.M
    )
    assert re.search(
        r'^\s*startup_log_path\s*=\s*sys\.env\("HUBSHELL_ALLOY_STARTUP_LOG_PATH"\)', wrapper, re.M
    )

    mdm = (directory / "pc9-mdm.alloy.example").read_text(encoding="utf-8")
    assert re.search(r'forward_to\s*=\s*\[hubshell\.hubshell\.default\.events_input\]', mdm)
    assert 'sys.env("COMPUTERNAME")' in mdm
    assert "loki.process.pc9_events.receiver" not in mdm
    assert '"PC9"' not in mdm


def module_body():
    """Возвращает тело declare "hubshell" без внешней обёртки и отступа."""
    config = Path(__file__).with_name("hubshell.alloy").read_text(encoding="utf-8")
    match = re.fullmatch(r'declare "hubshell" \{\n(.*)\n\}\n?', config, re.S)
    assert match, 'hubshell.alloy должен состоять из одного declare "hubshell"'
    body = match[1]
    assert all(line.startswith("  ") or not line for line in body.splitlines())
    body = "\n".join(line[2:] if line.startswith("  ") else line for line in body.splitlines())
    # argument/export допустимы только внутри модуля и в стенде не нужны.
    body = re.sub(r'^argument\s+"[^"]+"\s*\{\s*\}\n', "", body, flags=re.M)
    return re.sub(
        r'\nexport\s+"events_input"\s*\{\s*value\s*=\s*loki\.process\.pc9_events\.receiver\s*\}\n',
        "\n",
        body,
        flags=re.S,
    )


def test_validate_wrapper(alloy):
    """alloy validate принимает модуль и локальную обёртку с import.http."""
    directory = Path(__file__).parent
    result = subprocess.run(
        [alloy, "validate", str(directory / "hubshell.alloy")],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

    handler = functools.partial(QuietHandler, directory=str(directory))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        with tempfile.TemporaryDirectory() as root:
            wrapper = Path(root) / "config.alloy"
            wrapper.write_text(
                f"""import.http "hubshell" {{
  url            = "http://127.0.0.1:{port}/hubshell.alloy"
  poll_frequency = "5m"
}}

hubshell.hubshell "default" {{
  host             = "PC9"
  client_log_path  = "C:/Users/Client/AppData/Local/HubShell/logs/client.log"
  startup_log_path = "C:/Users/Client/AppData/Local/GameClub/startup.log"
}}
""",
                encoding="utf-8",
            )
            result = subprocess.run(
                [alloy, "validate", str(wrapper)],
                capture_output=True,
                text=True,
            )
            assert result.returncode == 0, result.stdout + result.stderr
    finally:
        server.shutdown()
        server.server_close()


def fixture_config(pipeline, *, file_source=False):
    config = (
        module_body()
        .replace("argument.host.value", '"PC9"')
        .replace("argument.client_log_path.value", 'sys.env("HUBSHELL_ALLOY_CLIENT_LOG_PATH")')
        .replace("argument.startup_log_path.value", 'sys.env("HUBSHELL_ALLOY_STARTUP_LOG_PATH")')
    )
    block = config.split('loki.source.file "pc9"', 1)[0]
    if file_source:
        block += re.search(r'^loki\.source\.file "pc9" \{\n.*?^\}', config, re.M | re.S)[0]
    block += "\n" + re.search(rf'^loki\.process "{pipeline}" \{{\n.*?^\}}', config, re.M | re.S)[0]
    return block.replace("loki.write.pc9.receiver", "loki.echo.result.receiver") + """
logging {
  format = "json"
}
loki.echo "result" {}
"""


def local_port():
    # shortcut: порт между bind и запуском не занят; пересмотреть при параллельных прогонах.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


@contextmanager
def run_alloy(alloy, path, output, *, env=None):
    admin_port = local_port()
    with (
        output.open("w") as log,
        subprocess.Popen(
            [
                alloy,
                "run",
                "--disable-reporting",
                f"--server.http.listen-addr=127.0.0.1:{admin_port}",
                f"--storage.path={path.parent / 'storage'}",
                str(path),
            ],
            env=env,
            stderr=log,
        ) as process,
    ):
        try:
            yield process, f"http://127.0.0.1:{admin_port}"
        finally:
            process.terminate()
            process.wait(timeout=10)


def wait_for(process, output, condition, *, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and process.poll() is None:
        if condition():
            return
        time.sleep(0.05)
    raise AssertionError(output.read_text(encoding="utf-8"))


def echo_entries(output):
    return [
        event
        for line in output.read_text(encoding="utf-8").splitlines(keepends=True)
        if line.endswith("\n") and (event := json.loads(line)).get("msg") == "received log entry"
    ]


def is_ready(base):
    try:
        with urlopen(f"{base}/ready", timeout=1):
            return True
    except URLError:
        return False


def discarded_files(admin):
    with urlopen(f"{admin}/metrics", timeout=1) as response:
        metrics = response.read().decode()
    return sum(
        float(value)
        for value in re.findall(
            r'^loki_process_dropped_lines_total\{[^}]*reason="pc9_file_not_allowlisted"[^}]*\}'
            r'\s+(\S+)',
            metrics,
            re.M,
        )
    )


def check(alloy, pipeline, streams, expected, *, input_time_ns=None):
    """Проверяет фактические строки, метки и счётчик отбрасывания в конвейере."""
    if input_time_ns is None:
        input_time_ns = time.time_ns()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        port = local_port()
        path = root / "test.alloy"
        path.write_text(
            fixture_config(pipeline)
            + f"""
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
        with run_alloy(alloy, path, output) as (process, admin):
            wait_for(process, output, lambda: is_ready(base))
            data = {
                "streams": [
                    {
                        "stream": dict(labels, session_id="SECRET", win32="5"),
                        "values": [[str(input_time_ns), line] for line in lines],
                    }
                    for labels, lines in streams
                ]
            }
            request = Request(
                f"{base}/loki/api/v1/push",
                json.dumps(data).encode(),
                {"Content-Type": "application/json"},
            )
            with urlopen(request, timeout=1):
                pass
            wait_for(process, output, lambda: len(echo_entries(output)) >= len(expected))
            if pipeline == "pc9_files":
                drops = sum(len(lines) for _, lines in streams) - len(expected)
                wait_for(process, output, lambda: discarded_files(admin) >= drops)
                assert discarded_files(admin) == drops
        actual = echo_entries(output)
        assert sorted(event["entry"] for event in actual) == sorted(expected), actual
        permitted_labels = {
            "{" + ", ".join(f'{key}={json.dumps(labels[key])}' for key in sorted(labels)) + "}"
            for labels, _ in streams
        }
        assert all(event.get("labels") in permitted_labels for event in actual), actual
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
    retry = (
        f"outcome=retry operation=reconcile stage=complete version={version} "
        f"reason=pipe_not_ready hresult=0x80070005 attempts=1 elapsed_ms=350"
    )
    recovered = (
        f"outcome=recovered operation=reconcile stage=complete version={version} "
        f"reason=service_starting hresult=0x800700B7 attempts=3 elapsed_ms=2200"
    )
    timeout = (
        f"outcome=failed operation=reconcile stage=desktop_acl version={version} "
        f"reason=timeout hresult=0x800705B4 win32=1460 attempts=5 elapsed_ms=31000"
    )
    applied_attempts = (
        f"outcome=applied operation=reconcile stage=complete version={version} "
        f"attempts=1 elapsed_ms=12"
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
                    header + retry.replace("retry", "SECRET"),
                    header + retry.replace("pipe_not_ready", "SECRET"),
                    header + retry + " token=SECRET",
                    header + retry.replace("attempts=1 elapsed_ms=350", "attempts=1"),
                    header + retry.replace("attempts=1 elapsed_ms=350", "elapsed_ms=350 attempts=1"),
                    header + retry.replace("attempts=1", "attempts=SECRET"),
                    header + recovered.replace("recovered", "SECRET"),
                    header + recovered.replace("service_starting", "SECRET"),
                    header + recovered + " token=SECRET",
                    header + timeout.replace("timeout", "SECRET"),
                    header + timeout.replace("win32=1460", "win32=SECRET"),
                    header + timeout + " token=SECRET",
                    header + applied_attempts + " token=SECRET",
                    header + failed + " attempts=2 elapsed_ms=350",
                    header + applied,
                    header + setting_failed,
                    header + applied_settings,
                    header + retry,
                    header + recovered,
                    header + timeout,
                    header + applied_attempts,
                ],
            ),
        ],
        [
            f"category=windows-restrictions {line}"
            for line in (
                failed.split(' path="', 1)[0] + " attempts=2 elapsed_ms=350",
                applied,
                setting_failed,
                applied_settings,
                retry,
                recovered,
                timeout,
                applied_attempts,
            )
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
        ["category=client-diagnostic " + diagnostic, "category=auth level=ERROR"],
    )
    accepted = next(event for event in actual if event["entry"].startswith("category=client-diagnostic"))
    assert datetime.fromisoformat(accepted["entry_timestamp"]) == datetime(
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
    """Сохраняет итог, этапы и коды с идентификатором попытки, без хешей и повторных полей."""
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
        "old=unknown target=commit-56ee8e5", "old=v1.1.0 target=1.2.0-rc.2",
    ).replace(
        "stage=readiness result=rolled_back reason=gui_exited elapsed_ms=1200 exit_code=-1",
        "stage=completed result=updated reason=client_ready elapsed_ms=1200",
    )
    current = line.replace(
        "stage=readiness result=rolled_back reason=gui_exited elapsed_ms=1200 exit_code=-1",
        "stage=completed result=current reason=current elapsed_ms=1200",
    )
    detailed = line.replace(
        "source=startup stage=readiness result=rolled_back reason=gui_exited elapsed_ms=1200 exit_code=-1",
        "source=unknown stage=preflight result=unavailable reason=preflight_unavailable "
        "detail=http_status=503,error=IOException,hresult=0x80070005,exit_code=8,exit_code=9"
        " elapsed_ms=1200 exit_code=1",
    )
    preflight_failed = line.replace(
        "stage=readiness result=rolled_back reason=gui_exited elapsed_ms=1200 exit_code=-1",
        "stage=preflight result=deferred reason=service_update_pending detail=stage=replacing elapsed_ms=1200",
    )
    stage = line.replace(
        "update_result attempt_id=", "update_stage attempt_id=", 1
    ).replace(
        "source=startup stage=readiness result=rolled_back reason=gui_exited elapsed_ms=1200 exit_code=-1",
        "source=manual stage=download result=started reason=none "
        "detail=outbox=0,portal=0,transfer=0,minute=0,server_events=0 elapsed_ms=1200",
    )
    rejected = [
        f"<Data>{line} token=SECRET</Data>",
        f"<Data>{line}</Data><Data>player</Data>",
        f"<Data>{line.replace('gui_exited', 'OTHER')}</Data>",
        f"<Data>{line.replace('reason=gui_exited', 'reason=deferred')}</Data>",
        f"<Data>{line.replace('commit-56ee8e5', 'SECRET')}</Data>",
        f"<Data>{updated_client.replace('client_ready', 'SECRET')}</Data>",
        f"<Data>{line.replace('result=rolled_back', 'result=SECRET')}</Data>",
        f"<Data>{line.replace('stage=readiness', 'stage=SECRET')}</Data>",
        f"<Data>{line.replace('source=startup', 'source=SECRET')}</Data>",
        f"<Data>{line.replace('elapsed_ms=1200', 'elapsed_ms=1200 detail=late')}</Data>",
        f"<Data>{line.replace('exit_code=-1', 'exit_code=SECRET')}</Data>",
        f"<Data>{detailed.replace('http_status=503', 'token=SECRET')}</Data>",
        f"<Data>{detailed.replace('http_status=503', 'http_status=700')}</Data>",
        f"<Data>{detailed.replace('error=IOException', 'error=SECRET')}</Data>",
        f"<Data>{detailed.replace('hresult=0x80070005', 'hresult=SECRET')}</Data>",
        f"<Data>{detailed.replace('http_status=503', 'a' * 201)}</Data>",
        f"<Data>{preflight_failed.replace('stage=replacing', 'stage=SECRET')}</Data>",
    ]
    redact = lambda text: text.replace("commit-116d8e1", "unknown").replace("commit-56ee8e5", "unknown")
    check(
        alloy,
        "pc9_events",
        [
            (
                {"job": "windows-event", "channel": "Application", "host": "PC9"},
                [
                    *(json.dumps(dict(event, event_data=data, eventRecordID=i)) for i, data in enumerate(rejected, 10)),
                    json.dumps(dict(event, event_data=f"<Data>{line}</Data>", source="Unknown")),
                    json.dumps(
                        dict(event, event_data=f"\n<Data>{line}</Data>\n",
                             message=r"token=SECRET C:\Users\Player data=player")
                    ),
                    json.dumps(dict(event, event_data=f"<Data>{updated_service}</Data>")),
                    json.dumps(dict(event, event_data=f"<Data>{updated_client}</Data>")),
                    json.dumps(dict(event, event_data=f"<Data>{current}</Data>")),
                    json.dumps(dict(event, event_data=f"<Data>{detailed}</Data>")),
                    json.dumps(dict(event, event_data=f"<Data>{preflight_failed}</Data>")),
                    json.dumps(dict(event, event_data=f"<Data>{stage}</Data>")),
                ],
            ),
        ],
        [f"source=HubShell.Watchdog event_id=3801 level=3 record_id={i} body=filtered"
         for i in range(10, 10 + len(rejected))] + [
            "source=other event_id=3801 level=3 record_id=1",
            redact(line),
            redact(updated_service),
            redact(updated_client),
            redact(current),
            redact(detailed).replace(
                " detail=http_status=503,error=IOException,hresult=0x80070005,exit_code=8,exit_code=9"
                " elapsed_ms=1200 exit_code=1",
                " elapsed_ms=1200 exit_code=1 http_status=503 error=IOException hresult=0x80070005",
            ),
            redact(preflight_failed).replace(" detail=stage=replacing elapsed_ms=1200",
                                             " elapsed_ms=1200 journal_stage=replacing"),
            redact(stage).replace(" detail=outbox=0,portal=0,transfer=0,minute=0,server_events=0 elapsed_ms=1200",
                                  " elapsed_ms=1200 outbox=0 portal=0 transfer=0 minute=0 server_events=0"),
        ],
    )


def test_preflight_and_private_categories(alloy):
    """Предпроверка сохраняет только проверенные причины и коды, а личные категории — уровень."""
    header = "2026-12-19T12:00:00Z level=WARN category=update.preflight thread=2 "
    cases = [
        ("ledger_needs_review detail=ledger_status=NeedsReview", "ledger_needs_review ledger_status=NeedsReview"),
        ("pending_facts detail=outbox=2,portal=1,transfer=0,minute=1,server_events=3",
         "pending_facts outbox=2 portal=1 transfer=0 minute=1 server_events=3"),
        ("gui_not_ready detail=active=false,pending=0,ledger_status=none",
         "gui_not_ready active=false pending=0 ledger_status=none"),
        ("checkpoint_unconfirmed detail=confirmed=false", "checkpoint_unconfirmed confirmed=false"),
        ("preflight_unavailable detail=http_status=503", "preflight_unavailable http_status=503"),
        ("preflight_unavailable detail=grpc_status=Unavailable", "preflight_unavailable grpc_status=Unavailable"),
        ("preflight_unavailable detail=timeout=true", "preflight_unavailable timeout=true"),
        ("ledger_unreadable detail=error=Win32Exception,hresult=0x80070005,win32=5",
         "ledger_unreadable error=Win32Exception hresult=0x80070005 win32=5"),
        ("device_not_enrolled detail=enrollment=Pending", "device_not_enrolled enrollment=Pending"),
        ("server_address_missing", "server_address_missing"),
    ]
    refused = [
        "gui_not_ready detail=token=SECRET",
        "gui_not_ready detail=ledger_status=SECRET",
        "preflight_unavailable detail=grpc_status=17",
        "preflight_unavailable detail=http_status=700",
        "pending_facts detail=outbox=2,portal=SECRET",
        "checkpoint_unconfirmed detail=confirmed=SECRET",
        "SECRET detail=pending=0",
    ]
    private = ["auth", "v2.login", "v2.password-reset", "v2.portal", "time-notification"]
    check(
        alloy, "pc9_files",
        [
            (
                {"job": "hubshell-client", "host": "PC9"},
                [header + "deferred reason=" + source for source, _ in cases]
                + [header + "deferred reason=" + line for line in refused]
                + [header.replace("update.preflight", category) + "player_id=PLAYER token=SECRET"
                   for category in private + ["v2.SECRET"]],
            ),
        ],
        ["category=update.preflight stage=preflight result=deferred reason=" + line for _, line in cases]
        + [f"category={category} level=WARN" for category in private],
    )


def test_startup_error_fields(alloy):
    """Новый startup сохраняет коды, а старые или недопустимые тела — только этап."""
    header = "2026-12-19T12:00:00Z [ERROR] "
    hook = "Access-gate keyboard hook failed"
    startup = "Avalonia Windows startup failed"
    codes = "type=Win32Exception hresult=0x80004005 win32=5"
    check(
        alloy, "pc9_files",
        [
            (
                {"job": "hubshell-startup", "host": "PC9"},
                [
                    f"{header}{hook}: {codes}\r",
                    f"{header}{startup}: System.InvalidOperationException: C:/Users/Player SECRET",
                    f"{header}Unhandled AppDomain exception: type=SECRET hresult=0x80004005",
                    f"{header}Unknown stage: {codes} token=SECRET",
                ],
            ),
        ],
        [f"level=ERROR event={hook} {codes}", f"level=ERROR event={startup}",
         "level=ERROR event=Unhandled AppDomain exception"],
    )


def test_watchdog_events(alloy):
    """Распознаёт ACL, bootstrap и восстановление только из Application от Watchdog."""
    recovered = "hubshell_event area=recovery stage=gui result=recovered reason=client_started"
    acl = ("Desktop ACL: operation=restore outcome=recovered stage=user_desktop_acl "
           "reason=service_starting hresult=0x80070005 win32=5")
    attempts = " attempts=2 elapsed_ms=800"
    cases = [
        (0, "Desktop ACL: operation=startup outcome=applied"),
        (0, "Desktop ACL: operation=stop outcome=timeout"),
        (0, acl.replace("outcome=recovered", "outcome=retry") + attempts),
        (0, "Desktop ACL: connection outcome=rejected reason=invalid_request"),
        (0, "Desktop ACL: client check failed reason=process_error type=Win32Exception hresult=0x80004005 win32=5"),
        (0, "Desktop ACL: pipe stage=connection outcome=failed reason=timeout hresult=0x800705B4 type=TimeoutException"),
        (0, "Desktop ACL: verify failed target=child right=2 win32=0"),
        (3802, "hubshell_event area=bootstrap stage=worker result=fallback_existing "
               "reason=access_denied hresult=0x80070005 win32=5"),
        (3802, "hubshell_event area=bootstrap stage=worker_retry result=failed reason=operation_failed hresult=0x80004005"),
        (3802, "hubshell_event area=bootstrap stage=ack result=failed reason=target_mismatch"),
        (3802, "Update bootstrap: worker=ok task=ok"),
        (0, "hubshell_event area=bootstrap stage=service_start result=failed reason=unexpected_error hresult=0x80004005"),
        (0, recovered),
        (0, "hubshell_event area=recovery stage=gui result=failed reason=process_start_failed hresult=0x80004005 win32=5"),
    ] + [
        (0, f"hubshell_event area=update_runtime stage={stage} result=failed reason=unexpected_error hresult=0x80004005")
        for stage in ("tick", "configuration", "recovery")
    ]

    def event(event_id, line, record=1, provider="HubShell.Watchdog"):
        return json.dumps({
            "source": provider, "event_id": event_id, "level": 3, "eventRecordID": record,
            "event_data": f"\n<Data>{line}</Data>\n",
            "message": r"token=SECRET sid=S-1-5-21-99 C:\Users\Player\Desktop",
        })

    check(
        alloy, "pc9_events",
        [
            (
                {"job": "windows-event", "channel": "Application", "host": "PC9"},
                [event(event_id, line) for event_id, line in cases]
                + [
                    event(0, acl + ' path="C:/Users/Player/Desktop"' + attempts),
                    event(0, recovered + " token=SECRET", 10),
                    event(0, acl.replace("win32=5", "win32=SECRET"), 11),
                    event(3802, "raw exception SECRET", 12),
                    event(0, recovered, 13, provider="Application Error"),
                ],
            ),
            (
                {"job": "windows-event", "channel": "System", "host": "PC9"},
                [event(0, recovered, 14)],
            ),
        ],
        [line for _, line in cases]
        + [
            acl + attempts,
            "source=HubShell.Watchdog event_id=0 level=3 record_id=10 body=filtered",
            "source=HubShell.Watchdog event_id=0 level=3 record_id=11 body=filtered",
            "source=HubShell.Watchdog event_id=3802 level=3 record_id=12 body=filtered",
            "source=Application Error event_id=0 level=3 record_id=13",
            "source=HubShell.Watchdog event_id=0 level=3 record_id=14 body=filtered",
        ],
    )


def test_file_rotation_and_restart(alloy):
    """Активная ротация не теряет первую строку, а перезапуск не перечитывает активный файл или .1."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        path = root / "files.alloy"
        path.write_text(fixture_config("pc9_files", file_source=True), encoding="utf-8")
        client = root / "client.log"
        startup = root / "startup.log"
        env = dict(os.environ, HUBSHELL_ALLOY_CLIENT_LOG_PATH=str(client),
                   HUBSHELL_ALLOY_STARTUP_LOG_PATH=str(startup))
        date = "2026-12-19T12:00:00Z"
        client.write_text(f"{date} level=INFO category=heartbeat thread=1 before rotation\n", encoding="utf-8")
        startup.write_text(f"{date} [INFO] Avalonia Windows startup: test\n", encoding="utf-8")
        output = root / "before-restart.log"
        with run_alloy(alloy, path, output, env=env) as (process, _):
            wait_for(process, output, lambda: len(echo_entries(output)) >= 2, timeout=25)
            client.rename(root / "client.log.1")
            client.write_text(f"{date} level=WARN category=connection thread=1 first after rotation\n", encoding="utf-8")
            wait_for(process, output, lambda: len(echo_entries(output)) >= 3, timeout=25)
        assert sorted(event["entry"] for event in echo_entries(output)) == [
            "category=connection level=WARN",
            "category=heartbeat level=INFO",
            "level=INFO event=Avalonia Windows startup",
        ]
        with client.open("a", encoding="utf-8") as active_file:
            active_file.write(f"{date} level=ERROR category=auth thread=1 while stopped\n")
        output = root / "after-restart.log"
        with run_alloy(alloy, path, output, env=env) as (process, _):
            wait_for(process, output, lambda: any(
                event["entry"] == "category=auth level=ERROR" for event in echo_entries(output)
            ), timeout=25)
        assert [(event["entry"], event.get("labels")) for event in echo_entries(output)] == [
            ("category=auth level=ERROR", '{host="PC9", job="hubshell-client"}'),
        ]


if __name__ == "__main__":
    test_hubshell_module_bundle()
    test_validate_wrapper(sys.argv[1])
    test_events(sys.argv[1])
    test_files(sys.argv[1])
    test_restrictions(sys.argv[1])
    test_client_diagnostics(sys.argv[1])
    test_only_valid_diagnostic_timestamp_replaces_input_time(sys.argv[1])
    test_update_results(sys.argv[1])
    test_preflight_and_private_categories(sys.argv[1])
    test_startup_error_fields(sys.argv[1])
    test_watchdog_events(sys.argv[1])
    test_file_rotation_and_restart(sys.argv[1])
    print("Alloy: модуль и обёртка, фильтрация строк и меток, timestamps, "
          "ротация и позиция после перезапуска — OK")
