"""Compatibility metadata derived from the server release repository."""

import re
from pathlib import Path

REVISION = r"[A-Za-z0-9_.-]{1,128}"
TOPIC = r"v2\.[a-z0-9-]+"
REVISION_LINE = re.compile(rf"""^revision(?:\s*:\s*[^=\n]+)?\s*=\s*["']([^"']*)["']""", re.M)
DOWN_LINE = re.compile(r"^down_revision(?:\s*:\s*[^=\n]+)?\s*=\s*(.*(?:\n[ \t].*)*)", re.M)
QUOTED = re.compile(r"""["']([^"']*)["']""")
TOPIC_OPTION = re.compile(r"--topic\s+(v2\.[a-z0-9-]+)")
PROTOCOL = re.compile(r'"backend_protocol"\s*:\s*(\d+)')
KEYS = {"backendProtocol", "databaseRevision", "v2Topics", "ciVerified"}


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


def compute_compatibility(repository: Path) -> dict:
    value = {
        "backendProtocol": _backend_protocol(repository),
        "databaseRevision": _head_revision(repository),
        "v2Topics": _v2_topics(repository),
        "ciVerified": True,
    }
    validate_compatibility(value)
    return value


def validate_compatibility(value: object) -> None:
    if not isinstance(value, dict) or set(value) != KEYS:
        raise ValueError("Invalid compatibility metadata")
    protocol, revision, topics = value["backendProtocol"], value["databaseRevision"], value["v2Topics"]
    valid = (
        type(protocol) is int and 1 <= protocol <= 1000
        and isinstance(revision, str) and re.fullmatch(REVISION, revision) is not None
        and isinstance(topics, list) and 1 <= len(topics) <= 64
        and all(isinstance(topic, str) and re.fullmatch(TOPIC, topic) is not None for topic in topics)
        and topics == sorted(set(topics))
        and value["ciVerified"] is True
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
        validate_compatibility(server.get("compatibility"))
        servers.append(server["compatibility"])
        clients.append(bundle.get("client"))
    if servers[0]["databaseRevision"] != servers[1]["databaseRevision"]:
        raise ValueError("Live deployment requires unchanged database revision")
    if servers[0]["v2Topics"] != servers[1]["v2Topics"]:
        raise ValueError("Live deployment requires unchanged V2 topics")
    steam_key = "HUBSHELL_STEAM_GUEST_IMAGE"
    images = (previous["server"].get("images"), next["server"].get("images"))
    if (
        not all(isinstance(items, dict) and steam_key in items for items in images)
        or images[0][steam_key] != images[1][steam_key]
    ):
        # Steam Guest runs DDL and a background worker on start, so a digest change needs separate approval.
        raise ValueError("Live deployment requires unchanged steam guest image")
    old, new = _range(clients[0]), _range(clients[1])
    if not (old[0] <= servers[1]["backendProtocol"] <= old[1] and new[0] <= servers[0]["backendProtocol"] <= new[1]):
        raise ValueError("Live deployment requires compatible backend protocol")
