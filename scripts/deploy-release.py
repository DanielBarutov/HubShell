"""Run/resume one coordinated HubShell delivery on the TrueNAS Docker host."""

from __future__ import annotations

import argparse
import datetime
import fcntl
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

from cd_http import JsonApi, persist_images
from client_release import download_release, gui_component, release_id
from client_update_cd import advance, save_report, write_json
from server_compatibility import validate_live_pair
from server_deployment import (
    LIVE_FLAG,
    LIVE_STAGE,
    ComposeServer,
    MaintenanceBlocked,
    active_session_ids,
    ensure_no_unfinished_migrations,
)

PREFIX = "/api/v1/client-updates"


def latest_release() -> str:
    request = urllib.request.Request(
        "https://api.github.com/repos/DanielBarutov/HubShell/releases/latest",
        headers={"User-Agent": "HubShell-CD/1", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read(65537)
        if len(data) > 65536:
            raise ValueError("GitHub release metadata exceeds size limit")
        return release_id(json.loads(data)["tag_name"])


def select_release(root: Path, requested: str | None) -> str:
    cursor = root / "active-release.json"
    previous = None
    unfinished = False
    if cursor.exists():
        previous = release_id(json.loads(cursor.read_bytes())["release_id"])
        report_path = root / previous / "report.json"
        saved = json.loads(report_path.read_bytes()) if report_path.exists() else {}
        unfinished = not (saved.get("success") is True and saved.get("phase") == "completed")
    if unfinished:
        if requested is not None and release_id(requested) != previous:
            raise ValueError("Finish the active release before selecting another one")
        return previous
    chosen = release_id(requested) if requested is not None else latest_release()
    write_json(cursor, {"release_id": chosen})
    return chosen


def run_delivery(api, server, dockhand, bundle: dict, job: Path, timeout: float) -> dict:
    target = bundle["client"]
    target_sha256 = gui_component(target)["sha256"]
    state_path = job / "job.json"
    if state_path.exists():
        state = json.loads(state_path.read_bytes())
        if (state["release_id"], state["executable_sha256"]) != (
            target["releaseId"],
            target_sha256,
        ):
            raise ValueError("Existing CD job belongs to different release content")
    else:
        state = {
            "operation_id": str(uuid.uuid4()),
            "release_id": target["releaseId"],
            "executable_sha256": target_sha256,
            "deployment_id": None,
        }
        write_json(state_path, state)
    value = None
    deadline = time.monotonic() + timeout

    def require_match(current):
        if any(
            current[key] != state[key]
            for key in ("operation_id", "release_id", "executable_sha256")
        ):
            raise ValueError("Backend deployment does not match the saved CD job")
        if state["deployment_id"] and current["id"] != state["deployment_id"]:
            raise ValueError("Backend returned another deployment")

    def post(action):
        changed = api.request("POST", f"{PREFIX}/{state['deployment_id']}/{action}", {})
        require_match(changed)
        return changed

    def update_server(current):
        def smoke():
            health = api.request("GET", "/health/ready")
            if health.get("status") != "ready":
                raise ValueError("Backend is not ready after the server stage")
            restored = api.request("GET", f"{PREFIX}/{state['deployment_id']}")
            require_match(restored)
            if restored["phase"] != "preparing" or restored["round_id"] != current["round_id"]:
                raise ValueError("The durable preparation barrier did not survive server update")

        server.update(current, smoke)
        persist_images(dockhand, bundle["server"]["images"])

    try:
        if state["deployment_id"] is None:
            value = api.request(
                "POST",
                PREFIX,
                {key: state[key] for key in ("operation_id", "release_id", "executable_sha256")},
            )
            require_match(value)
            state["deployment_id"] = str(uuid.UUID(value["id"]))
            write_json(state_path, state)
        while True:
            value = api.request("GET", f"{PREFIX}/{state['deployment_id']}")
            require_match(value)
            now = datetime.datetime.now(datetime.UTC)
            summary = save_report(job, value, now)
            if value["phase"] in {"failed", "completed"}:
                return summary
            if time.monotonic() >= deadline:
                raise TimeoutError("CD timed out; the backend deployment remains active")
            changed = advance(value, post, update_server, now)
            if changed != value:
                value = changed
                save_report(job, value, datetime.datetime.now(datetime.UTC))
            else:
                time.sleep(min(5, max(0, deadline - time.monotonic())))
    except BaseException as error:
        if value is not None:
            save_report(job, value, datetime.datetime.now(datetime.UTC), type(error).__name__)
        write_json(job / "job-error.json", {"error": type(error).__name__, **state})
        raise


MIRROR_FORMAT = (
    '{{range .Mounts}}{{if eq .Destination "/var/lib/hubshell/client-releases"}}'
    "{{.Source}}{{end}}{{end}}"
)


def mirror_directory() -> Path:
    for name in (
        "hubshell-backend-http-1",
        "hubshell-backend-http-a-1",
        "hubshell-backend-http-b-1",
    ):
        try:
            result = subprocess.run(
                ["docker", "inspect", name, "--format", MIRROR_FORMAT],
                check=True,
                capture_output=True,
                text=True,
            )
        except (subprocess.CalledProcessError, OSError):
            continue
        path = Path(result.stdout.strip())
        if path.is_absolute() and path.is_dir() and not path.is_symlink():
            return path
    raise ValueError("Run CD on the Docker host with access to the release volume mountpoint")


def checkout_release(repository: Path, commit: str) -> None:
    if not re.fullmatch("[a-f0-9]{40}", commit):
        raise ValueError("Invalid signed release commit")

    def git(*args):
        return subprocess.run(
            ["git", *args], cwd=repository, check=True, capture_output=True, text=True, timeout=120
        ).stdout.strip()

    if git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("CD refuses to replace a dirty repository checkout")
    if git("rev-parse", "HEAD") == commit:
        return
    origin = git("remote", "get-url", "origin").removesuffix(".git").lower()
    if origin != "https://github.com/danielbarutov/hubshell":
        raise ValueError("CD checkout must use the approved GitHub origin")
    git("fetch", "--no-tags", "origin", commit)
    git("checkout", "--detach", commit)
    if git("rev-parse", "HEAD") != commit:
        raise ValueError("Checkout does not match the signed release commit")


def deploy_independent(args, root: Path) -> None:
    ensure_no_unfinished_migrations(root)
    version = release_id(args.release_id)
    bundle = download_release(version, mirror_directory(), args.public_key)
    if version != f"commit-{bundle['server']['commit']}":
        raise ValueError("Signed release does not match the requested commit.")
    gui_component(bundle["client"])
    repository = Path(__file__).resolve().parents[1]
    checkout_release(repository, bundle["server"]["commit"])
    images = bundle["server"]["images"]
    job = root / version
    if job.is_symlink():
        raise ValueError("CD job cannot be a symlink")
    job.mkdir(exist_ok=True, mode=0o700)
    api = JsonApi(args.backend, args.token_file, refresh=True)

    def smoke():
        if api.request("GET", "/health/ready").get("status") != "ready":
            raise ValueError("Backend не готов после деплоя.")
        reported = (
            server.run("exec", "-T", "backend-http", "printenv", "GAMECLUB_SERVER_RELEASE_ID")
            .stdout.decode()
            .strip()
        )
        if reported != version:
            raise MaintenanceBlocked("Рабочий backend не соответствует выбранному выпуску.")

    server = ComposeServer(repository, args.env_file, job, images)
    report = job / "server-stage.json"
    if report.exists():
        try:
            saved = json.loads(report.read_bytes())
        except (ValueError, OSError, RecursionError, TypeError, AttributeError):
            raise ValueError("Ранее сохранённый отчёт не соответствует релизу.") from None
        if (
            not isinstance(saved, dict)
            or saved.get("ready") is not True
            or saved.get("backup_restore_verified") is not True
            or saved.get("images") != images
            or saved.get("live") is True
        ):
            raise ValueError("Ранее сохранённый отчёт не соответствует релизу.")
        smoke()
    else:
        # New dumps are required after any failure that restored the previous services.
        backups = job / "backups"
        if backups.exists() and not (job / "migration-started.json").exists():
            backups.rename(job / ("backups-aborted-" + uuid.uuid4().hex))
        server.update_idle(smoke)
    persist_images(JsonApi(args.dockhand, args.dockhand_token_file), images)
    subprocess.run(
        [
            sys.executable,
            str(repository / "scripts/sync-client-release.py"),
            "--public-key",
            str(args.public_key),
            "--job-root",
            str(root / "client-sync"),
            "--backend",
            args.backend,
            "--token-file",
            str(args.token_file),
            "--expected-release-id",
            version,
        ],
        check=True,
    )
    print(f"Развёрнут и назначен выпуск {version}")


def _live_report_matches(state: dict, saved: dict, version: str, images: dict) -> bool:
    if not isinstance(saved, dict) or not isinstance(state, dict):
        return False
    return (
        state.get("release_id") == version
        and state.get("slot") in {"a", "b"}
        and state.get("slot") == saved.get("slot")
        and state.get("images") == images == saved.get("images")
        and saved.get("release_id") == version
        and saved.get("live") is True
        and saved.get("ready") is True
    )


def deploy_live(args, root: Path, *, prepare: bool = False) -> None:
    version = release_id(args.release_id)
    state_path = root / "live-state.json"
    operation_path = root / "live-operation.json"
    unfinished_operation = "Незавершённая live-операция не соответствует активному слоту."
    operation = None
    job = root / version
    repository = Path(__file__).resolve().parents[1]
    maintenance = False
    resume_prepared = False
    resume_finalizing = False
    resume_rolling_back = False
    resume_committing = False
    if prepare:
        allow_live_job = None
        if state_path.exists():
            try:
                state = json.loads(state_path.read_bytes())
            except (ValueError, OSError, RecursionError):
                raise MaintenanceBlocked("Live-слот уже подготовлен.") from None
            if (
                not isinstance(state, dict)
                or not isinstance(state.get("slot"), str)
                or state["slot"] not in {"a", "b"}
                or not isinstance(state.get("release_id"), str)
                or state["release_id"] != version
                or not isinstance(state.get("images"), dict)
            ):
                raise MaintenanceBlocked("Live-слот уже подготовлен.")
            resume_prepared = True
            allow_live_job = job
        ensure_no_unfinished_migrations(root, allow_live_job=allow_live_job)
    else:
        ensure_no_unfinished_migrations(root)
    if os.environ.get(LIVE_FLAG) != "1":
        raise MaintenanceBlocked("Live-деплой выключен.")
    if prepare and operation_path.exists():
        try:
            pending = json.loads(operation_path.read_bytes())
        except (ValueError, OSError, RecursionError):
            raise MaintenanceBlocked("Незавершённая live-операция требует завершения через --live.") from None
        if not isinstance(pending, dict) or pending.get("phase") != "completed":
            raise MaintenanceBlocked("Незавершённая live-операция требует завершения через --live.")
    if prepare:
        bundle = download_release(version, mirror_directory(), args.public_key)
    else:
        if not state_path.exists():
            raise MaintenanceBlocked("Live-слот не подготовлен.")
        try:
            state = json.loads(state_path.read_bytes())
        except (ValueError, OSError, RecursionError):
            raise MaintenanceBlocked("Некорректное состояние live-слота.") from None
        if (
            not isinstance(state, dict)
            or not isinstance(state.get("slot"), str)
            or state["slot"] not in {"a", "b"}
            or not isinstance(state.get("images"), dict)
            or not isinstance(state.get("release_id"), str)
        ):
            raise MaintenanceBlocked("Некорректное состояние live-слота.")
        try:
            previous = release_id(state["release_id"])
        except ValueError:
            raise MaintenanceBlocked("Некорректное состояние live-слота.") from None
        if operation_path.exists():
            invalid_operation = "Некорректный журнал live-операции."
            try:
                operation = json.loads(operation_path.read_bytes())
            except (ValueError, OSError, RecursionError):
                raise MaintenanceBlocked(invalid_operation) from None
            if (
                not isinstance(operation, dict)
                or not isinstance(operation.get("phase"), str)
                or not isinstance(operation.get("release_id"), str)
                or operation["phase"] not in {
                    "prepare", "web_started", "failed_ready", "switching", "switched",
                    "old_background_stopped", "background_started", "committing",
                    "rolling_back", "rolled_back", "completed",
                }
            ):
                raise MaintenanceBlocked(invalid_operation)
            if operation["phase"] in {"committing", "rolling_back"}:
                if operation["release_id"] != version:
                    raise MaintenanceBlocked("Незавершённая live-операция другого выпуска.")
                from_slot, to_slot = operation.get("from_slot"), operation.get("to_slot")
                from_release = operation.get("from_release_id")
                if (
                    not isinstance(from_slot, str)
                    or not isinstance(to_slot, str)
                    or from_slot not in {"a", "b"}
                    or to_slot not in {"a", "b"}
                    or from_slot == to_slot
                    or not isinstance(from_release, str)
                    or from_release == version
                ):
                    raise MaintenanceBlocked(invalid_operation)
                try:
                    release_id(from_release)
                except ValueError:
                    raise MaintenanceBlocked(invalid_operation) from None
                switched = state["release_id"] == version and state["slot"] == to_slot
                pending = state["slot"] == from_slot and state["release_id"] == from_release
                if switched:
                    draining = state.get("draining")
                    if (
                        not isinstance(draining, dict)
                        or not isinstance(draining.get("slot"), str)
                        or draining["slot"] != from_slot
                        or not isinstance(draining.get("release_id"), str)
                        or draining["release_id"] != from_release
                    ):
                        raise MaintenanceBlocked(invalid_operation)
                    previous = from_release
                elif not pending:
                    raise MaintenanceBlocked(invalid_operation)
            elif operation["release_id"] != version and operation["phase"] not in {
                "completed", "rolled_back"
            }:
                raise MaintenanceBlocked("Незавершённая live-операция другого выпуска.")
        mirror = mirror_directory()
        previous_bundle = download_release(previous, mirror, args.public_key)
        bundle = download_release(version, mirror, args.public_key)
        resuming = bool(operation and operation.get("phase") not in {"completed", "rolled_back"})
        maintenance = not resuming and not active_session_ids(
            repository, args.env_file, previous_bundle["server"]["images"]
        )
        if not maintenance:
            try:
                validate_live_pair(previous_bundle, bundle)
            except ValueError as error:
                raise MaintenanceBlocked(str(error)) from None
    # shortcut: commit-addressed ids are checked against the signed commit; tag ids rely on signed releaseId.
    if version.startswith("commit-") and version != f"commit-{bundle['server']['commit']}":
        raise ValueError("Signed release does not match the requested commit.")
    gui_component(bundle["client"])
    images = bundle["server"]["images"]
    if job.is_symlink():
        raise ValueError("CD job cannot be a symlink")
    report = job / LIVE_STAGE
    if not prepare and operation is not None:
        if not isinstance(operation, dict):
            raise MaintenanceBlocked(unfinished_operation)
        phase = operation.get("phase")
        if phase == "rolling_back":
            if operation.get("release_id") == version:
                resume_rolling_back = True
        elif phase == "committing":
            if operation.get("release_id") == version and (
                (
                    state.get("release_id") == version
                    and state["slot"] == operation.get("to_slot")
                )
                or (
                    state.get("release_id") == operation.get("from_release_id")
                    and state["slot"] == operation.get("from_slot")
                )
            ):
                # shortcut: при committing live-stage.json может быть битым или отсутствовать; проверку выполняет update_live
                resume_committing = True
            else:
                raise MaintenanceBlocked(unfinished_operation)
    if resume_rolling_back or resume_committing or not report.exists():
        saved = {}
    else:
        try:
            saved = json.loads(report.read_bytes())
        except (ValueError, OSError, RecursionError):
            raise MaintenanceBlocked("Некорректный отчёт live-этапа.") from None
    if resume_prepared:
        if report.exists() and not _live_report_matches(state, saved, version, images):
            raise MaintenanceBlocked("Live-слот уже подготовлен.")
        resume_finalizing = not report.exists()
    elif (
        not prepare
        and not resume_rolling_back
        and not resume_committing
        and report.exists()
        and not _live_report_matches(state, saved, version, images)
    ):
        raise ValueError("Ранее сохранённый отчёт не соответствует активному слоту.")
    # shortcut: без готового отчёта фазу и журнал разбирает server.update_live при восстановлении
    if not prepare and not resume_rolling_back and not resume_committing and report.exists() and operation is not None:
        if operation.get("phase") != "completed":
            raise MaintenanceBlocked(unfinished_operation)
    checkout_release(repository, bundle["server"]["commit"])
    job.mkdir(exist_ok=True, mode=0o700)
    api = JsonApi(args.backend, args.token_file, refresh=True)

    def smoke():
        if api.request("GET", "/health/ready").get("status") != "ready":
            raise ValueError("Backend не готов после live-этапа.")

    server = ComposeServer(repository, args.env_file, job, images, live=True, state_root=root)
    try:
        if prepare:
            if resume_finalizing:
                server.finalize_prepared_live(version, smoke)
            elif resume_prepared:
                smoke()
            else:
                server.prepare_live(version, smoke)
        elif maintenance:
            server.maintenance_live(version, smoke)
        elif resume_rolling_back or resume_committing or not report.exists():
            server.update_live(version, smoke)
        else:
            smoke()
        if not prepare:
            try:
                current = json.loads(state_path.read_bytes())
            except (ValueError, OSError, RecursionError):
                raise MaintenanceBlocked("Некорректное состояние live-слота.") from None
            if not isinstance(current, dict):
                raise MaintenanceBlocked("Некорректное состояние live-слота.")
            try:
                current_report = json.loads(report.read_bytes()) if report.exists() else {}
            except (ValueError, OSError, RecursionError):
                raise MaintenanceBlocked("Некорректный отчёт live-этапа.") from None
            if not _live_report_matches(current, current_report, version, images):
                raise ValueError("Ранее сохранённый отчёт не соответствует активному слоту.")
            if resume_committing:
                try:
                    finished = json.loads(operation_path.read_bytes())
                except (ValueError, OSError, RecursionError):
                    raise MaintenanceBlocked(unfinished_operation) from None
                if not isinstance(finished, dict) or finished.get("phase") != "completed":
                    raise MaintenanceBlocked(unfinished_operation)
    except BaseException:
        report_path = job / "report.json"
        try:
            completed = report_path.exists() and json.loads(report_path.read_bytes()).get("success") is True
        except (ValueError, OSError, RecursionError, TypeError, AttributeError):
            completed = False
        if not completed:
            write_json(report_path, {"phase": "failed", "success": False, "live": True, "release_id": version})
        raise
    persist_images(JsonApi(args.dockhand, args.dockhand_token_file), images)
    subprocess.run(
        [
            sys.executable,
            str(repository / "scripts/sync-client-release.py"),
            "--public-key",
            str(args.public_key),
            "--job-root",
            str(root / "client-sync"),
            "--backend",
            args.backend,
            "--token-file",
            str(args.token_file),
            "--expected-release-id",
            version,
            "--live-state",
            str(state_path),
        ],
        check=True,
    )
    write_json(job / "report.json", {"phase": "completed", "success": True, "live": True, "release_id": version})
    print(f"Развёрнут live-выпуск {version}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--release-id", help="Default: resume the active job, then GitHub latest release"
    )
    parser.add_argument("--independent", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--prepare-live", action="store_true")
    parser.add_argument("--public-key", type=Path, required=True)
    parser.add_argument("--job-root", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--backend", default="http://127.0.0.1:8100")
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--dockhand", required=True)
    parser.add_argument("--dockhand-token-file", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=7200)
    args = parser.parse_args()
    if sum((args.independent, args.live, args.prepare_live)) > 1:
        parser.error("--independent, --live and --prepare-live are mutually exclusive")
    for flag, enabled in (("--independent", args.independent), ("--live", args.live), ("--prepare-live", args.prepare_live)):
        if enabled and not args.release_id:
            parser.error(f"{flag} requires an explicit --release-id")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise ValueError("CD timeout must be positive")
    os.umask(0o077)
    root = args.job_root.resolve()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if root.stat().st_mode & 0o077:
        raise ValueError("CD job-root must be private (chmod 700)")
    lock_path = root / ".delivery.lock"
    descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("HubShell CD is already running")
            return 1 if (args.independent or args.live or args.prepare_live) else 0
        if args.env_file.is_symlink() or args.env_file.stat().st_mode & 0o077:
            raise ValueError("The stack env file must be private (chmod 600)")
        if not args.prepare_live:
            ensure_no_unfinished_migrations(root)
        if args.live:
            deploy_live(args, root)
            return 0
        if args.prepare_live:
            deploy_live(args, root, prepare=True)
            return 0
        if args.independent:
            deploy_independent(args, root)
            return 0
        version = select_release(root, args.release_id)
        bundle = download_release(version, mirror_directory(), args.public_key)
        repository = Path(__file__).resolve().parents[1]
        checkout_release(repository, bundle["client"]["commit"])
        job = root / version
        if job.is_symlink():
            raise ValueError("CD job cannot be a symlink")
        job.mkdir(exist_ok=True, mode=0o700)
        api = JsonApi(args.backend, args.token_file, refresh=True)
        dockhand = JsonApi(args.dockhand, args.dockhand_token_file)
        server = ComposeServer(repository, args.env_file, job, bundle["server"]["images"])
        summary = run_delivery(api, server, dockhand, bundle, job, args.timeout)
        print(
            f"{summary['phase']}: {summary['confirmed']}/{summary['total']} PCs; "
            f"report {job / 'report.json'}"
        )
        return 0 if summary["success"] else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except MaintenanceBlocked as error:
        print(error)
        raise SystemExit(3) from None
    except Exception as error:
        # No HTTP bodies, command stderr or credential values in cron/job logs.
        print(f"HubShell CD failed: {type(error).__name__}")
        raise SystemExit(1) from None
