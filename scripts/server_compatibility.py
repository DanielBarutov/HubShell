"""Compatibility metadata derived from the server release repository."""

import hashlib
import re
from pathlib import Path

REVISION = r"[A-Za-z0-9_.-]{1,128}"
TOPIC = r"v2\.[a-z0-9-]+"
SCHEMA_HASH = r"[a-f0-9]{64}"
STEAM_GUEST_SCHEMA = "steam-guest/src/HubShell.SteamGuest.Server/PostgresGuestAccountStore.cs"
REVISION_LINE = re.compile(rf"""^revision(?:\s*:\s*[^=\n]+)?\s*=\s*["']([^"']*)["']""", re.M)
DOWN_LINE = re.compile(r"^down_revision(?:\s*:\s*[^=\n]+)?\s*=\s*(.*(?:\n[ \t].*)*)", re.M)
QUOTED = re.compile(r"""["']([^"']*)["']""")
TOPIC_OPTION = re.compile(r"--topic\s+(v2\.[a-z0-9-]+)")
PROTOCOL = re.compile(r'"backend_protocol"\s*:\s*(\d+)')
REQUIRED_KEYS = {"backendProtocol", "databaseRevision", "v2Topics"}
KEYS = REQUIRED_KEYS | {"ciVerified", "steamGuestSchema"}


def _head_revision(repository: Path) -> str:
    revisions, parents = set(), set()
    for path in sorted((repository / "backend/alembic/versions").glob("*.py")):
        source = path.read_text()
        revision = REVISION_LINE.search(source)
        down = DOWN_LINE.search(source)
        if revision is None or down is None:
            raise ValueError("Invalid migration revision")
        value, expression = revision.group(1), down.group(1)
        references = QUOTED.findall(expression)
        if (
            re.fullmatch(REVISION, value) is None
            or value in revisions
            or (not references and "None" not in expression.replace(" ", ""))
            or any(re.fullmatch(REVISION, ref) is None for ref in references)
        ):
            raise ValueError("Invalid migration revision")
        revisions.add(value)
        parents.update(references)
    heads = revisions - parents
    if len(heads) != 1:
        raise ValueError("Repository has no unique Alembic head")
    return next(iter(heads))


def _v2_topics(repository: Path) -> list[str]:
    topics = sorted(set(TOPIC_OPTION.findall((repository / "compose.deploy.yml").read_text())))
    if not topics:
        raise ValueError("Deployment compose has no V2 topics")
    return topics


def _backend_protocol(repository: Path) -> int:
    source = (
        repository / "backend/src/gameclub_backend/modules/client_updates/application/service.py"
    ).read_text()
    values = {int(match) for match in PROTOCOL.findall(source)}
    if len(values) != 1 or not 1 <= next(iter(values)) <= 1000:
        raise ValueError("Backend protocol is invalid")
    return next(iter(values))


def _steam_guest_schema(repository: Path) -> str:
    path = repository / STEAM_GUEST_SCHEMA
    if not path.is_file() or not path.stat().st_size:
        raise ValueError("Steam guest schema is missing or empty")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compute_compatibility(repository: Path) -> dict:
    value = {
        "backendProtocol": _backend_protocol(repository),
        "databaseRevision": _head_revision(repository),
        "v2Topics": _v2_topics(repository),
        "ciVerified": True,
        "steamGuestSchema": _steam_guest_schema(repository),
    }
    validate_compatibility(value)
    return value


def validate_compatibility(value: object, *, require_live: bool = False) -> None:
    if not isinstance(value, dict) or not REQUIRED_KEYS <= set(value) or not set(value) <= KEYS:
        raise ValueError("Invalid compatibility metadata")
    ci_verified, schema = value.get("ciVerified"), value.get("steamGuestSchema")
    schema_valid = isinstance(schema, str) and re.fullmatch(SCHEMA_HASH, schema) is not None
    if require_live and ci_verified is not True:
        raise ValueError("Live deployment requires signed CI verification")
    if require_live and not schema_valid:
        raise ValueError("Live deployment requires steam guest schema")
    protocol, revision, topics = value["backendProtocol"], value["databaseRevision"], value["v2Topics"]
    valid = (
        type(protocol) is int and 1 <= protocol <= 1000
        and isinstance(revision, str) and re.fullmatch(REVISION, revision) is not None
        and isinstance(topics, list) and 1 <= len(topics) <= 64
        and all(isinstance(topic, str) and re.fullmatch(TOPIC, topic) is not None for topic in topics)
        and topics == sorted(set(topics))
        and ("ciVerified" not in value or ci_verified is True)
        and ("steamGuestSchema" not in value or schema_valid)
    )
    if not valid:
        raise ValueError("Invalid compatibility metadata")


def _range(client: object) -> tuple[int, int]:
    low = client.get("minBackendProtocol") if isinstance(client, dict) else None
    high = client.get("maxBackendProtocol") if isinstance(client, dict) else None
    if type(low) is not int or type(high) is not int or not 1 <= low <= high:
        raise ValueError("Live deployment requires compatible backend protocol")
    return low, high


def validate_live_pair(previous: dict, next: dict) -> None:
    servers, clients = [], []
    for bundle in (previous, next):
        server = bundle.get("server") if isinstance(bundle, dict) else None
        if not isinstance(server, dict) or type(server.get("schemaVersion")) is not int or server["schemaVersion"] != 2:
            raise ValueError("Live deployment requires signed compatibility metadata")
        validate_compatibility(server.get("compatibility"), require_live=True)
        servers.append(server["compatibility"])
        clients.append(bundle.get("client"))
    if servers[0]["databaseRevision"] != servers[1]["databaseRevision"]:
        raise ValueError("Live deployment requires unchanged database revision")
    if servers[0]["v2Topics"] != servers[1]["v2Topics"]:
        raise ValueError("Live deployment requires unchanged V2 topics")
    # Steam Guest image is rebuilt each release; its embedded DDL schema is the compatibility boundary.
    if servers[0]["steamGuestSchema"] != servers[1]["steamGuestSchema"]:
        raise ValueError("Live deployment requires compatible steam guest schema")
    old, new = _range(clients[0]), _range(clients[1])
    if not (old[0] <= servers[1]["backendProtocol"] <= old[1] and new[0] <= servers[0]["backendProtocol"] <= new[1]):
        raise ValueError("Live deployment requires compatible backend protocol")
