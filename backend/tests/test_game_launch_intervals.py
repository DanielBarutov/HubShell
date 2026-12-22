import datetime
import uuid

import pytest

from gameclub.v2 import events_pb2
from gameclub_backend.game_catalog import GAME_CATALOG, game_name, is_known_game
from gameclub_backend.modules.analytics.application.service import AnalyticsService
from gameclub_backend.modules.analytics.domain import (
    AnalyticsOverview,
    ClientAnalytics,
    GameUsage,
)
from gameclub_backend.modules.analytics.infrastructure.game_usage import GameUsageReadAdapter
from gameclub_backend.modules.analytics.infrastructure.memory import InMemoryAnalyticsRepository
from gameclub_backend.modules.eventing_v2.application.reconciliation import (
    V2ClientFactResult,
    V2ClientFactStatus,
)
from gameclub_backend.modules.eventing_v2.domain import (
    V2Event,
    V2EventType,
    V2SessionChain,
    V2SessionChainStatus,
)
from gameclub_backend.modules.eventing_v2.infrastructure.faststream import (
    V2ClientFactsConsumer,
)
from gameclub_backend.modules.eventing_v2.infrastructure.protobuf import (
    event_from_protobuf,
    event_to_protobuf,
)
from gameclub_backend.modules.sessions.domain import (
    GameLaunchInterval,
    clip_intervals,
    game_launch_bounds,
    interval_seconds,
    merge_intervals,
    unique_client_count,
)
from gameclub_backend.modules.sessions.infrastructure.memory import (
    InMemoryGameLaunchIntervalRepository,
)

UTC = datetime.UTC


def make_interval(
    *,
    event_id: uuid.UUID | None = None,
    operation_id: uuid.UUID | None = None,
    session_id: uuid.UUID | None = None,
    client_id: uuid.UUID | None = None,
    game_key: str = "cs2",
    started_at: datetime.datetime,
    ended_at: datetime.datetime,
    occurred_at: datetime.datetime | None = None,
    confirmed_at: datetime.datetime | None = None,
) -> GameLaunchInterval:
    return GameLaunchInterval(
        event_id=event_id or uuid.uuid4(),
        operation_id=operation_id or uuid.uuid4(),
        session_id=session_id or uuid.uuid4(),
        client_id=client_id or uuid.uuid4(),
        device_id="pc-device",
        game_key=game_key,
        started_at=started_at,
        ended_at=ended_at,
        occurred_at=occurred_at or ended_at,
        confirmed_at=confirmed_at or ended_at,
    )


async def record(
    repository: InMemoryGameLaunchIntervalRepository,
    interval: GameLaunchInterval,
) -> None:
    await repository.save(None, interval)


def test_game_launch_interval_event_contract_and_enum_number() -> None:
    """Проверяет номер protobuf-события и доменный тип интервала запуска игры."""
    assert events_pb2.V2_EVENT_TYPE_GAME_LAUNCH_INTERVAL == 13
    assert V2EventType.GAME_LAUNCH_INTERVAL.value == "game_launch_interval"


def test_game_catalog_validates_known_keys_and_takes_names() -> None:
    """Проверяет управляемый список игр и получение названия по ключу."""
    assert GAME_CATALOG == {
        "cs2": "CS2",
        "dota2": "Dota 2",
        "valorant": "Valorant",
        "lol": "League of Legends",
        "gta5": "GTA V",
        "apex": "Apex Legends",
        "pubg": "PUBG",
        "wow": "World of Warcraft",
    }
    assert is_known_game("cs2") is True
    assert is_known_game("unknown") is False
    assert is_known_game(None) is False
    assert is_known_game(13) is False
    assert game_name("dota2") == "Dota 2"


def test_game_launch_bounds_clips_to_session_and_occurred_at() -> None:
    """Проверяет ограничение интервала границами сессии и моментом факта."""
    base = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    assert game_launch_bounds(
        base - datetime.timedelta(minutes=10),
        base + datetime.timedelta(minutes=40),
        session_started_at=base,
        session_ended_at=base + datetime.timedelta(minutes=15),
        occurred_at=base + datetime.timedelta(minutes=20),
    ) == (base, base + datetime.timedelta(minutes=15))
    assert game_launch_bounds(
        base - datetime.timedelta(minutes=10),
        base + datetime.timedelta(minutes=40),
        session_started_at=base,
        session_ended_at=None,
        occurred_at=base + datetime.timedelta(minutes=20),
    ) == (base, base + datetime.timedelta(minutes=20))


def test_game_launch_bounds_rejects_empty_result() -> None:
    """Проверяет пустой интервал после ограничения сессией или моментом факта."""
    base = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    assert (
        game_launch_bounds(
            base - datetime.timedelta(minutes=30),
            base - datetime.timedelta(minutes=10),
            session_started_at=base,
            session_ended_at=None,
            occurred_at=base + datetime.timedelta(minutes=10),
        )
        is None
    )
    assert (
        game_launch_bounds(
            base + datetime.timedelta(minutes=10),
            base + datetime.timedelta(minutes=20),
            session_started_at=base,
            session_ended_at=None,
            occurred_at=base + datetime.timedelta(minutes=5),
        )
        is None
    )


def test_merge_intervals_merges_overlaps_adjacent_and_duplicates() -> None:
    """Проверяет объединение пересекающихся, соседних и повторных интервалов."""
    base = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    m = datetime.timedelta(minutes=1)
    merged = merge_intervals(
        [
            (base + 8 * m, base + 10 * m),
            (base, base + 3 * m),
            (base + 2 * m, base + 4 * m),
            (base + 4 * m, base + 5 * m),
            (base + 8 * m, base + 10 * m),
        ]
    )
    assert merged == (
        (base, base + 5 * m),
        (base + 8 * m, base + 10 * m),
    )


def test_clip_intervals_and_seconds_count_only_period_union() -> None:
    """Проверяет обрезку по периоду, объединение и подсчёт секунд и клиентов."""
    base = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    m = datetime.timedelta(minutes=1)
    period_start = base + 5 * m
    period_end = base + 15 * m
    intervals = [(base, base + 10 * m), (base + 8 * m, base + 20 * m)]
    assert clip_intervals(intervals, period_start, period_end) == (
        (period_start, base + 10 * m),
        (base + 8 * m, period_end),
    )
    assert interval_seconds(intervals, period_start, period_end) == 600
    first = uuid.uuid4()
    second = uuid.uuid4()
    third = uuid.uuid4()
    assert (
        unique_client_count(
            [
                (first, [(base, base + 10 * m)]),
                (second, [(base, base + 2 * m)]),
                (third, [(base + 8 * m, base + 10 * m)]),
            ],
            period_start,
            period_end,
        )
        == 2
    )


def test_clip_intervals_respects_half_open_period_boundaries() -> None:
    """Проверяет, что интервалы на границах периода [start_at, end_at) не дают времени и игроков."""
    base = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    m = datetime.timedelta(minutes=1)
    period_start = base + 10 * m
    period_end = base + 20 * m
    intervals = [
        (base, period_start),
        (period_end, base + 30 * m),
        (period_start - 2 * m, period_start + 2 * m),
        (period_end - 2 * m, period_end + 2 * m),
        (period_start, period_end),
    ]
    assert clip_intervals(intervals, period_start, period_end) == (
        (period_start, period_start + 2 * m),
        (period_end - 2 * m, period_end),
        (period_start, period_end),
    )
    assert interval_seconds(intervals, period_start, period_end) == 600
    assert unique_client_count([(uuid.uuid4(), intervals)], period_start, period_end) == 1
    assert (
        unique_client_count(
            [
                (uuid.uuid4(), [(base, period_start)]),
                (uuid.uuid4(), [(period_end, base + 30 * m)]),
            ],
            period_start,
            period_end,
        )
        == 0
    )


@pytest.mark.asyncio
async def test_game_usage_parallel_games_and_overlapping_facts_do_not_double() -> None:
    """Проверяет две параллельные игры и перекрывающиеся факты одной игры."""
    repository = InMemoryGameLaunchIntervalRepository()
    client_id = uuid.uuid4()
    session_id = uuid.uuid4()
    base = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    m = datetime.timedelta(minutes=1)
    await record(
        repository,
        make_interval(
            client_id=client_id,
            session_id=session_id,
            game_key="cs2",
            started_at=base,
            ended_at=base + 6 * m,
        ),
    )
    await record(
        repository,
        make_interval(
            client_id=client_id,
            session_id=session_id,
            game_key="cs2",
            started_at=base + 4 * m,
            ended_at=base + 10 * m,
        ),
    )
    await record(
        repository,
        make_interval(
            client_id=client_id,
            session_id=session_id,
            game_key="dota2",
            started_at=base,
            ended_at=base + 10 * m,
        ),
    )

    games = await GameUsageReadAdapter(repository).club_games(base, base + 10 * m)

    assert games == (
        GameUsage("cs2", "CS2", 600, 1),
        GameUsage("dota2", "Dota 2", 600, 1),
    )


@pytest.mark.asyncio
async def test_game_usage_clips_period_and_counts_unique_players() -> None:
    """Проверяет обрезку периодом и уникальных игроков с ненулевым временем."""
    repository = InMemoryGameLaunchIntervalRepository()
    first, second, idle, late = (uuid.uuid4() for _ in range(4))
    base = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    m = datetime.timedelta(minutes=1)
    await record(
        repository,
        make_interval(
            client_id=first,
            game_key="cs2",
            started_at=base - 30 * m,
            ended_at=base + 30 * m,
        ),
    )
    await record(
        repository,
        make_interval(
            client_id=second,
            game_key="cs2",
            started_at=base + 5 * m,
            ended_at=base + 10 * m,
        ),
    )
    await record(
        repository,
        make_interval(
            client_id=idle,
            game_key="cs2",
            started_at=base - 20 * m,
            ended_at=base - 10 * m,
        ),
    )
    await record(
        repository,
        make_interval(
            client_id=late,
            game_key="cs2",
            started_at=base + 20 * m,
            ended_at=base + 30 * m,
        ),
    )

    games = await GameUsageReadAdapter(repository).club_games(base, base + 15 * m)

    assert games == (GameUsage("cs2", "CS2", 900 + 300, 2),)


@pytest.mark.asyncio
async def test_game_usage_sorts_by_seconds_desc_then_game_key() -> None:
    """Проверяет сортировку игр по убыванию секунд и ключу при равенстве."""
    repository = InMemoryGameLaunchIntervalRepository()
    client_id = uuid.uuid4()
    base = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    m = datetime.timedelta(minutes=1)
    for game_key, minutes in (("wow", 10), ("cs2", 10), ("dota2", 20)):
        await record(
            repository,
            make_interval(
                client_id=client_id,
                game_key=game_key,
                started_at=base,
                ended_at=base + minutes * m,
            ),
        )

    games = await GameUsageReadAdapter(repository).club_games(base, base + 30 * m)

    assert [game.game_key for game in games] == ["dota2", "cs2", "wow"]


@pytest.mark.asyncio
async def test_game_usage_client_report_matches_club_for_single_client() -> None:
    """Проверяет совпадение клубного отчёта и карточки клиента на выборке."""
    repository = InMemoryGameLaunchIntervalRepository()
    client_id = uuid.uuid4()
    base = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    m = datetime.timedelta(minutes=1)
    await record(
        repository,
        make_interval(
            client_id=client_id,
            game_key="valorant",
            started_at=base,
            ended_at=base + 12 * m,
        ),
    )
    await record(
        repository,
        make_interval(
            client_id=client_id,
            game_key="lol",
            started_at=base + 5 * m,
            ended_at=base + 25 * m,
        ),
    )
    adapter = GameUsageReadAdapter(repository)

    club = await adapter.club_games(base, base + 30 * m)
    client = await adapter.client_games(client_id, base, base + 30 * m)

    assert (
        club
        == client
        == (
            GameUsage("lol", "League of Legends", 1200, 1),
            GameUsage("valorant", "Valorant", 720, 1),
        )
    )


@pytest.mark.asyncio
async def test_game_usage_keeps_game_with_subsecond_period_overlap() -> None:
    """Проверяет, что игра с точным ненулевым временем остаётся при played_seconds=0."""
    repository = InMemoryGameLaunchIntervalRepository()
    client_id = uuid.uuid4()
    period_start = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    period_end = period_start + datetime.timedelta(minutes=5)
    await record(
        repository,
        make_interval(
            client_id=client_id,
            game_key="cs2",
            started_at=period_start - datetime.timedelta(milliseconds=600),
            ended_at=period_start + datetime.timedelta(milliseconds=600),
        ),
    )
    adapter = GameUsageReadAdapter(repository)

    club = await adapter.club_games(period_start, period_end)
    client = await adapter.client_games(client_id, period_start, period_end)

    assert club == client == (GameUsage("cs2", "CS2", 0, 1),)


@pytest.mark.asyncio
async def test_game_usage_keeps_fractional_seconds_until_game_total() -> None:
    """Проверяет суммирование долей секунд по сессиям до округления итога игры."""
    repository = InMemoryGameLaunchIntervalRepository()
    client_id = uuid.uuid4()
    base = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    duration = datetime.timedelta(seconds=60, milliseconds=600)
    for offset_minutes in (0, 10):
        start = base + datetime.timedelta(minutes=offset_minutes)
        await record(
            repository,
            make_interval(
                client_id=client_id,
                session_id=uuid.uuid4(),
                game_key="cs2",
                started_at=start,
                ended_at=start + duration,
            ),
        )
    adapter = GameUsageReadAdapter(repository)
    period_end = base + datetime.timedelta(hours=1)

    club = await adapter.club_games(base, period_end)
    client = await adapter.client_games(client_id, base, period_end)

    assert club == client == (GameUsage("cs2", "CS2", 121, 1),)


@pytest.mark.asyncio
async def test_game_launch_interval_protobuf_consumer_keeps_chain_for_next_fact() -> None:
    """Проверяет protobuf-маппинг game_launch_interval и продолжение цепочки."""
    base = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    client_id = uuid.uuid4()
    session_id = uuid.uuid4()
    snapshot_id = uuid.uuid4()
    common = {
        "producer_id": "workstation:game-test",
        "client_id": client_id,
        "session_id": session_id,
        "device_id": "game-test-device",
    }
    first = V2Event.create(
        operation_id=uuid.uuid4(),
        event_type=V2EventType.GAME_LAUNCH_INTERVAL,
        sequence=1,
        occurred_at=base + datetime.timedelta(minutes=10),
        payload={
            "game_key": "cs2",
            "started_at": (base + datetime.timedelta(minutes=1)).isoformat(),
            "ended_at": (base + datetime.timedelta(minutes=5)).isoformat(),
            "snapshot_id": str(snapshot_id),
            "snapshot_version": 1,
        },
        **common,
    )
    second = V2Event.create(
        operation_id=uuid.uuid4(),
        event_type=V2EventType.PER_MINUTE_DEBIT,
        sequence=2,
        occurred_at=base + datetime.timedelta(minutes=11),
        payload={
            "amount_cents": 100,
            "tariff_id": "per-minute-test",
            "snapshot_id": str(snapshot_id),
            "snapshot_version": 1,
        },
        previous_hash=first.payload_hash,
        **common,
    )
    envelope = event_to_protobuf(first)
    assert envelope.event_type == events_pb2.V2_EVENT_TYPE_GAME_LAUNCH_INTERVAL
    assert event_from_protobuf(envelope) == first

    class ChainHandler:
        def __init__(self) -> None:
            self.events: list[V2Event] = []
            self.chain: V2SessionChain | None = None

        async def accept(self, event: V2Event) -> V2ClientFactResult:
            self.events.append(event)
            if self.chain is None:
                self.chain = V2SessionChain.from_first_event(event)
            else:
                status, self.chain = self.chain.accept(event)
                assert status is V2SessionChainStatus.ACCEPTED
            return V2ClientFactResult(
                V2ClientFactStatus.ACCEPTED,
                event.event_id,
                event.operation_id,
                "accepted",
            )

    class RejectedRecorder:
        def __init__(self) -> None:
            self.items: list[tuple[bytes, str]] = []

        async def publish_rejected(self, payload: bytes, reason_code: str) -> None:
            self.items.append((payload, reason_code))

    handler = ChainHandler()
    rejected = RejectedRecorder()
    consumer = V2ClientFactsConsumer(handler, rejected)

    first_result = await consumer.accept_payload(event_to_protobuf(first).SerializeToString())
    second_result = await consumer.accept_payload(event_to_protobuf(second).SerializeToString())

    assert first_result is not None and first_result.status is V2ClientFactStatus.ACCEPTED
    assert second_result is not None and second_result.status is V2ClientFactStatus.ACCEPTED
    assert handler.events == [first, second]
    assert rejected.items == []


@pytest.mark.asyncio
async def test_memory_game_interval_repository_keeps_one_interval_per_operation() -> None:
    """Проверяет, что повтор операции не создаёт второй интервал в памяти."""
    repository = InMemoryGameLaunchIntervalRepository()
    base = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    interval = make_interval(
        operation_id=uuid.uuid4(),
        started_at=base,
        ended_at=base + datetime.timedelta(minutes=5),
    )
    await record(repository, interval)
    await record(repository, interval)

    assert await repository.list_overlapping(base, base + datetime.timedelta(minutes=10)) == [
        interval
    ]


class StubGameUsage:
    def __init__(self, games: tuple[GameUsage, ...]) -> None:
        self._games = games

    async def club_games(self, start_at, end_at) -> tuple[GameUsage, ...]:
        del start_at, end_at
        return self._games

    async def client_games(self, client_id, start_at, end_at) -> tuple[GameUsage, ...]:
        del client_id, start_at, end_at
        return self._games


def make_client_analytics(client_id: uuid.UUID, start_at: datetime.datetime) -> ClientAnalytics:
    return ClientAnalytics(
        client_id=client_id,
        nickname="GamePlayer",
        phone=None,
        start_at=start_at,
        end_at=start_at + datetime.timedelta(hours=1),
        played_minutes=60,
        session_count=1,
        session_spend_cents=0,
        product_spend_cents=0,
        product_units=0,
        first_session_at=start_at,
        last_session_at=start_at,
        last_purchase_at=None,
        favorite_products=(),
    )


@pytest.mark.asyncio
async def test_analytics_service_fills_games_and_defaults_to_empty_without_port() -> None:
    """Проверяет подключение порта игр и пустой список без него."""
    start_at = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    end_at = start_at + datetime.timedelta(hours=1)
    client_id = uuid.uuid4()
    usage = (GameUsage("cs2", "CS2", 600, 1),)
    repository = InMemoryAnalyticsRepository(
        client_results={client_id: make_client_analytics(client_id, start_at)}
    )

    without_port = AnalyticsService(repository)
    assert (await without_port.overview(start_at, end_at)).games == ()
    assert (await without_port.client(client_id, start_at, end_at)).games == ()

    with_port = AnalyticsService(repository, game_usage=StubGameUsage(usage))
    assert (await with_port.overview(start_at, end_at)).games == usage
    assert (await with_port.client(client_id, start_at, end_at)).games == usage


def test_analytics_overview_domain_defaults_games_to_empty_tuple() -> None:
    """Проверяет обратную совместимость доменного DTO без поля games."""
    start_at = datetime.datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    overview = AnalyticsOverview(
        start_at=start_at,
        end_at=start_at + datetime.timedelta(hours=1),
        session_revenue_cents=0,
        product_revenue_cents=0,
        total_revenue_cents=0,
        session_count=0,
        product_sale_count=0,
        product_units=0,
        played_minutes=0,
        guest_session_count=0,
        client_count=0,
        top_products=(),
        top_clients=(),
    )
    assert overview.games == ()
