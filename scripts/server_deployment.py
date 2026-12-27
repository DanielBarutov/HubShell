"""Controlled application-only Compose deployment with verified database backups."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import uuid
from pathlib import Path

from client_release import digest, validate_images
from client_update_cd import write_json
from server_compatibility import compute_compatibility


LIVE_FLAG = "HUBSHELL_LIVE_DEPLOY"
MIN_LIVE_FREE_BYTES = 5 * 1024**3
SLOT_WEB = ("backend-http", "backend-grpc", "frontend", "steam-guest-server")
SLOT_BACKGROUND = (
    "worker", "analytics-worker", "meter-worker", "scheduler",
    "v2-server-outbox", "v2-client-facts", "v2-confirmed-analytics",
)
PROXY_BACKENDS = ("http_slots", "frontend_slots", "grpc_slots", "steam_slots")
GRPC_HEALTH = (
    "import grpc; from gameclub.v1 import system_pb2, system_pb2_grpc; "
    "channel=grpc.insecure_channel('127.0.0.1:51051'); "
    "result=system_pb2_grpc.SystemServiceStub(channel).GetHealth("
    "system_pb2.HealthRequest(),timeout=10); "
    "assert result.status == 'ok' and result.service == 'gameclub-backend'"
)


class MaintenanceBlocked(ValueError):
    """An actionable refusal with a fixed, safe-to-log message."""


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

    def backup(self, service: str, user: str, database: str) -> None:
        backups = self.job / "backups"
        backups.mkdir(exist_ok=True, mode=0o700)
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
        migration_started = self.job / "migration-started.json"
        if require_idle and migration_started.exists():
            raise MaintenanceBlocked("Предыдущая миграция требует ручной проверки перед повтором.")
        try:
            self.run("stop", "--timeout", "30", *services)
            if require_idle:
                self._require_idle()
            self.backup("postgres", "gameclub", "gameclub")
            self.backup("steam-guest-postgres", "steam_guest", "steam_guest")
            if require_idle:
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

    def _env_sha256(self) -> str:
        return hashlib.sha256(self.env_file.read_bytes()).hexdigest()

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
        }
        expected = {
            **{role: role_images[role] for role in SLOT_WEB},
            "backend-migrate": "HUBSHELL_BACKEND_IMAGE",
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

    def _ensure_no_unfinished_migration(self) -> None:
        markers = [
            *self.state_root.glob("*/migration-started.json"),
            self.state_root / "migration-started.json",
            self.job / "migration-started.json",
        ]
        if any(
            marker.exists() and not marker.with_name("server-stage.json").exists()
            for marker in markers
        ):
            raise MaintenanceBlocked("Незавершённая миграция требует ручной проверки.")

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

    def proxy_active_sessions(self, slot: str) -> int:
        text = self.proxy_control("show stat")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not lines or not lines[0].startswith("#"):
            raise MaintenanceBlocked("Не удалось проверить соединения старого слота.")
        try:
            header = [item.strip() for item in lines[0].lstrip("#").split(",")]
            pxname, svname, scur = (
                header.index("pxname"),
                header.index("svname"),
                header.index("scur"),
            )
            total = 0
            for line in lines[1:]:
                if line.startswith("#"):
                    continue
                fields = [item.strip() for item in line.split(",")]
                if fields[pxname] in PROXY_BACKENDS and fields[svname] == f"slot-{slot}":
                    total += int(fields[scur] or "0")
            return total
        except (ValueError, IndexError):
            raise MaintenanceBlocked("Не удалось проверить соединения старого слота.") from None

    def proxy_switch(self, slot: str) -> None:
        self._require_live_enabled()
        other = "b" if slot == "a" else "a"
        for backend in PROXY_BACKENDS:
            self.proxy_control(f"set server {backend}/slot-{slot} weight 100")
            self.proxy_control(f"set server {backend}/slot-{other} weight 0")
        self.run(
            "exec",
            "-T",
            "edge-proxy",
            "sh",
            "-c",
            f"printf '%s' '{slot}' > /etc/haproxy/live/active",
        )

    def _slot_ready(self, slot: str, release_id: str) -> None:
        try:
            release = self.run(
                "exec", "-T", f"backend-http-{slot}", "printenv", "GAMECLUB_SERVER_RELEASE_ID"
            )
            if release.stdout.decode().strip() != release_id:
                raise ValueError("release mismatch")
            checks = (
                (f"backend-http-{slot}", "python", "-c",
                 "import urllib.request; "
                 "r=urllib.request.urlopen('http://127.0.0.1:8100/health/ready', timeout=5); "
                 "assert r.status == 200"),
                (f"backend-grpc-{slot}", "python", "-c", GRPC_HEALTH),
                (f"frontend-{slot}", "wget", "--quiet", "--spider", "http://127.0.0.1/"),
                (f"steam-guest-server-{slot}", "curl", "--fail", "--silent",
                 "http://127.0.0.1:8200/health/live"),
            )
            for service, *command in checks:
                result = self.run("exec", "-T", service, *command)
                if result.stdout.strip():
                    raise ValueError("unexpected output")
        except Exception:
            raise MaintenanceBlocked("Новый слот не прошёл проверку готовности.") from None

    def prepare_live(self, release_id: str, smoke) -> dict:
        self._require_live_enabled()
        config = self._load_config()
        self._validate_live_config(config)
        if self._live_state_path.exists():
            raise MaintenanceBlocked("Live-слот уже подготовлен.")
        self._ensure_no_unfinished_migration()

        slot_services = set(self._slot_services("a")) | set(self._slot_services("b"))
        running = set(self.run("ps", "--status", "running", "--services").stdout.decode().split())
        if "edge-proxy" in running or running & slot_services:
            raise MaintenanceBlocked("Live-прокси или слоты уже работают.")
        if running - config["services"].keys():
            raise MaintenanceBlocked("У рабочего стека есть сервисы вне выбранного Compose.")
        if not {"backend-http", "backend-grpc"}.issubset(running):
            raise MaintenanceBlocked("Исходный backend должен работать перед обновлением.")
        self._require_resources()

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
            self.backup("postgres", "gameclub", "gameclub")
            self.backup("steam-guest-postgres", "steam_guest", "steam_guest")
            write_json(self.job / "migration-started.json", {"images": self.images, "live": True})
        except Exception:
            self.run("start", *(name for name in legacy if name in running))
            raise

        self.run("run", "--rm", "--no-deps", "backend-migrate")
        compatibility = compute_compatibility(self.repository)
        revision = self._db_revision()
        if revision != compatibility["databaseRevision"]:
            raise MaintenanceBlocked("Ревизия БД не совпадает с целевым образом.")

        slot_a = self._slot_services("a")
        try:
            self.run(
                "run", "--rm", "--no-deps", "--entrypoint", "sh", "edge-proxy",
                "-c", "printf '%s' 'a' > /etc/haproxy/live/active",
            )
            self.run(
                "up", "-d", "--no-deps", "--pull", "never",
                "--wait", "--wait-timeout", "180", "edge-proxy", *slot_a,
            )
            self._slot_ready("a", release_id)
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
            "infra_images": self._infra_images(config),
            "topics": compatibility["v2Topics"],
            "db_revision": revision,
            "draining": None,
        }
        self.state_root.mkdir(parents=True, exist_ok=True)
        write_json(self._live_state_path, state)
        write_json(
            self.job / "server-stage.json",
            {
                "release_id": release_id, "images": self.images, "backup_restore_verified": True,
                "ready": True, "live": True, "slot": "a",
            },
        )
        return state
