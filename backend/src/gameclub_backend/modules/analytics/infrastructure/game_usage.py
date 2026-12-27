"""Подсчёт подтверждённых интервалов запуска игр поверх публичного порта Sessions."""

from __future__ import annotations

import datetime
import uuid
from collections.abc import Awaitable, Callable, Mapping

from gameclub_backend.game_catalog import game_name
from gameclub_backend.modules.analytics.domain import GameUsage
from gameclub_backend.modules.sessions.application.ports import GameLaunchIntervalRepository
from gameclub_backend.modules.sessions.domain import (
    GameLaunchInterval,
    interval_duration,
    unique_client_count,
)

Interval = tuple[datetime.datetime, datetime.datetime]


class GameUsageReadAdapter:
    def __init__(
        self,
        intervals: GameLaunchIntervalRepository,
        custom_names: Callable[[], Awaitable[Mapping[str, str]]] | None = None,
    ) -> None:
        self._intervals = intervals
        self._custom_names = custom_names

    async def club_games(
        self, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> tuple[GameUsage, ...]:
        rows = await self._intervals.list_overlapping(start_at, end_at)
        names = await self._custom_names() if self._custom_names is not None else {}
        return self._summarize(rows, start_at, end_at, custom_names=names)

    async def client_games(
        self,
        client_id: uuid.UUID,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
    ) -> tuple[GameUsage, ...]:
        rows = await self._intervals.list_overlapping(start_at, end_at, client_id=client_id)
        names = await self._custom_names() if self._custom_names is not None else {}
        return self._summarize(rows, start_at, end_at, single_client=True, custom_names=names)

    @staticmethod
    def _summarize(
        rows: list[GameLaunchInterval],
        start_at: datetime.datetime,
        end_at: datetime.datetime,
        *,
        single_client: bool = False,
        custom_names: Mapping[str, str],
    ) -> tuple[GameUsage, ...]:
        by_session: dict[tuple[str, uuid.UUID], list[Interval]] = {}
        by_game_client: dict[str, dict[uuid.UUID, list[Interval]]] = {}
        for row in rows:
            interval = (row.started_at, row.ended_at)
            by_session.setdefault((row.game_key, row.session_id), []).append(interval)
            by_game_client.setdefault(row.game_key, {}).setdefault(row.client_id, []).append(
                interval
            )
        duration_by_game: dict[str, datetime.timedelta] = {}
        for (game_key, _session_id), intervals in by_session.items():
            duration_by_game[game_key] = duration_by_game.get(
                game_key, datetime.timedelta()
            ) + interval_duration(intervals, start_at, end_at)
        games = []
        for game_key, duration in duration_by_game.items():
            if duration <= datetime.timedelta():
                continue
            played_seconds = int(duration.total_seconds())
            players = (
                1
                if single_client
                else unique_client_count(by_game_client.get(game_key, {}).items(), start_at, end_at)
            )
            games.append(
                GameUsage(
                    game_key=game_key,
                    game_name=custom_names.get(game_key) or game_name(game_key),
                    played_seconds=played_seconds,
                    unique_player_count=players,
                )
            )
        games.sort(key=lambda item: (-item.played_seconds, item.game_key))
        return tuple(games)
