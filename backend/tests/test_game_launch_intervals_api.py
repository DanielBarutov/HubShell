import datetime
import uuid

import httpx
import pytest
from fastapi import FastAPI

from gameclub_backend.modules.analytics.application.service import AnalyticsService
from gameclub_backend.modules.analytics.domain import AnalyticsOverview, ClientAnalytics
from gameclub_backend.modules.analytics.infrastructure.game_usage import GameUsageReadAdapter
from gameclub_backend.modules.analytics.infrastructure.memory import InMemoryAnalyticsRepository
from gameclub_backend.modules.analytics.presentation.http import create_router
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.sessions.domain import GameLaunchInterval
from gameclub_backend.modules.sessions.infrastructure.memory import (
    InMemoryGameLaunchIntervalRepository,
)
from gameclub_backend.presentation.http.auth import get_current_principal

UTC = datetime.UTC


def make_interval(
    *,
    client_id: uuid.UUID,
    game_key: str,
    started_at: datetime.datetime,
    ended_at: datetime.datetime,
) -> GameLaunchInterval:
    return GameLaunchInterval(
        event_id=uuid.uuid4(),
        operation_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        client_id=client_id,
        device_id="api-test-device",
        game_key=game_key,
        started_at=started_at,
        ended_at=ended_at,
        occurred_at=ended_at,
        confirmed_at=ended_at,
    )


def make_repository(
    client_id: uuid.UUID,
    start_at: datetime.datetime,
    end_at: datetime.datetime,
) -> InMemoryAnalyticsRepository:
    return InMemoryAnalyticsRepository(
        overview_result=AnalyticsOverview(
            start_at=start_at,
            end_at=end_at,
            session_revenue_cents=0,
            product_revenue_cents=0,
            total_revenue_cents=0,
            session_count=0,
            product_sale_count=0,
            product_units=0,
            played_minutes=0,
            guest_session_count=0,
            client_count=1,
            top_products=(),
            top_clients=(),
        ),
        client_results={
            client_id: ClientAnalytics(
                client_id=client_id,
                nickname="ApiGameClient",
                phone=None,
                start_at=start_at,
                end_at=end_at,
                played_minutes=0,
                session_count=0,
                session_spend_cents=0,
                product_spend_cents=0,
                product_units=0,
                first_session_at=None,
                last_session_at=None,
                last_purchase_at=None,
                favorite_products=(),
            )
        },
    )


def build_app(service: AnalyticsService) -> FastAPI:
    app = FastAPI()
    app.include_router(create_router(service))
    app.dependency_overrides[get_current_principal] = lambda: Principal(
        subject_id="analytics-test",
        subject_type=SubjectType.OPERATOR,
        roles=frozenset({"operator"}),
        permissions=frozenset({"analytics.read"}),
    )
    return app


@pytest.mark.asyncio
async def test_game_usage_api_overview_and_client_return_same_games() -> None:
    """Проверяет поле games в клубном отчёте и карточке клиента через HTTP API."""
    start_at = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    end_at = start_at + datetime.timedelta(hours=1)
    client_id = uuid.uuid4()
    intervals = InMemoryGameLaunchIntervalRepository()
    await intervals.save(
        None,
        make_interval(
            client_id=client_id,
            game_key="cs2",
            started_at=start_at,
            ended_at=start_at + datetime.timedelta(minutes=10),
        ),
    )
    service = AnalyticsService(
        make_repository(client_id, start_at, end_at),
        game_usage=GameUsageReadAdapter(intervals),
    )
    app = build_app(service)
    params = {
        "start_at": start_at.isoformat(),
        "end_at": end_at.isoformat(),
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        overview = await client.get("/api/v1/analytics/overview", params=params)
        card = await client.get(f"/api/v1/analytics/clients/{client_id}", params=params)

    assert overview.status_code == 200
    assert card.status_code == 200
    expected = [
        {
            "game_key": "cs2",
            "game_name": "CS2",
            "played_seconds": 600,
            "unique_player_count": 1,
        }
    ]
    assert overview.json()["games"] == expected
    assert card.json()["games"] == expected


@pytest.mark.asyncio
async def test_game_usage_api_returns_empty_games_without_intervals() -> None:
    """Проверяет пустой список games при отсутствии подтверждённых запусков."""
    start_at = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    end_at = start_at + datetime.timedelta(hours=1)
    client_id = uuid.uuid4()
    service = AnalyticsService(
        make_repository(client_id, start_at, end_at),
        game_usage=GameUsageReadAdapter(InMemoryGameLaunchIntervalRepository()),
    )
    app = build_app(service)
    params = {
        "start_at": start_at.isoformat(),
        "end_at": end_at.isoformat(),
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        overview = await client.get("/api/v1/analytics/overview", params=params)
        card = await client.get(f"/api/v1/analytics/clients/{client_id}", params=params)

    assert overview.status_code == 200
    assert overview.json()["games"] == []
    assert card.status_code == 200
    assert card.json()["games"] == []
