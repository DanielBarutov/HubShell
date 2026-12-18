import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from gameclub_backend.application.errors import ApplicationError
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.client_updates.application.service import ClientUpdateService
from gameclub_backend.modules.client_updates.presentation.http import create_router
from gameclub_backend.modules.workstations.domain import Workstation
from gameclub_backend.modules.workstations.infrastructure.memory import (
    InMemoryWorkstationRepository,
)
from gameclub_backend.presentation.http.auth import get_current_principal


async def test_fact_confirmation_requires_current_workstation_installation():
    """Доступ к финансовой сверке есть только у текущей установки ПК."""
    workstations = InMemoryWorkstationRepository()
    workstation = Workstation(uuid.uuid4(), "pc", "PC", installation_id="current")
    await workstations.save(workstation)
    financial = AsyncMock()
    financial.is_confirmed.return_value = True
    service = ClientUpdateService(None, None, workstations, None, financial)
    session_id = uuid.uuid4()
    payload_hash = "a" * 64

    def device(installation_id: str) -> Principal:
        return Principal(
            "pc",
            SubjectType.DEVICE,
            frozenset(),
            frozenset({"workstations.connect"}),
            installation_id=installation_id,
        )

    with pytest.raises(ApplicationError, match="installation enrollment is no longer active"):
        await service.facts_confirmed(device("previous"), session_id, 3, payload_hash)
    financial.is_confirmed.assert_not_awaited()

    assert await service.facts_confirmed(device("current"), session_id, 3, payload_hash)
    financial.is_confirmed.assert_awaited_once_with(
        "pc", session_id, 3, payload_hash, workstation_id=workstation.id
    )
    financial.is_confirmed.return_value = False
    assert not await service.facts_confirmed(device("current"), session_id, 4, payload_hash)


async def test_gui_release_observation_can_omit_legacy_assignment():
    app = FastAPI()
    service = AsyncMock(spec=ClientUpdateService)
    service.observe_gui_release.return_value = True
    principal = Principal(
        "pc", SubjectType.DEVICE, frozenset(), frozenset({"workstations.connect"})
    )
    app.include_router(create_router(service, None, None))
    app.dependency_overrides[get_current_principal] = lambda: principal
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            "/api/v1/client-updates/gui/current",
            params={"release_id": "v1", "include_deployment": "false"},
        )
    assert response.status_code == 200
    assert response.json() == {"release_allowed": True, "deployment": None}
    service.observe_gui_release.assert_awaited_once_with(principal, "v1")
    service.current.assert_not_awaited()
