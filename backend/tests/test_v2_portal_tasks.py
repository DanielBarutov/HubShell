import datetime
import uuid

import pytest

from gameclub_backend.modules.clients.application.portal import (
    ClientPortalSnapshot,
    ClientPortalTask,
)
from gameclub_backend.modules.clients.domain import Client
from gameclub_backend.presentation.grpc.services import to_v2_portal_snapshot_proto

pytestmark = pytest.mark.unit


def _snapshot(tasks: tuple[ClientPortalTask, ...]) -> ClientPortalSnapshot:
    now = datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC)
    client = Client(
        id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
        nickname="Task Player",
        phone="79990000000",
        discount_category=None,
        balance_cents=12345,
        balance_bonus=678,
        created_at=now,
        updated_at=now,
    )
    return ClientPortalSnapshot(
        client=client,
        balance_operations=(),
        sessions=(),
        charges=(),
        purchases=(),
        available_time_minutes=0,
        tasks=tasks,
    )


def test_portal_snapshot_proto_maps_every_task_field() -> None:
    """
    Проверяет, что снимок портала переносит все поля задания,
    включая повторяемость, остаток после порога и подтверждённые награды.
    """
    task = ClientPortalTask(
        id="task-42",
        title="Игровые часы",
        condition_summary="Играйте 20 часов",
        progress_unit="minutes",
        progress_value=300,
        threshold_value=1200,
        repeatable=True,
        deadline_at="2026-12-31T21:00:00+00:00",
        reward_bonus_cents=10000,
        awarded_bonus_cents=20000,
        award_count=2_147_483_648,
    )

    response = to_v2_portal_snapshot_proto(_snapshot((task,)))

    assert len(response.tasks) == 1
    mapped = response.tasks[0]
    assert mapped.id == task.id
    assert mapped.title == task.title
    assert mapped.condition_summary == task.condition_summary
    assert mapped.progress_unit == task.progress_unit
    assert mapped.progress_value == task.progress_value
    assert mapped.threshold_value == task.threshold_value
    assert mapped.repeatable == task.repeatable
    assert mapped.deadline_at == task.deadline_at
    assert mapped.reward_bonus_cents == task.reward_bonus_cents
    assert mapped.awarded_bonus_cents == task.awarded_bonus_cents
    assert mapped.award_count == task.award_count


def test_portal_snapshot_proto_returns_empty_task_list_without_tasks() -> None:
    """
    Проверяет, что при отсутствии заданий снимок портала содержит пустой список заданий.
    """
    response = to_v2_portal_snapshot_proto(_snapshot(()))

    assert list(response.tasks) == []
