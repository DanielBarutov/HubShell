import base64

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from httpx import ASGITransport, AsyncClient

from gameclub_backend.config import Settings
from gameclub_backend.presentation.http.app import create_app


async def test_bootstrap_publishes_only_public_snapshot_key():
    seed = bytes(range(32))
    app = create_app(
        Settings(
            v2_snapshot_signing_key_id="club",
            v2_snapshot_signing_private_key_b64=base64.b64encode(seed).decode(),
        )
    )
    public = (
        Ed25519PrivateKey.from_private_bytes(seed)
        .public_key()
        .public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/client-bootstrap")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"snapshot_public_keys": {"club": base64.b64encode(public).decode()}}


async def test_bootstrap_requires_configured_signer():
    app = create_app(Settings(v2_snapshot_signing_key_id=None))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/client-bootstrap")
    assert response.status_code == 503
