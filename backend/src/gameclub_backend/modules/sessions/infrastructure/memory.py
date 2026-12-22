from __future__ import annotations

import asyncio
import builtins
import datetime
import typing
import uuid

from gameclub_backend.modules.sessions.application.ports import CompletedVisit, VisitPosition
from gameclub_backend.modules.sessions.domain import GameLaunchInterval, Session, SessionStatus


class InMemorySessionRepository:
    def __init__(self) -> None:
        self._items: dict[uuid.UUID, Session] = {}
        self._idempotency: dict[str, uuid.UUID] = {}
        self._lock = asyncio.Lock()

    async def get(self, session_id: uuid.UUID) -> Session | None:
        return self._items.get(session_id)

    async def get_active_for_workstation(self, workstation_id: uuid.UUID) -> Session | None:
        return next(
            (
                item
                for item in self._items.values()
                if item.workstation_id == workstation_id and item.status is SessionStatus.ACTIVE
            ),
            None,
        )

    async def get_active_for_client(self, client_id: uuid.UUID) -> Session | None:
        return next(
            (
                item
                for item in self._items.values()
                if item.client_id == client_id and item.status is SessionStatus.ACTIVE
            ),
            None,
        )

    async def get_by_idempotency_key(self, idempotency_key: str) -> Session | None:
        session_id = self._idempotency.get(idempotency_key)
        return self._items.get(session_id) if session_id else None

    async def list(
        self,
        workstation_id: uuid.UUID | None = None,
        active_only: bool = False,
    ) -> builtins.list[Session]:
        return sorted(
            (
                item
                for item in self._items.values()
                if (workstation_id is None or item.workstation_id == workstation_id)
                and (not active_only or item.status is SessionStatus.ACTIVE)
            ),
            key=lambda item: item.started_at,
            reverse=True,
        )

    async def list_for_client(
        self,
        client_id: uuid.UUID,
        limit: int,
    ) -> builtins.list[Session]:
        return sorted(
            (item for item in self._items.values() if item.client_id == client_id),
            key=lambda item: item.started_at,
            reverse=True,
        )[:limit]

    async def read_client_session_history(
        self, client_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> builtins.list[Session]:
        return [
            item
            for item in self._items.values()
            if item.client_id == client_id
            and item.status in {SessionStatus.ACTIVE, SessionStatus.COMPLETED}
            and item.started_at < end_at
            and (item.ended_at is None or item.ended_at >= start_at)
        ]

    async def list_completed_visits(
        self, client_id: uuid.UUID, before: VisitPosition | None, limit: int
    ) -> builtins.list[CompletedVisit]:
        return sorted(
            (
                CompletedVisit(item.id, item.started_at, item.ended_at)
                for item in self._items.values()
                if item.client_id == client_id
                and item.status is SessionStatus.COMPLETED
                and item.ended_at is not None
                and (before is None or (item.started_at, item.id) < before)
            ),
            key=lambda item: (item.started_at, item.id),
            reverse=True,
        )[:limit]

    async def save(self, session: Session) -> Session:
        async with self._lock:
            existing = self._items.get(session.id)
            if existing is None and session.idempotency_key:
                repeated_id = self._idempotency.get(session.idempotency_key)
                if repeated_id is not None:
                    repeated = self._items[repeated_id]
                    if repeated.workstation_id != session.workstation_id:
                        raise ValueError("Idempotency key belongs to another workstation")
                    return repeated
            if session.status is SessionStatus.ACTIVE:
                active = await self.get_active_for_workstation(session.workstation_id)
                if active is not None and active.id != session.id:
                    raise ValueError("Workstation already has an active session")
                if session.client_id is not None:
                    active_client = await self.get_active_for_client(session.client_id)
                    if active_client is not None and active_client.id != session.id:
                        raise ValueError("Client already has an active session")
            self._items[session.id] = session
            if session.idempotency_key:
                self._idempotency[session.idempotency_key] = session.id
            return session


class InMemoryGameLaunchIntervalRepository:
    """Подтверждённые интервалы запуска игр для локального режима и тестов."""

    def __init__(self, sessions: InMemorySessionRepository | None = None) -> None:
        self._items: dict[uuid.UUID, GameLaunchInterval] = {}
        self._by_operation: dict[uuid.UUID, uuid.UUID] = {}
        self._lock = asyncio.Lock()
        self._sessions = sessions

    async def save(self, transaction: typing.Any, interval: GameLaunchInterval) -> None:
        del transaction
        async with self._lock:
            if interval.event_id in self._items or interval.operation_id in self._by_operation:
                return
            self._items[interval.event_id] = interval
            self._by_operation[interval.operation_id] = interval.event_id

    async def list_overlapping(
        self,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
        client_id: uuid.UUID | None = None,
        completed_only: bool = False,
    ) -> builtins.list[GameLaunchInterval]:
        items = [
            item
            for item in self._items.values()
            if item.started_at < end_at
            and item.ended_at > start_at
            and (client_id is None or item.client_id == client_id)
        ]
        if not completed_only:
            return items
        if self._sessions is None:
            return []
        completed: builtins.list[GameLaunchInterval] = []
        for item in items:
            session = await self._sessions.get(item.session_id)
            if session is not None and session.status is SessionStatus.COMPLETED:
                completed.append(item)
        return completed
