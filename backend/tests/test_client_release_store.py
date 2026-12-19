"""Pinned signing key and immutable archive verification before release assignment."""

import copy
import hashlib
import json
import zipfile

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.client_updates.infrastructure.releases import LocalClientReleaseStore

COMPONENT_CONTENTS = {
    "HubShell.exe": b"test gui executable",
    "HubShell.Watchdog.exe": b"test watchdog executable",
}


def default_components():
    return [
        {
            "name": "gui",
            "fileName": "HubShell.exe",
            "sha256": hashlib.sha256(COMPONENT_CONTENTS["HubShell.exe"]).hexdigest(),
            "bytes": len(COMPONENT_CONTENTS["HubShell.exe"]),
            "protocol": 1,
            "minPeerProtocol": 1,
            "maxPeerProtocol": 1,
        },
        {
            "name": "watchdog",
            "fileName": "HubShell.Watchdog.exe",
            "sha256": hashlib.sha256(COMPONENT_CONTENTS["HubShell.Watchdog.exe"]).hexdigest(),
            "bytes": len(COMPONENT_CONTENTS["HubShell.Watchdog.exe"]),
            "protocol": 1,
            "minPeerProtocol": 1,
            "maxPeerProtocol": 1,
        },
    ]


def signed_release(
    root,
    release_id="signed-v1",
    *,
    components=None,
    archive_entries=None,
    **overrides,
):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = root / "trusted.pem"
    public_key.write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    directory = root / release_id
    directory.mkdir()
    if components is None:
        components = default_components()
    if archive_entries is None:
        archive_entries = [
            (name, COMPONENT_CONTENTS[name]) for name in ("HubShell.exe", "HubShell.Watchdog.exe")
        ]
    archive = directory / "HubShell.zip"
    with zipfile.ZipFile(archive, "w") as output:
        for name, contents in archive_entries:
            output.writestr(name, contents)
    value = {
        "schemaVersion": 2,
        "releaseId": release_id,
        "commit": "a" * 40,
        "runtime": "win-x64",
        "components": components,
        "archiveBytes": archive.stat().st_size,
        "archiveSha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "minBackendProtocol": 1,
        "maxBackendProtocol": 1,
        "minUpdaterProtocol": 2,
        "maxUpdaterProtocol": 2,
        **overrides,
    }
    manifest = json.dumps(value).encode()
    (directory / "release.json").write_bytes(manifest)
    (directory / "release.json.sig").write_bytes(
        key.sign(manifest, padding.PKCS1v15(), hashes.SHA256())
    )
    metadata = dict(value)
    if isinstance(components, list):
        gui = next(
            (
                component
                for component in components
                if isinstance(component, dict) and component.get("name") == "gui"
            ),
            None,
        )
        if gui is not None and isinstance(gui.get("sha256"), str):
            metadata["executableSha256"] = gui["sha256"]
    return metadata, LocalClientReleaseStore(str(root), str(public_key))


async def test_release_store_verifies_signature_and_archive(tmp_path):
    """Полный пакет с закреплённой подписью возвращает хеш GUI-компонента."""
    metadata, store = signed_release(tmp_path)
    gui = next(component for component in metadata["components"] if component["name"] == "gui")
    the_watchdog = next(
        component for component in metadata["components"] if component["name"] == "watchdog"
    )
    result = await store.executable_hash("signed-v1")
    assert result == gui["sha256"]
    assert result != the_watchdog["sha256"]


async def test_fixture_alias_is_not_in_signed_manifest_and_store_uses_gui_component(tmp_path):
    """Алиас фикстуры не попадает в подписанный release.json и не участвует в проверке."""
    metadata, store = signed_release(tmp_path)
    signed = json.loads((tmp_path / "signed-v1" / "release.json").read_bytes())
    gui = next(component for component in signed["components"] if component["name"] == "gui")
    assert metadata["executableSha256"] == gui["sha256"]
    assert "executableSha256" not in signed
    assert not {"executableName", "executableBytes", "executableSha256"} & set(signed)
    assert await store.executable_hash("signed-v1") == gui["sha256"]


@pytest.mark.parametrize("name", ["release.json", "release.json.sig", "HubShell.zip"])
async def test_release_store_rejects_tampered_files(tmp_path, name):
    """Подмена описания, подписи или архива запрещает назначение выпуска."""
    _, store = signed_release(tmp_path)
    path = tmp_path / "signed-v1" / name
    path.write_bytes(path.read_bytes() + b"tampered")
    with pytest.raises(ApplicationError, match="verification failed"):
        await store.executable_hash("signed-v1")


@pytest.mark.parametrize(
    "changes",
    [
        {"minBackendProtocol": 2, "maxBackendProtocol": 1},
        {"minUpdaterProtocol": 0},
        {"maxUpdaterProtocol": 0},
        {"archiveSha256": "a" * 64},
        {"archiveBytes": 1},
        {"releaseId": "another-release"},
        {"runtime": "linux-x64"},
        {"schemaVersion": 1},
        {"commit": "bad"},
    ],
)
async def test_release_store_rejects_signed_but_invalid_metadata(tmp_path, changes):
    """Даже подписанный пакет нельзя назначить при неверных метаданных или протоколах."""
    _, store = signed_release(tmp_path, **changes)
    with pytest.raises(ApplicationError, match="verification failed"):
        await store.executable_hash("signed-v1")


COMPONENT_MUTATIONS = [
    ("empty_components", lambda components: components.clear()),
    ("duplicate_component", lambda components: components.append(copy.deepcopy(components[0]))),
    ("unknown_component", lambda components: components[0].update(name="server")),
    ("wrong_file_name", lambda components: components[0].update(fileName="Other.exe")),
    ("wrong_component_hash", lambda components: components[0].update(sha256="0" * 64)),
    ("wrong_component_bytes", lambda components: components[0].update(bytes=1)),
    ("zero_component_protocol", lambda components: components[0].update(protocol=0)),
    (
        "invalid_peer_range",
        lambda components: components[0].update(minPeerProtocol=2, maxPeerProtocol=1),
    ),
    (
        "gui_requires_missing_peer_protocol",
        lambda components: components[0].update(minPeerProtocol=2, maxPeerProtocol=2),
    ),
    (
        "watchdog_requires_missing_gui_protocol",
        lambda components: components[1].update(minPeerProtocol=2, maxPeerProtocol=2),
    ),
]


@pytest.mark.parametrize(
    "mutate",
    [pytest.param(mutate, id=name) for name, mutate in COMPONENT_MUTATIONS],
)
async def test_release_store_rejects_signed_invalid_components(tmp_path, mutate):
    """Дубли, неизвестные компоненты, неверные записи и несовместимость протоколов запрещены."""
    components = default_components()
    mutate(components)
    _, store = signed_release(tmp_path, components=components)
    with pytest.raises(ApplicationError, match="verification failed"):
        await store.executable_hash("signed-v1")


ARCHIVE_MUTATIONS = [
    ("extra_entry", lambda entries: [*entries, ("extra.txt", b"extra")]),
    ("missing_entry", lambda entries: entries[:1]),
    ("reordered_entries", lambda entries: list(reversed(entries))),
    (
        "changed_entry",
        lambda entries: [
            (name, b"changed" if name == "HubShell.exe" else contents) for name, contents in entries
        ],
    ),
]


@pytest.mark.parametrize(
    "mutate",
    [pytest.param(mutate, id=name) for name, mutate in ARCHIVE_MUTATIONS],
)
async def test_release_store_rejects_signed_invalid_archive_entries(tmp_path, mutate):
    """Архив должен содержать ровно записи компонентов в порядке манифеста."""
    entries = [
        (name, COMPONENT_CONTENTS[name]) for name in ("HubShell.exe", "HubShell.Watchdog.exe")
    ]
    _, store = signed_release(tmp_path, archive_entries=mutate(entries))
    with pytest.raises(ApplicationError, match="verification failed"):
        await store.executable_hash("signed-v1")


async def test_release_store_without_gui_component_is_rejected_as_conflict(tmp_path):
    """Watchdog-only выпуск нельзя использовать как цель назначения GUI-клиентов."""
    components = [
        component for component in default_components() if component["name"] == "watchdog"
    ]
    entries = [("HubShell.Watchdog.exe", COMPONENT_CONTENTS["HubShell.Watchdog.exe"])]
    _, store = signed_release(tmp_path, components=components, archive_entries=entries)
    with pytest.raises(ApplicationError, match="no gui") as error:
        await store.executable_hash("signed-v1")
    assert error.value.code == ErrorCode.CONFLICT


async def test_release_store_rejects_links_and_unconfigured_key(tmp_path):
    """Ссылка на архив и отсутствие закреплённого ключа не разрешают назначение."""
    _, store = signed_release(tmp_path)
    archive = tmp_path / "signed-v1" / "HubShell.zip"
    original = tmp_path / "original.zip"
    archive.rename(original)
    archive.symlink_to(original)
    with pytest.raises(ApplicationError, match="verification failed"):
        await store.executable_hash("signed-v1")
    with pytest.raises(ApplicationError, match="not configured"):
        await LocalClientReleaseStore(str(tmp_path), None).executable_hash("signed-v1")


async def test_release_store_rejects_client_from_another_running_server(tmp_path):
    """Даже доверенный пакет другого server release не становится целевым выпуском ПК."""
    _, _ = signed_release(tmp_path)
    store = LocalClientReleaseStore(str(tmp_path), str(tmp_path / "trusted.pem"), "another-server")
    with pytest.raises(ApplicationError, match="differs from the running server"):
        await store.executable_hash("signed-v1")


async def test_public_current_release_tracks_running_server_and_complete_mirror(tmp_path):
    from httpx import ASGITransport, AsyncClient

    from gameclub_backend.config import Settings
    from gameclub_backend.presentation.http.app import create_app

    signed_release(tmp_path)
    signed_release(tmp_path, "other-release")
    app = create_app(Settings(client_release_root=str(tmp_path), server_release_id="signed-v1"))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        url = "/api/v1/client-updates/releases/current"
        response = await client.get(url)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {"release_id": "signed-v1"}

        response = await client.get("/api/v1/client-updates/releases/signed-v1/release.json.sig")
        assert response.content == (tmp_path / "signed-v1" / "release.json.sig").read_bytes()

        (tmp_path / "signed-v1" / "HubShell.zip").unlink()
        assert (await client.get(url)).status_code == 404
