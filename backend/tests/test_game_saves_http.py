import asyncio

import pytest

from gameclub_backend.application.audit import AuditEvent
from gameclub_backend.infrastructure.audit_memory import InMemoryAuditRepository
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.game_saves.application.service import GameSavesService
from gameclub_backend.modules.game_saves.infrastructure.memory import InMemoryGameSavesRepository

pytestmark = pytest.mark.api

OPERATOR = Principal(
    subject_id="game-saves-operator",
    subject_type=SubjectType.OPERATOR,
    roles=frozenset({"operator"}),
    permissions=frozenset({"settings.manage"}),
)

VALID_BODY = {
    "enabled": True,
    "smb_folder": "GTA6",
    "local_path": r"C:\Games\GTA6\7952987A\saves",
    "process_names": ["GTA6.exe", "vodka-launcher.exe"],
}


class _FailingAudit:
    async def record(self, event: AuditEvent) -> AuditEvent:
        del event
        raise RuntimeError("audit unavailable")


async def test_game_saves_http_invalid_body_returns_400_invalid_argument(api_context):
    """Проверяет, что отсутствующие поля, неверные типы и битый JSON дают 400 invalid_argument."""
    api = api_context
    audit = api.application.state.audit_repository
    invalid_bodies = [
        {key: value for key, value in VALID_BODY.items() if key != "process_names"},
        {key: value for key, value in VALID_BODY.items() if key != "local_path"},
        {**VALID_BODY, "enabled": "true"},
        {**VALID_BODY, "process_names": "GTA6.exe"},
        {**VALID_BODY, "process_names": [1]},
    ]
    for body in invalid_bodies:
        response = await api.client.put(
            "/api/v1/game-saves/settings", json=body, headers=api.headers
        )
        assert response.status_code == 400, body
        assert response.json()["code"] == "invalid_argument", body

    response = await api.client.put(
        "/api/v1/game-saves/settings",
        content=b"{broken json",
        headers={**api.headers, "Content-Type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_argument"
    assert [event for event in audit.events if event.action.startswith("game_saves")] == []


async def test_game_saves_http_concurrent_identical_puts(api_context):
    """Проверяет, что два параллельных одинаковых PUT дают revision 1 и один аудит."""
    api = api_context
    audit = api.application.state.audit_repository
    responses = await asyncio.gather(
        *(
            api.client.put("/api/v1/game-saves/settings", json=VALID_BODY, headers=api.headers)
            for _ in range(2)
        )
    )
    assert all(response.status_code == 200 for response in responses)
    assert responses[0].json() == responses[1].json()
    assert responses[0].json()["revision"] == 1
    assert len([e for e in audit.events if e.action == "game_saves.settings_updated"]) == 1

    changed = await api.client.put(
        "/api/v1/game-saves/settings",
        json={**VALID_BODY, "smb_folder": "GTA5"},
        headers=api.headers,
    )
    assert changed.status_code == 200
    assert changed.json()["revision"] == 2
    assert len([e for e in audit.events if e.action == "game_saves.settings_updated"]) == 2


async def test_in_memory_game_saves_concurrent_saves_and_audit_failure():
    """Проверяет compare-and-save в in-memory репозитории при гонке и отказе аудита."""
    audit = InMemoryAuditRepository()
    service = GameSavesService(InMemoryGameSavesRepository(audit), audit=audit)
    results = await asyncio.gather(
        service.update_settings(OPERATOR, **VALID_BODY),
        service.update_settings(OPERATOR, **VALID_BODY),
    )
    assert results[0] == results[1]
    assert results[0].revision == 1
    assert len(audit.events) == 1

    changed = await service.update_settings(OPERATOR, **{**VALID_BODY, "smb_folder": "GTA5"})
    assert changed.revision == 2
    assert len(audit.events) == 2

    failing_audit = _FailingAudit()
    failing_service = GameSavesService(
        InMemoryGameSavesRepository(failing_audit), audit=failing_audit
    )
    with pytest.raises(RuntimeError):
        await failing_service.update_settings(OPERATOR, **VALID_BODY)
    assert (await failing_service.current_settings()).revision == 0
