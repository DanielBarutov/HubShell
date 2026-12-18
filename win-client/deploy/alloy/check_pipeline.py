"""Проверка фактических стадий Alloy на Linux: python3 check_pipeline.py /path/to/alloy."""

import json
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


def check(alloy, pipeline, streams, expected):
    """Запускает конфигурацию из репозитория, меняя только вход и выход."""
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
                            "values": [[str(time.time_ns()), line] for line in lines],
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
            event["entry"]
            for line in output.read_text(encoding="utf-8").splitlines()
            if (event := json.loads(line)).get("msg") == "received log entry"
        ]
        assert sorted(actual) == sorted(expected), actual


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


def test_update_results(alloy):
    """Пропускает итог Watchdog, но отбрасывает неизвестную причину и лишние данные."""
    event = {"source": "HubShell.Watchdog", "event_id": 3801, "level": 3, "eventRecordID": 1}
    line = (
        "update_result attempt_id=7b262c900b18409a91f4b39b6aa2baca watchdog=commit-116d8e1 "
        "old=unknown target=commit-56ee8e5 source=startup stage=readiness result=rolled_back "
        "reason=gui_exited elapsed_ms=1200 exit_code=-1"
    )
    rejected = [
        f"<Data>{line} token=SECRET</Data>",
        f"<Data>{line}</Data><Data>player</Data>",
        f"<Data>{line.replace('gui_exited', 'OTHER')}</Data>",
        f"<Data>{line.replace('commit-56ee8e5', 'SECRET')}</Data>",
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
                ],
            ),
        ],
        ["source=other event_id=3801 level=3 record_id=1", line],
    )


if __name__ == "__main__":
    test_events(sys.argv[1])
    test_files(sys.argv[1])
    test_update_results(sys.argv[1])
