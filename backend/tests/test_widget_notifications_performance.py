import asyncio
import time

import pytest

from _widget_notification_helpers import OPERATOR, Clock, body
from gameclub_backend.infrastructure.audit_memory import InMemoryAuditRepository
from gameclub_backend.modules.widget_notifications.application.service import (
    WidgetNotificationService,
)
from gameclub_backend.modules.widget_notifications.infrastructure.memory import (
    InMemoryWidgetNotificationRepository,
)

pytestmark = pytest.mark.unit

URL_A = "https://example.com/qr-a"
URL_B = "https://example.com/qr-b"


async def test_text_only_update_reuses_cached_pngs_and_caches_candidate_after_save(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет, что правка текста рендерит только кандидата, а не сохранённые PNG."""
    audit = InMemoryAuditRepository()
    repository = InMemoryWidgetNotificationRepository(audit)
    target = WidgetNotificationService(repository, audit=audit, clock=Clock())
    first = await target.create(OPERATOR, **body(qr_url=URL_A))  # type: ignore[arg-type]
    await target.create(OPERATOR, **body(qr_url=URL_B))  # type: ignore[arg-type]
    for item in await target.enabled_notifications():
        target.qr_png(item)

    original_render = target._render_qr_png
    renders: list[str] = []

    def _counting_render(url: str) -> bytes:
        renders.append(url)
        return original_render(url)

    monkeypatch.setattr(target, "_render_qr_png", _counting_render)
    cache_before_save: list[bool] = []
    original_update = repository.update_with_audit

    async def _checking_update(candidate, audit_builder, validate=None):
        next_revision = candidate.revision + 1
        cache_before_save.append((candidate.id, next_revision) not in target._qr_cache)
        return await original_update(candidate, audit_builder, validate)

    monkeypatch.setattr(repository, "update_with_audit", _checking_update)

    updated = await target.update(
        OPERATOR,
        first.id,
        **body(text="Только новый текст", qr_url=URL_A),  # type: ignore[arg-type]
    )
    assert updated.revision == 2
    assert cache_before_save == [True]
    assert renders == [URL_A]
    renders_after_put = len(renders)

    enabled = await target.enabled_notifications()
    assert target.qr_png(enabled[0]) == original_render(URL_A)
    other = next(item for item in enabled if item.id != first.id)
    assert target.qr_png(other) == original_render(URL_B)
    assert target.qr_png(enabled[0]) == original_render(URL_A)
    assert renders.count(URL_B) == 0
    assert len(renders) <= renders_after_put + 1
    assert (first.id, 2) in target._qr_cache


@pytest.mark.parametrize("operation", ["create", "update"])
async def test_slow_qr_render_does_not_block_event_loop(
    operation: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Проверяет, что медленный рендер QR при промахе кэша не блокирует цикл событий."""
    audit = InMemoryAuditRepository()
    repository = InMemoryWidgetNotificationRepository(audit)
    target = WidgetNotificationService(repository, audit=audit, clock=Clock())
    existing = None
    if operation == "update":
        existing = await target.create(OPERATOR, **body(qr_url=URL_A))  # type: ignore[arg-type]
        target.qr_png(existing)

    original_render = target._render_qr_png

    def _slow_render(url: str) -> bytes:
        time.sleep(0.2)
        return original_render(url)

    monkeypatch.setattr(target, "_render_qr_png", _slow_render)
    write = asyncio.create_task(
        target.create(OPERATOR, **body(qr_url=URL_B))  # type: ignore[arg-type]
        if operation == "create"
        else target.update(OPERATOR, existing.id, **body(qr_url=URL_B))  # type: ignore[arg-type]
    )
    timer_fired_while_pending: list[bool] = []

    async def _timer() -> None:
        await asyncio.sleep(0.05)
        timer_fired_while_pending.append(not write.done())

    await asyncio.gather(write, asyncio.create_task(_timer()))
    assert timer_fired_while_pending == [True]
