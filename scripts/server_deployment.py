"""Controlled application-only Compose deployment with verified database backups."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import time
import uuid
from pathlib import Path

from client_release import digest, validate_images
from client_update_cd import write_json
from server_compatibility import compute_compatibility


LIVE_FLAG = "HUBSHELL_LIVE_DEPLOY"
LIVE_STAGE = "live-stage.json"
MIN_LIVE_FREE_BYTES = 5 * 1024**3
BACKGROUND_READY_TIMEOUT_SECONDS = 30
SLOT_WEB = ("backend-http", "backend-grpc", "frontend", "steam-guest-server")
SLOT_BACKGROUND = (
    "worker", "analytics-worker", "meter-worker", "scheduler",
    "v2-server-outbox", "v2-client-facts", "v2-confirmed-analytics",
    "steam-guest-worker",
)
PROXY_BACKENDS = ("http_slots", "frontend_slots", "grpc_slots", "steam_slots")
GRPC_HEALTH = (
    "import grpc; from gameclub.v1 import system_pb2, system_pb2_grpc; "
    "channel=grpc.insecure_channel('127.0.0.1:51051'); "
    "result=system_pb2_grpc.SystemServiceStub(channel).GetHealth("
    "system_pb2.HealthRequest(),timeout=10); "
    "assert result.status == 'ok' and result.service == 'gameclub-backend'"
)


def active_session_ids(repository: Path, env_file: Path, images: dict[str, str]) -> set[str]:
    """Query active sessions through the working hubshell Compose before checkout changes it."""
    server = ComposeServer(
        repository, env_file, repository, images, live=True, state_root=repository
    )
    return server._active_session_ids()


class MaintenanceBlocked(ValueError):
    """An actionable refusal with a fixed, safe-to-log message."""


def _live_stage_complete(stage: Path) -> bool:
    try:
        report = json.loads(stage.read_bytes())
    except (ValueError, OSError, RecursionError):
        return False
    return (
        isinstance(report, dict)
        and report.get("live") is True
        and report.get("ready") is True
        and isinstance(report.get("slot"), str)
        and report.get("slot") in {"a", "b"}
    )


def _normal_stage_complete(marker: Path, stage: Path) -> bool:
    try:
        started = json.loads(marker.read_bytes())
        report = json.loads(stage.read_bytes())
    except (ValueError, OSError, RecursionError):
        return False
    return (
        isinstance(started, dict)
        and isinstance(started.get("images"), dict)
        and isinstance(report, dict)
        and report.get("live") is not True
        and report.get("ready") is True
        and report.get("backup_restore_verified") is True
        and isinstance(report.get("images"), dict)
        and report["images"] == started["images"]
    )


def ensure_no_unfinished_migrations(root: Path, *, allow_live_job: Path | None = None) -> None:
    normal = (*root.glob("*/migration-started.json"), root / "migration-started.json")
    if any(
        marker.exists()
        and not _normal_stage_complete(marker, marker.with_name("server-stage.json"))
        for marker in normal
    ):
        raise MaintenanceBlocked("Незавершённая миграция требует ручной проверки.")
    allowed = (allow_live_job / "live-migration-started.json").resolve() if allow_live_job else None
    live = (*root.glob("*/live-migration-started.json"), root / "live-migration-started.json")
    if any(
        marker.exists()
        and marker.resolve() != allowed
        and not _live_stage_complete(marker.with_name(LIVE_STAGE))
        for marker in live
    ):
        raise MaintenanceBlocked("Незавершённая миграция требует ручной проверки.")


class ComposeServer:
    def __init__(
        self, repository: Path, env_file: Path, job: Path, images: dict[str, str],
        *, live: bool = False, state_root: Path | None = None,
    ):
        validate_images(images)
        self.repository = repository.resolve()
        self.job = job
        self.env_file = env_file.resolve()
        self.state_root = (state_root or job).resolve()
        self.live = live
        self.environment = dict(os.environ, **images)
        self.command = [
            "docker",
            "compose",
            "--project-name",
            "hubshell",
            "--env-file",
            str(self.env_file),
            "-f",
            str(self.repository / "compose.deploy.yml"),
        ]
        if live:
            self.command.extend(["-f", str(self.repository / "compose.live.yml")])
        self.images = images

    def run(self, *args: str, stdin=None, stdout=subprocess.PIPE, timeout=900):
        return subprocess.run(
            [*self.command, *args],
            cwd=self.repository,
            env=self.environment,
            stdin=stdin,
            stdout=stdout,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=True,
        )

    def backup(
        self, service: str, user: str, database: str, directory: Path | None = None,
    ) -> None:
        backups = directory or (self.job / "backups")
        backups.mkdir(parents=True, exist_ok=True, mode=0o700)
        dump = backups / f"{database}.dump"
        marker = backups / f"{database}.json"
        if dump.is_symlink() or marker.is_symlink():
            raise ValueError("Database backup cannot be a symlink")
        if marker.exists():
            saved = json.loads(marker.read_bytes())
            if not saved.get("restore_verified") or digest(dump) != saved["sha256"]:
                raise ValueError("Previously verified backup has changed")
            return
        if not dump.exists():
            temporary = dump.with_suffix(".dump.new")
            if temporary.is_symlink():
                raise ValueError("Backup temporary file cannot be a symlink")
            try:
                with temporary.open("wb") as output:
                    self.run(
                        "exec",
                        "-T",
                        service,
                        "pg_dump",
                        "-U",
                        user,
                        "-d",
                        database,
                        "-Fc",
                        stdout=output,
                    )
                    output.flush()
                    os.fsync(output.fileno())
                temporary.replace(dump)
            finally:
                temporary.unlink(missing_ok=True)
        restore = "hubshell_restore_" + uuid.uuid4().hex
        self.run("exec", "-T", service, "createdb", "-U", user, restore)
        try:
            with dump.open("rb") as source:
                self.run(
                    "exec",
                    "-T",
                    service,
                    "pg_restore",
                    "-U",
                    user,
                    "--exit-on-error",
                    "--no-owner",
                    "--no-privileges",
                    "-d",
                    restore,
                    stdin=source,
                )
        finally:
            self.run("exec", "-T", service, "dropdb", "-U", user, restore)
        write_json(
            marker,
            {
                "database": database,
                "sha256": digest(dump),
                "bytes": dump.stat().st_size,
                "restore_verified": True,
            },
        )

    def update(self, deployment: dict, smoke) -> None:
        if deployment["phase"] != "preparing":
            raise ValueError("Server update requires the durable fleet barrier")
        stage = self.job / "server-stage.json"
        try:
            report = json.loads(stage.read_bytes())
        except (ValueError, OSError, RecursionError):
            report = None
        if isinstance(report, dict) and (
            report.get("ready") is True
            and report.get("backup_restore_verified") is True
            and report.get("live") is not True
            and report.get("images") == self.images
            and report.get("deployment_id") == deployment["id"]
            and report.get("round_id") == deployment["round_id"]
        ):
            smoke()
            return
        if stage.exists():
            raise MaintenanceBlocked("Ранее сохранённый отчёт не соответствует релизу.")
        self._update(smoke, {"deployment_id": deployment["id"], "round_id": deployment["round_id"]})

    def update_idle(self, smoke) -> None:
        self._update(smoke, {}, require_idle=True)

    def _require_idle(self) -> None:
        result = self.run(
            "exec",
            "-T",
            "postgres",
            "psql",
            "-X",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "gameclub",
            "-d",
            "gameclub",
            "-Atc",
            "SELECT count(*) FROM gaming_sessions WHERE status = 'active'",
        )
        if result.stdout.strip() != b"0":
            raise MaintenanceBlocked("В клубе есть активные сессии. Деплой не запущен.")

    def _load_config(self) -> dict:
        config = json.loads(self.run("config", "--format", "json").stdout)
        if config["name"] != "hubshell" or any(
            "build" in item for item in config["services"].values()
        ):
            raise ValueError("CD only supports the isolated image-based TrueNAS stack")
        return config

    def _update(self, smoke, report: dict, *, require_idle: bool = False) -> None:
        config = self._load_config()
        services = sorted(
            name
            for name, item in config["services"].items()
            if item.get("image") in self.images.values() and name != "backend-migrate"
        )
        expected = {
            "backend-http": "HUBSHELL_BACKEND_IMAGE",
            "backend-grpc": "HUBSHELL_BACKEND_IMAGE",
            "backend-migrate": "HUBSHELL_BACKEND_IMAGE",
            "frontend": "HUBSHELL_FRONTEND_IMAGE",
            "steam-guest-server": "HUBSHELL_STEAM_GUEST_IMAGE",
        }
        if any(
            config["services"][name]["image"] != self.images[key] for name, key in expected.items()
        ):
            raise ValueError("Resolved Compose images differ from the signed release")
        migration_started = self.job / "migration-started.json"
        if migration_started.exists():
            raise MaintenanceBlocked("Предыдущая миграция требует ручной проверки перед повтором.")
        self.run("pull", *services, "backend-migrate")
        if require_idle:
            self._require_idle()
            running = set(
                self.run("ps", "--status", "running", "--services").stdout.decode().split()
            )
            if running - config["services"].keys():
                raise MaintenanceBlocked("У рабочего стека есть сервисы вне выбранного Compose.")
            if not {"backend-http", "backend-grpc"}.issubset(running):
                raise MaintenanceBlocked("Исходный backend должен работать перед обновлением.")
        try:
            self.run("stop", "--timeout", "30", *services)
            if require_idle:
                self._require_idle()
            self.backup("postgres", "gameclub", "gameclub")
            self.backup("steam-guest-postgres", "steam_guest", "steam_guest")
            write_json(migration_started, {"images": self.images})
        except Exception:
            if require_idle:
                self.run("start", *(name for name in services if name in running))
            raise
        self.run("run", "--rm", "--no-deps", "backend-migrate")
        self.run(
            "up", "-d", "--no-deps", "--pull", "never", "--wait", "--wait-timeout", "180", *services
        )
        self.run(
            "exec",
            "-T",
            "backend-grpc",
            "python",
            "-c",
            GRPC_HEALTH,
        )
        self.run("exec", "-T", "frontend", "wget", "--quiet", "--spider", "http://127.0.0.1/")
        smoke()
        write_json(
            self.job / "server-stage.json",
            {
                **report,
                "images": self.images,
                "backup_restore_verified": True,
                "ready": True,
            },
        )

    def _require_live_enabled(self) -> None:
        if os.environ.get(LIVE_FLAG) != "1":
            raise MaintenanceBlocked("Live-деплой выключен.")

    @property
    def _live_state_path(self) -> Path:
        return self.state_root / "live-state.json"

    @property
    def _operation_path(self) -> Path:
        return self.state_root / "live-operation.json"

    @property
    def _live_backups(self) -> Path:
        return self.job / "live-backups"

    def _env_sha256(self) -> str:
        return hashlib.sha256(self.env_file.read_bytes()).hexdigest()

    def _config_sha256(self, config: dict) -> str:
        keys = (
            "command", "entrypoint", "environment", "healthcheck",
            "volumes", "networks", "ports", "depends_on",
        )
        effective = {
            "services": {
                name: {key: item.get(key) for key in keys}
                for name, item in sorted(config["services"].items())
            },
            "networks": config.get("networks"),
            "volumes": config.get("volumes"),
        }
        return hashlib.sha256(
            json.dumps(effective, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    def _slot_services(self, slot: str, roles=None) -> tuple[str, ...]:
        roles = SLOT_WEB + SLOT_BACKGROUND if roles is None else roles
        return tuple(f"{role}-{slot}" for role in roles)

    def _infra_images(self, config: dict) -> dict[str, str]:
        return {
            name: item["image"]
            for name, item in sorted(config["services"].items())
            if item.get("image") not in self.images.values()
        }

    def _validate_live_config(self, config: dict) -> None:
        if config["name"] != "hubshell" or any(
            "build" in item for item in config["services"].values()
        ):
            raise ValueError("CD only supports the isolated image-based TrueNAS stack")
        role_images = {
            **{role: "HUBSHELL_BACKEND_IMAGE" for role in SLOT_WEB + SLOT_BACKGROUND},
            "frontend": "HUBSHELL_FRONTEND_IMAGE",
            "steam-guest-server": "HUBSHELL_STEAM_GUEST_IMAGE",
            "steam-guest-worker": "HUBSHELL_STEAM_GUEST_IMAGE",
        }
        expected = {
            **{role: role_images[role] for role in SLOT_WEB},
            "backend-migrate": "HUBSHELL_BACKEND_IMAGE",
            "steam-guest-init": "HUBSHELL_STEAM_GUEST_IMAGE",
        }
        for slot in ("a", "b"):
            expected.update({f"{role}-{slot}": key for role, key in role_images.items()})
        services = config["services"]
        if "edge-proxy" not in services or any(
            services.get(name, {}).get("image") != self.images[key]
            for name, key in expected.items()
        ):
            raise ValueError("Resolved Compose images differ from the signed release")

    def _db_revision(self) -> str:
        result = self.run(
            "exec", "-T", "postgres", "psql", "-X", "-v", "ON_ERROR_STOP=1",
            "-U", "gameclub", "-d", "gameclub", "-Atc",
            "SELECT version_num FROM alembic_version",
        )
        revision = result.stdout.decode().strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", revision):
            raise MaintenanceBlocked("Не удалось определить ревизию схемы БД.")
        return revision

    def _ensure_no_unfinished_migration(self, allow_current: bool = False) -> None:
        allow_live_job = self.job if allow_current else None
        ensure_no_unfinished_migrations(self.state_root, allow_live_job=allow_live_job)
        ensure_no_unfinished_migrations(self.job, allow_live_job=allow_live_job)

    def _require_resources(self) -> None:
        if shutil.disk_usage(self.repository).free < MIN_LIVE_FREE_BYTES:
            raise MaintenanceBlocked("Недостаточно свободного места для live-деплоя.")

    def proxy_control(self, command: str) -> str:
        self._require_live_enabled()
        host = os.environ.get("HUBSHELL_LIVE_ADMIN_HOST", "127.0.0.1")
        port = int(os.environ.get("HUBSHELL_LIVE_ADMIN_PORT", "8404"))
        try:
            with socket.create_connection((host, port), timeout=5) as connection:
                connection.sendall((command + "\n").encode())
                connection.shutdown(socket.SHUT_WR)
                chunks = []
                while chunk := connection.recv(4096):
                    chunks.append(chunk)
                return b"".join(chunks).decode(errors="replace")
        except OSError:
            raise MaintenanceBlocked("Прокси live-деплоя недоступен.") from None

    def _proxy_stat_rows(self, text: str, message: str) -> tuple[list[str], list[list[str]]]:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not lines or not lines[0].startswith("#"):
            raise MaintenanceBlocked(message)
        header = [item.strip() for item in lines[0].lstrip("#").split(",")]
        if "status" not in header:
            raise MaintenanceBlocked(message)
        rows = [
            [item.strip() for item in line.split(",")]
            for line in lines[1:] if not line.startswith("#")
        ]
        return header, rows

    def proxy_active_sessions(self, slot: str) -> int:
        message = "Не удалось проверить соединения старого слота."
        try:
            header, rows = self._proxy_stat_rows(self.proxy_control("show stat"), message)
            pxname, svname, scur = (
                header.index("pxname"),
                header.index("svname"),
                header.index("scur"),
            )
            found = {}
            for fields in rows:
                if fields[pxname] in PROXY_BACKENDS and fields[svname] == f"slot-{slot}":
                    if fields[pxname] in found:
                        raise ValueError("duplicate row")
                    active = int(fields[scur])
                    if active < 0:
                        raise ValueError("negative scur")
                    found[fields[pxname]] = active
            if set(found) != set(PROXY_BACKENDS):
                raise ValueError("missing backend")
            return sum(found.values())
        except (ValueError, IndexError):
            raise MaintenanceBlocked(message) from None

    def _proxy_require_ready(self, slot: str) -> None:
        message = "Маршруты live-прокси не подтверждены."
        try:
            header, rows = self._proxy_stat_rows(self.proxy_control("show stat"), message)
            pxname, svname, status_column = (
                header.index("pxname"), header.index("svname"), header.index("status")
            )
            found = {}
            for fields in rows:
                name, server = fields[pxname], fields[svname]
                if name in PROXY_BACKENDS and server == f"slot-{slot}":
                    if (name, server) in found:
                        raise ValueError("duplicate row")
                    found[(name, server)] = fields[status_column]
            expected = {(backend, f"slot-{slot}") for backend in PROXY_BACKENDS}
            if set(found) != expected or any(
                not status.startswith("UP") for status in found.values()
            ):
                raise ValueError("target servers not up")
        except (ValueError, IndexError):
            raise MaintenanceBlocked(message) from None

    def _proxy_verify_active(self, slot: str) -> None:
        message = "Маршруты live-прокси не подтверждены."
        other = "b" if slot == "a" else "a"
        try:
            header, rows = self._proxy_stat_rows(self.proxy_control("show stat"), message)
            pxname, svname, status_column = (
                header.index("pxname"), header.index("svname"), header.index("status")
            )
            weight_column = "weight" if "weight" in header else "uweight"
            column = header.index(weight_column)
            found = {}
            for fields in rows:
                name, server = fields[pxname], fields[svname]
                if name in PROXY_BACKENDS and server in {f"slot-{slot}", f"slot-{other}"}:
                    if (name, server) in found:
                        raise ValueError("duplicate row")
                    found[(name, server)] = (int(fields[column]), fields[status_column])
            expected = {
                (name, f"slot-{target}")
                for name in PROXY_BACKENDS for target in (slot, other)
            }
            if set(found) != expected:
                raise ValueError("missing row")
            for name in PROXY_BACKENDS:
                weight, status = found[(name, f"slot-{slot}")]
                if weight <= 0 or not status.startswith("UP") or found[(name, f"slot-{other}")][0] != 0:
                    raise ValueError("unexpected weight or status")
        except (ValueError, IndexError):
            raise MaintenanceBlocked(message) from None

    def proxy_switch(self, slot: str) -> None:
        self._require_live_enabled()
        other = "b" if slot == "a" else "a"
        for backend in PROXY_BACKENDS:
            for target, weight in ((slot, 100), (other, 0)):
                response = self.proxy_control(f"set server {backend}/slot-{target} weight {weight}")
                if response.strip():
                    raise MaintenanceBlocked("Прокси отклонил переключение.")
        self._proxy_verify_active(slot)
        self.run(
            "exec",
            "-T",
            "--user",
            "root",
            "edge-proxy",
            "sh",
            "-c",
            f"printf '%s' '{slot}' > /etc/haproxy/live/active",
        )

    def docker_inspect_image(self, container_id: str) -> str:
        try:
            return subprocess.run(
                ["docker", "inspect", "--format", "{{.Config.Image}}", container_id],
                check=True, capture_output=True, text=True, timeout=30,
            ).stdout.strip()
        except (subprocess.SubprocessError, OSError):
            raise MaintenanceBlocked("Не удалось проверить образы работающего слота.") from None

    def _verify_slot_images(self, slot: str, images: dict[str, str], roles=SLOT_WEB) -> None:
        keys = {
            "backend-http": "HUBSHELL_BACKEND_IMAGE",
            "backend-grpc": "HUBSHELL_BACKEND_IMAGE",
            "frontend": "HUBSHELL_FRONTEND_IMAGE",
            "steam-guest-server": "HUBSHELL_STEAM_GUEST_IMAGE",
        }
        for role in roles:
            try:
                result = self.run("ps", "-q", f"{role}-{slot}")
                container_id = result.stdout.decode().strip()
                if not container_id:
                    raise ValueError("missing container")
                actual = self.docker_inspect_image(container_id)
            except MaintenanceBlocked:
                raise
            except Exception:
                raise MaintenanceBlocked("Не удалось проверить образы работающего слота.") from None
            if actual != images[keys[role]]:
                raise MaintenanceBlocked(
                    "Образы работающего слота не совпадают с подписанным релизом."
                )

    def _background_ready_once(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        for group in ("client_session_facts", "confirmed_analytics"):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            try:
                result = self.run(
                    "exec", "-T", "kafka", "/opt/kafka/bin/kafka-consumer-groups.sh",
                    "--bootstrap-server", "kafka:9092", "--describe", "--group", group,
                    timeout=max(0.01, remaining),
                )
                stdout = (
                    result.stdout.decode(errors="replace")
                    if isinstance(result.stdout, bytes) else (result.stdout or "")
                )
                stderr = (
                    result.stderr.decode(errors="replace")
                    if isinstance(result.stderr, bytes) else (result.stderr or "")
                )
            except Exception:
                return False
            if (
                group not in stdout
                or "has no active members" in stdout
                or "has no active members" in stderr
            ):
                return False
        return True

    def _background_ready(self) -> None:
        message = "Фоновые обработчики нового слота не готовы."
        deadline = time.monotonic() + BACKGROUND_READY_TIMEOUT_SECONDS
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise MaintenanceBlocked(message)
            if self._background_ready_once(remaining):
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise MaintenanceBlocked(message)
            time.sleep(min(1.0, remaining))

    def _slot_ready(self, slot: str, release_id: str) -> None:
        try:
            release = self.run(
                "exec", "-T", f"backend-http-{slot}", "printenv", "GAMECLUB_SERVER_RELEASE_ID"
            )
            if release.stdout.decode().strip() != release_id:
                raise ValueError("release mismatch")
            self._verify_slot_images(slot, self.images, SLOT_WEB)
            checks = (
                (f"backend-http-{slot}", "python", "-c",
                 "import json,urllib.request; "
                 "d=json.load(urllib.request.urlopen('http://127.0.0.1:8100/health/ready', timeout=5)); "
                 "assert d.get('status')=='ready'"),
                (f"backend-grpc-{slot}", "python", "-c", GRPC_HEALTH),
                (f"frontend-{slot}", "wget", "--quiet", "--spider", "http://127.0.0.1/"),
                (f"steam-guest-server-{slot}", "curl", "--fail", "--silent",
                 "http://127.0.0.1:8200/health/live"),
            )
            for service, *command in checks:
                self.run("exec", "-T", service, *command)
        except Exception:
            raise MaintenanceBlocked("Новый слот не прошёл проверку готовности.") from None

    def _verify_live_alive(self, slot: str, release_id: str) -> None:
        self._slot_ready(slot, release_id)
        background = set(self._slot_services(slot, SLOT_BACKGROUND))
        running = set(self.run("ps", "--status", "running", "--services").stdout.decode().split())
        if not background.issubset(running):
            raise MaintenanceBlocked("Фоновые обработчики нового слота не запущены.")
        self._background_ready()
        # Handlers may disappear while Kafka readiness is being polled.
        running = set(self.run("ps", "--status", "running", "--services").stdout.decode().split())
        if not background.issubset(running):
            raise MaintenanceBlocked("Фоновые обработчики нового слота не запущены.")
        self._proxy_verify_active(slot)

    def prepare_live(self, release_id: str, smoke) -> dict:
        self._require_live_enabled()
        config = self._load_config()
        self._validate_live_config(config)
        self._ensure_no_unfinished_migration()
        if self._live_state_path.exists():
            raise MaintenanceBlocked("Live-слот уже подготовлен.")

        slot_services = set(self._slot_services("a")) | set(self._slot_services("b"))
        running = set(self.run("ps", "--status", "running", "--services").stdout.decode().split())
        if "edge-proxy" in running or running & slot_services:
            raise MaintenanceBlocked("Live-прокси или слоты уже работают.")
        if running - config["services"].keys():
            raise MaintenanceBlocked("У рабочего стека есть сервисы вне выбранного Compose.")
        if not {"backend-http", "backend-grpc"}.issubset(running):
            raise MaintenanceBlocked("Исходный backend должен работать перед обновлением.")
        self._require_resources()
        if self._live_backups.exists():
            try:
                self._live_backups.rename(
                    self.job / ("live-backups-aborted-" + uuid.uuid4().hex)
                )
            except OSError:
                raise MaintenanceBlocked("Не удалось подготовить каталог live-бэкапов.") from None

        legacy = sorted(
            name
            for name, item in config["services"].items()
            if item.get("image") in self.images.values()
            and name not in {"backend-migrate", "edge-proxy"}
            and name not in slot_services
        )
        self.run("pull", *legacy, "backend-migrate")
        self._require_idle()
        try:
            self.run("stop", "--timeout", "30", *legacy)
            self._require_idle()
            self.backup("postgres", "gameclub", "gameclub", directory=self._live_backups)
            self.backup("steam-guest-postgres", "steam_guest", "steam_guest", directory=self._live_backups)
            write_json(self.job / "live-migration-started.json", {"images": self.images, "live": True})
        except Exception:
            if self._live_backups.exists():
                try:
                    self._live_backups.rename(
                        self.job / ("live-backups-aborted-" + uuid.uuid4().hex)
                    )
                except OSError:
                    pass
            self.run("start", *(name for name in legacy if name in running))
            raise

        self.run("run", "--rm", "--no-deps", "backend-migrate")
        compatibility = compute_compatibility(self.repository)
        revision = self._db_revision()
        if revision != compatibility["databaseRevision"]:
            raise MaintenanceBlocked("Ревизия БД не совпадает с целевым образом.")
        self.run("run", "--rm", "--no-deps", "steam-guest-init")

        slot_a = self._slot_services("a")
        try:
            self.run(
                "run", "--rm", "--no-deps", "--user", "root", "--entrypoint", "sh", "edge-proxy",
                "-c", "printf '%s' 'a' > /etc/haproxy/live/active",
            )
            self.run(
                "up", "-d", "--no-deps", "--pull", "never",
                "--wait", "--wait-timeout", "180", "edge-proxy", *slot_a,
            )
            self._slot_ready("a", release_id)
            deadline = time.monotonic() + 30
            while True:
                try:
                    self._proxy_verify_active("a")
                    break
                except MaintenanceBlocked:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise
                    time.sleep(min(1.0, remaining))
            smoke()
        except Exception:
            self.run("stop", "--timeout", "30", "edge-proxy", *slot_a)
            raise

        state = {
            "schemaVersion": 1,
            "slot": "a",
            "release_id": release_id,
            "images": self.images,
            "env_sha256": self._env_sha256(),
            "config_sha256": self._config_sha256(config),
            "infra_images": self._infra_images(config),
            "topics": compatibility["v2Topics"],
            "db_revision": revision,
            "draining": None,
        }
        self.state_root.mkdir(parents=True, exist_ok=True)
        write_json(self._live_state_path, state)
        write_json(
            self.job / LIVE_STAGE,
            {
                "release_id": release_id, "images": self.images, "backup_restore_verified": True,
                "ready": True, "live": True, "slot": "a",
            },
        )
        return state

    def finalize_prepared_live(self, release_id: str, smoke) -> dict:
        self._require_live_enabled()
        try:
            state = json.loads(self._live_state_path.read_bytes())
        except (ValueError, OSError, RecursionError):
            raise MaintenanceBlocked("Некорректное состояние live-слота.") from None
        if (
            not isinstance(state, dict)
            or state.get("schemaVersion") != 1
            or state.get("slot") not in {"a", "b"}
            or not isinstance(state.get("images"), dict)
            or set(state["images"]) != set(self.images)
            or state.get("release_id") != release_id
        ):
            raise MaintenanceBlocked("Некорректное состояние live-слота.")
        self._ensure_no_unfinished_migration(allow_current=True)
        slot = state["slot"]
        self._verify_slot_images(slot, state["images"], SLOT_WEB)
        self._slot_ready(slot, release_id)
        self._proxy_verify_active(slot)
        smoke()
        write_json(
            self.job / LIVE_STAGE,
            {
                "release_id": release_id,
                "images": state["images"],
                "backup_restore_verified": True,
                "ready": True,
                "live": True,
                "slot": slot,
            },
        )
        return state

    def maintenance_live(self, release_id: str, smoke) -> dict:
        self._require_live_enabled()
        config = self._load_config()
        self._validate_live_config(config)
        self._ensure_no_unfinished_migration()
        if not self._live_state_path.exists():
            raise MaintenanceBlocked("Live-слот не подготовлен.")
        try:
            state = json.loads(self._live_state_path.read_bytes())
        except (ValueError, OSError, RecursionError):
            raise MaintenanceBlocked("Некорректное состояние live-слота.") from None
        if (
            not isinstance(state, dict)
            or state.get("schemaVersion") != 1
            or state.get("slot") not in {"a", "b"}
            or not isinstance(state.get("release_id"), str)
            or not isinstance(state.get("images"), dict)
            or set(state["images"]) != set(self.images)
        ):
            raise MaintenanceBlocked("Некорректное состояние live-слота.")
        self._require_resources()

        services = ("edge-proxy", *self._slot_services("a"), *self._slot_services("b"))
        self._require_idle()
        running = set(self.run("ps", "--status", "running", "--services").stdout.decode().split())
        if running - config["services"].keys():
            raise MaintenanceBlocked("У рабочего стека есть сервисы вне выбранного Compose.")
        # No schema or dump rollback after the marker; only previously running services come back.
        try:
            self.run("stop", "--timeout", "30", *services)
            self._require_idle()
            if self._live_backups.exists():
                try:
                    self._live_backups.rename(
                        self.job / ("live-backups-aborted-" + uuid.uuid4().hex)
                    )
                except OSError:
                    raise MaintenanceBlocked("Не удалось подготовить каталог live-бэкапов.") from None
            self.backup("postgres", "gameclub", "gameclub", directory=self._live_backups)
            self.backup("steam-guest-postgres", "steam_guest", "steam_guest", directory=self._live_backups)
            write_json(self.job / "live-migration-started.json", {"images": self.images, "live": True})
        except Exception:
            self.run("start", *(name for name in services if name in running))
            raise

        self.run("run", "--rm", "--no-deps", "backend-migrate")
        compatibility = compute_compatibility(self.repository)
        revision = self._db_revision()
        if revision != compatibility["databaseRevision"]:
            raise MaintenanceBlocked("Ревизия БД не совпадает с целевым образом.")
        self.run("run", "--rm", "--no-deps", "steam-guest-init")

        slot_a = self._slot_services("a")
        try:
            self.run(
                "run", "--rm", "--no-deps", "--user", "root", "--entrypoint", "sh", "edge-proxy",
                "-c", "printf '%s' 'a' > /etc/haproxy/live/active",
            )
            self.run(
                "up", "-d", "--no-deps", "--pull", "never",
                "--wait", "--wait-timeout", "180", "edge-proxy", *slot_a,
            )
            self._slot_ready("a", release_id)
            deadline = time.monotonic() + 30
            while True:
                try:
                    self._proxy_verify_active("a")
                    break
                except MaintenanceBlocked:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise
                    time.sleep(min(1.0, remaining))
            self._background_ready()
            smoke()
        except Exception:
            self.run("stop", "--timeout", "30", "edge-proxy", *slot_a)
            raise

        new_state = {
            "schemaVersion": 1,
            "slot": "a",
            "release_id": release_id,
            "images": self.images,
            "env_sha256": self._env_sha256(),
            "config_sha256": self._config_sha256(config),
            "infra_images": self._infra_images(config),
            "topics": compatibility["v2Topics"],
            "db_revision": revision,
            "draining": None,
        }
        write_json(self._live_state_path, new_state)
        write_json(
            self.job / LIVE_STAGE,
            {
                "release_id": release_id, "images": self.images, "backup_restore_verified": True,
                "ready": True, "live": True, "slot": "a",
            },
        )
        write_json(
            self._operation_path,
            {
                "release_id": release_id,
                "from_slot": state["slot"],
                "from_release_id": state["release_id"],
                "from_images": state["images"],
                "to_slot": "a",
                "to_images": self.images,
                "phase": "completed",
                "sessions": None,
            },
        )
        return new_state

    def _active_session_ids(self) -> set[str]:
        try:
            result = self.run(
                "exec", "-T", "postgres", "psql", "-X", "-v", "ON_ERROR_STOP=1",
                "-U", "gameclub", "-d", "gameclub", "-Atc",
                "SELECT id FROM gaming_sessions WHERE status = 'active'",
            )
            ids = {line for line in result.stdout.decode().split() if line}
        except Exception:
            raise MaintenanceBlocked("Не удалось получить список активных сессий.") from None
        if any(not re.fullmatch(r"[0-9a-fA-F-]{36}", item) for item in ids):
            raise MaintenanceBlocked("Не удалось получить список активных сессий.")
        return ids

    def _session_statuses(self, ids: set[str]) -> dict[str, str]:
        query = (
            "SELECT id || ':' || status FROM gaming_sessions WHERE id IN ("
            + ",".join(f"'{item}'" for item in sorted(ids))
            + ")"
        )
        try:
            result = self.run(
                "exec", "-T", "postgres", "psql", "-X", "-v", "ON_ERROR_STOP=1",
                "-U", "gameclub", "-d", "gameclub", "-Atc", query,
            )
            statuses = {}
            for line in result.stdout.decode().splitlines():
                session_id, sep, status = line.partition(":")
                if (
                    not sep or not status or session_id not in ids
                    or not re.fullmatch(r"[0-9a-fA-F-]{36}", session_id)
                ):
                    raise ValueError("bad status line")
                statuses[session_id] = status
            return statuses
        except Exception:
            raise MaintenanceBlocked("Не удалось проверить сохранность сессий.") from None

    def _verify_sessions(self, before: list[str]) -> None:
        missing = set(before) - self._active_session_ids()
        if missing:
            statuses = self._session_statuses(missing)
            if any(statuses.get(item) != "completed" for item in missing):
                raise MaintenanceBlocked("Активная сессия потеряна при переключении.")

    def _release_drained_slot(self, state: dict) -> None:
        draining = state.get("draining")
        if draining is None:
            return
        slot = draining.get("slot") if isinstance(draining, dict) else None
        if not isinstance(slot, str) or slot not in {"a", "b"} or slot == state["slot"]:
            raise MaintenanceBlocked("Некорректное состояние освобождающегося слота.")
        if self.proxy_active_sessions(slot) > 0:
            raise MaintenanceBlocked(
                "Старый слот ещё обслуживает открытые соединения; следующий релиз заблокирован."
            )
        self.run("stop", "--timeout", "120", *self._slot_services(slot))
        state["draining"] = None
        write_json(self._live_state_path, state)

    def _rollback_live(self, state: dict, operation: dict, error: Exception | None = None) -> None:
        # Persist the phase before any action so an interrupted rollback resumes.
        operation["phase"] = "rolling_back"
        write_json(self._operation_path, operation)
        try:
            self._proxy_require_ready(operation["from_slot"])
        except MaintenanceBlocked:
            raise MaintenanceBlocked(
                "Предыдущий слот не готов к откату; маршруты оставлены на текущем слоте."
            ) from None
        from_images = (
            operation.get("from_images")
            or (state.get("draining") or {}).get("images")
            or state["images"]
        )
        try:
            release = self.run(
                "exec", "-T", f"backend-http-{operation['from_slot']}",
                "printenv", "GAMECLUB_SERVER_RELEASE_ID",
            )
            if release.stdout.decode().strip() != operation["from_release_id"]:
                raise ValueError("release mismatch")
            self._verify_slot_images(operation["from_slot"], from_images, SLOT_WEB)
        except Exception:
            raise MaintenanceBlocked(
                "Исходный слот не соответствует ожидаемому релизу; откат не переключил маршруты."
            ) from None
        # Web slot keeps serving open connections; only routes and background handlers move back.
        self.proxy_switch(operation["from_slot"])
        to_slot = operation["to_slot"]
        self.run("stop", "--timeout", "30", *self._slot_services(to_slot, SLOT_BACKGROUND))
        self.run("start", *self._slot_services(operation["from_slot"], SLOT_BACKGROUND))
        message = "Обработчики предыдущего слота не готовы; повтор отката безопасен."
        try:
            running = set(self.run("ps", "--status", "running", "--services").stdout.decode().split())
            if not set(self._slot_services(operation["from_slot"], SLOT_BACKGROUND)).issubset(running):
                raise MaintenanceBlocked("Обработчики предыдущего слота не запущены.")
            self._background_ready()
            # Handlers may disappear while Kafka readiness is being polled; recheck before declaring rollback complete.
            running = set(self.run("ps", "--status", "running", "--services").stdout.decode().split())
            if not set(self._slot_services(operation["from_slot"], SLOT_BACKGROUND)).issubset(running):
                raise MaintenanceBlocked(message)
        except Exception:
            raise MaintenanceBlocked(message) from None
        try:
            self._proxy_verify_active(operation["from_slot"])
        except MaintenanceBlocked:
            raise MaintenanceBlocked(
                "Маршруты предыдущего слота не подтверждены; повтор отката безопасен."
            ) from None
        # Declare the old slot active only after routes and handlers have actually moved back.
        write_json(self._live_state_path, {
            **state,
            "slot": operation["from_slot"],
            "release_id": operation["from_release_id"],
            "images": from_images,
            "draining": {
                "slot": operation["to_slot"],
                "release_id": operation["release_id"],
                "images": operation.get("to_images", self.images),
            },
        })
        stage = self.job / LIVE_STAGE
        if stage.exists() and not stage.is_symlink():
            try:
                report = json.loads(stage.read_bytes())
            except (ValueError, OSError, RecursionError):
                report = None
            # A readable report for another release belongs to a different job.
            foreign = (
                isinstance(report, dict)
                and isinstance(report.get("release_id"), str)
                and report["release_id"] != operation["release_id"]
            )
            if not foreign:
                try:
                    stage.unlink(missing_ok=True)
                except OSError:
                    operation["phase"] = "rolling_back"
                    write_json(self._operation_path, operation)
                    raise MaintenanceBlocked(
                        "Не удалось аннулировать live-отчёт; повтор отката безопасен."
                    ) from None
        operation["phase"] = "rolled_back"
        write_json(self._operation_path, operation)
        raise MaintenanceBlocked(
            "После переключения произошёл сбой; маршруты и обработчики возвращены на предыдущий слот."
        ) from None

    def _finish_live_switch(self, state: dict, operation: dict) -> dict:
        slot = operation["to_slot"]
        operation["phase"] = "committing"
        write_json(self._operation_path, operation)
        if state["slot"] != slot or state["release_id"] != operation["release_id"]:
            state = {
                **state,
                "slot": slot,
                "release_id": operation["release_id"],
                "images": self.images,
                "draining": {
                    "slot": operation["from_slot"],
                    "release_id": operation.get("from_release_id", state["release_id"]),
                    "images": operation.get("from_images", state["images"]),
                },
            }
            write_json(self._live_state_path, state)
        write_json(
            self.job / LIVE_STAGE,
            {
                "release_id": operation["release_id"],
                "images": self.images,
                "backup_restore_verified": True,
                "ready": True,
                "live": True,
                "slot": slot,
            },
        )
        operation["phase"] = "completed"
        write_json(self._operation_path, operation)
        return state

    def update_live(self, release_id: str, smoke) -> dict:
        self._require_live_enabled()
        if not self._live_state_path.exists():
            raise MaintenanceBlocked("Live-слот не подготовлен.")
        try:
            state = json.loads(self._live_state_path.read_bytes())
        except (ValueError, OSError, RecursionError):
            raise MaintenanceBlocked("Некорректное состояние live-слота.") from None
        if (
            not isinstance(state, dict)
            or state.get("schemaVersion") != 1
            or state.get("slot") not in {"a", "b"}
            or not isinstance(state.get("images"), dict)
            or set(state["images"]) != set(self.images)
        ):
            raise MaintenanceBlocked("Некорректное состояние live-слота.")
        try:
            operation = (
                json.loads(self._operation_path.read_bytes())
                if self._operation_path.exists() else None
            )
        except (ValueError, OSError, RecursionError):
            raise MaintenanceBlocked("Некорректное состояние live-операции.") from None
        committing_retry = bool(
            operation
            and operation.get("phase") == "committing"
            and operation.get("release_id") == release_id
        )
        if (
            operation
            and operation.get("phase") == "rolling_back"
            and operation.get("release_id") == release_id
            and operation.get("from_slot") in {"a", "b"}
            and operation.get("to_slot") in {"a", "b"}
            and operation["from_slot"] != operation["to_slot"]
            and isinstance(operation.get("from_release_id"), str)
        ):
            self._rollback_live(state, operation)
        config = self._load_config()
        self._validate_live_config(config)
        self._ensure_no_unfinished_migration()
        if state["release_id"] == release_id:
            if (
                operation
                and operation.get("release_id") == release_id
                and operation.get("phase") == "committing"
                and state["slot"] == operation.get("to_slot")
            ):
                try:
                    self._verify_sessions(operation.get("sessions") or [])
                    self._verify_live_alive(state["slot"], release_id)
                except Exception as error:
                    self._rollback_live(state, operation, error)
                return self._finish_live_switch(state, operation)
            raise MaintenanceBlocked("Этот выпуск уже активен в live-слоте.")

        other = "b" if state["slot"] == "a" else "a"
        if operation is None or operation.get("phase") in {"completed", "rolled_back"}:
            operation = {
                "release_id": release_id,
                "from_slot": state["slot"],
                "from_release_id": state["release_id"],
                "from_images": state["images"],
                "to_slot": other,
                "to_images": self.images,
                "phase": "prepare",
                "sessions": None,
            }
        elif operation.get("release_id") != release_id or operation.get("phase") not in {
            "prepare", "web_started", "failed_ready", "switching", "switched",
            "old_background_stopped", "background_started", "committing", "rolling_back",
        }:
            raise MaintenanceBlocked("Незавершённая live-операция другого выпуска.")
        elif operation.get("from_slot") != state["slot"] or operation.get("to_slot") != other:
            raise MaintenanceBlocked("Незавершённая live-операция другого выпуска.")
        elif operation["phase"] == "failed_ready":
            operation["phase"] = "prepare"
        if operation["phase"] in {"prepare", "web_started"}:
            self._require_resources()
        # After the switch, old web may already be stopped while the new slot is being finished.
        post_switch_retry = bool(
            operation
            and operation.get("phase") in {
                "switched", "old_background_stopped", "background_started", "committing",
            }
            and operation.get("release_id") == release_id
            and operation.get("from_slot") == state["slot"]
            and operation.get("from_release_id") == state["release_id"]
            and operation.get("to_slot") == other
        )

        # Admission checks must not mutate Compose or stop the draining slot.
        compatibility = compute_compatibility(self.repository)
        if compatibility["databaseRevision"] != state["db_revision"]:
            raise MaintenanceBlocked("Требуется миграция БД; live-деплой запрещён.")
        if compatibility["v2Topics"] != state["topics"]:
            raise MaintenanceBlocked("V2-топики изменились; требуется окно обслуживания.")
        if self._env_sha256() != state["env_sha256"]:
            raise MaintenanceBlocked("Файл секретов изменился; требуется окно обслуживания.")
        if state.get("config_sha256") != self._config_sha256(config):
            raise MaintenanceBlocked(
                "Эффективная конфигурация Compose изменилась; требуется окно обслуживания."
            )
        if self._infra_images(config) != state["infra_images"]:
            raise MaintenanceBlocked("Инфраструктура Compose изменилась; требуется окно обслуживания.")
        if self._db_revision() != state["db_revision"]:
            raise MaintenanceBlocked("Ревизия БД изменилась; live-деплой запрещён.")
        if not post_switch_retry:
            try:
                actual = self.run(
                    "exec", "-T", f"backend-http-{state['slot']}", "printenv",
                    "GAMECLUB_SERVER_RELEASE_ID",
                ).stdout.decode().strip()
            except Exception:
                raise MaintenanceBlocked(
                    "Фактическая версия работающего слота не совпадает с live-state."
                ) from None
            if actual != state["release_id"]:
                raise MaintenanceBlocked("Фактическая версия работающего слота не совпадает с live-state.")
            self._verify_slot_images(state["slot"], state["images"], SLOT_WEB)
        running = set(self.run("ps", "--status", "running", "--services").stdout.decode().split())
        if running - config["services"].keys():
            raise MaintenanceBlocked("У рабочего стека есть сервисы вне выбранного Compose.")
        required = (
            {"edge-proxy"}
            if post_switch_retry
            else {"edge-proxy", *self._slot_services(state["slot"], SLOT_WEB)}
        )
        if not required.issubset(running):
            raise MaintenanceBlocked("Live-прокси или веб-слот активного релиза не работает.")
        if (
            set(self._slot_services(other, SLOT_BACKGROUND)) & running
            and operation["phase"] not in {
                "switching", "old_background_stopped", "background_started",
                "committing", "rolling_back",
            }
        ):
            raise MaintenanceBlocked("Параллельный live-деплой уже запущен.")

        if operation["phase"] in {"rolling_back", "switching"}:
            # A switching target web may be DOWN; roll back routes without stopping it.
            self._rollback_live(state, operation)
        self._release_drained_slot(state)
        self.state_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        write_json(self._operation_path, operation)

        if operation["phase"] in {"prepare", "web_started"}:
            if operation["phase"] == "prepare":
                self.run("pull", *self._slot_services(other))
                self.backup("postgres", "gameclub", "gameclub", directory=self._live_backups)
                self.backup("steam-guest-postgres", "steam_guest", "steam_guest", directory=self._live_backups)
            try:
                if operation["phase"] == "prepare":
                    self.run(
                        "up", "-d", "--no-deps", "--pull", "never", "--wait", "--wait-timeout", "180",
                        *self._slot_services(other, SLOT_WEB),
                    )
                    operation["phase"] = "web_started"
                    write_json(self._operation_path, operation)
                self._slot_ready(other, release_id)
                self._proxy_require_ready(other)
            except Exception as error:
                self.run("stop", "--timeout", "30", *self._slot_services(other, SLOT_WEB))
                operation["phase"] = "failed_ready"
                write_json(self._operation_path, operation)
                if isinstance(error, MaintenanceBlocked):
                    raise
                raise MaintenanceBlocked("Новый слот не прошёл проверку готовности.") from None
            operation["sessions"] = sorted(self._active_session_ids())
            write_json(self._operation_path, operation)

        try:
            if operation["phase"] in {"prepare", "web_started"}:
                operation["phase"] = "switching"
                write_json(self._operation_path, operation)
                self.proxy_switch(other)
                operation["phase"] = "switched"
                write_json(self._operation_path, operation)
            if operation["phase"] in {"switched", "old_background_stopped"}:
                if operation["phase"] == "switched":
                    self.run(
                        "stop", "--timeout", "120",
                        *self._slot_services(operation["from_slot"], SLOT_BACKGROUND),
                    )
                    operation["phase"] = "old_background_stopped"
                    write_json(self._operation_path, operation)
                self.run(
                    "up", "-d", "--no-deps", "--pull", "never",
                    *self._slot_services(other, SLOT_BACKGROUND),
                )
                background_running = set(
                    self.run("ps", "--status", "running", "--services").stdout.decode().split()
                )
                if not set(self._slot_services(other, SLOT_BACKGROUND)).issubset(background_running):
                    raise MaintenanceBlocked("Фоновые обработчики нового слота не запущены.")
                self._background_ready()
                operation["phase"] = "background_started"
                write_json(self._operation_path, operation)
            self._verify_sessions(operation.get("sessions") or [])
            smoke()
            self._verify_live_alive(other, release_id)
        except Exception as error:
            self._rollback_live(state, operation, error)
        return self._finish_live_switch(state, operation)
