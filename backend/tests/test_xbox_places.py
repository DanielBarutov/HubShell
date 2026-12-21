import asyncio
import datetime
import os
import uuid
from types import SimpleNamespace

import httpx
import pytest

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.config import Settings
from gameclub_backend.presentation.http.app import create_app


@pytest.fixture(params=["memory", "postgres"])
async def xbox_context(request):
    dsn = os.getenv("GAMECLUB_TEST_POSTGRES_DSN") if request.param == "postgres" else None
    if request.param == "postgres" and not dsn:
        pytest.skip("Set GAMECLUB_TEST_POSTGRES_DSN for real Xbox transactions")
    app = create_app(
        Settings(
            postgres_dsn=dsn,
            jwt_secret="test-secret-with-at-least-32-bytes-long",
            dev_operator_username="operator",
            dev_operator_password="password",
        )
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            token = await client.post(
                "/api/v1/auth/token", json={"username": "operator", "password": "password"}
            )
            token.raise_for_status()
            headers = {"Authorization": f"Bearer {token.json()['access_token']}"}
            place = await client.post(
                "/api/v1/workstations",
                headers=headers,
                json={"name": f"Xbox-{uuid.uuid4().hex[:8]}", "equipment_type": "xbox"},
            )
            place.raise_for_status()
            tariff = await client.post(
                "/api/v1/catalog/tariffs",
                headers=headers,
                json={
                    "name": "Xbox час",
                    "equipment_type": "xbox",
                    "duration_minutes": 60,
                    "price_cents": 10000,
                    "valid_from": "2026-01-01T00:00:00Z",
                },
            )
            tariff.raise_for_status()
            yield SimpleNamespace(
                app=app,
                client=client,
                headers=headers,
                place=place.json(),
                tariff=tariff.json(),
                postgres=bool(dsn),
            )


async def sell(ctx, key=None, session_id=None, **overrides):
    body = {
        "workstation_id": ctx.place["id"],
        "tariff_id": ctx.tariff["id"],
        "payment_parts": [{"method": "transfer", "amount_cents": 10000}],
    }
    if session_id:
        body["session_id"] = session_id
    body.update(overrides)
    return await ctx.client.post(
        "/api/v1/xbox/sales",
        headers={**ctx.headers, "Idempotency-Key": key or str(uuid.uuid4())},
        json=body,
    )


async def active_session(ctx):
    result = await ctx.client.get(
        "/api/v1/sessions",
        headers=ctx.headers,
        params={"workstation_id": ctx.place["id"], "active_only": "true"},
    )
    result.raise_for_status()
    return result.json()[0]


class FixedClock:
    def __init__(self, moment: datetime.datetime) -> None:
        self.moment = moment

    def now(self) -> datetime.datetime:
        return self.moment


def freeze_clock(ctx, moment: datetime.datetime) -> FixedClock:
    clock = FixedClock(moment)
    ctx.app.state.xbox._clock = clock
    ctx.app.state.guest_payments._clock = clock
    ctx.app.state.sessions._clock = clock
    ctx.app.state.catalog._clock = clock
    return clock


async def create_windowed_tariff(ctx, sale_window, usage_window, timezone="UTC"):
    return await ctx.client.post(
        "/api/v1/catalog/tariffs",
        headers=ctx.headers,
        json={
            "name": f"Xbox окно {uuid.uuid4().hex[:8]}",
            "equipment_type": "xbox",
            "duration_minutes": 60,
            "price_cents": 10000,
            "valid_from": "2026-01-01T00:00:00Z",
            "time_restricted": True,
            "sale_window_start_minute": sale_window[0],
            "sale_window_end_minute": sale_window[1],
            "usage_window_start_minute": usage_window[0],
            "usage_window_end_minute": usage_window[1],
            "window_timezone": timezone,
        },
    )


async def test_xbox_time_restricted_tariff_creation_validates_windows_and_rules(xbox_context):
    """
    Проверяет, что Xbox-тариф с окнами сохраняет правила Xbox, а невалидные
    окна, отсутствие часового пояса и лишние параметры дают 400.
    """
    ctx = xbox_context
    created = await create_windowed_tariff(
        ctx,
        sale_window=(9 * 60, 17 * 60),
        usage_window=(22 * 60, 6 * 60),
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["equipment_type"] == "xbox"
    assert body["time_restricted"] is True
    assert body["sale_window_start_minute"] == 9 * 60
    assert body["sale_window_end_minute"] == 17 * 60
    assert body["usage_window_start_minute"] == 22 * 60
    assert body["usage_window_end_minute"] == 6 * 60
    assert body["window_timezone"] == "UTC"
    assert body["billing_mode"] == "block"
    assert body["price_cents"] == 10000
    assert body["audience"] == "guest"
    assert body["sale_channel"] == "operator"

    listed = await ctx.client.get("/api/v1/catalog/tariffs", headers=ctx.headers)
    assert listed.status_code == 200, listed.text
    stored = next(item for item in listed.json() if item["id"] == body["id"])
    assert stored["time_restricted"] is True
    assert stored["sale_window_start_minute"] == 9 * 60
    assert stored["sale_window_end_minute"] == 17 * 60
    assert stored["usage_window_start_minute"] == 22 * 60
    assert stored["usage_window_end_minute"] == 6 * 60
    assert stored["window_timezone"] == "UTC"
    assert stored["equipment_type"] == "xbox"
    assert stored["audience"] == "guest"
    assert stored["sale_channel"] == "operator"

    invalid_payloads = (
        {"time_restricted": True, "sale_window_start_minute": 540, "sale_window_end_minute": 1020},
        {
            "time_restricted": True,
            "sale_window_start_minute": 540,
            "sale_window_end_minute": 1020,
            "usage_window_start_minute": 1320,
            "usage_window_end_minute": 360,
            "window_timezone": "Invalid/Zone",
        },
        {
            "time_restricted": True,
            "sale_window_start_minute": 540,
            "sale_window_end_minute": 1020,
            "usage_window_start_minute": 1320,
            "usage_window_end_minute": 360,
        },
        {
            "time_restricted": True,
            "sale_window_start_minute": 540,
            "usage_window_start_minute": 1320,
            "usage_window_end_minute": 360,
            "window_timezone": "UTC",
        },
        {"sale_window_start_minute": 540, "sale_window_end_minute": 1020},
        {
            "time_restricted": True,
            "sale_window_start_minute": 1020,
            "sale_window_end_minute": 1020,
            "usage_window_start_minute": 1320,
            "usage_window_end_minute": 360,
            "window_timezone": "UTC",
        },
        {"free_minutes": 5},
        {"price_per_minute_cents": 100},
    )
    for overrides in invalid_payloads:
        response = await ctx.client.post(
            "/api/v1/catalog/tariffs",
            headers=ctx.headers,
            json={
                "name": "Xbox invalid window",
                "equipment_type": "xbox",
                "duration_minutes": 60,
                "price_cents": 10000,
                "valid_from": "2026-01-01T00:00:00Z",
                **overrides,
            },
        )
        assert response.status_code == 400, response.text

    free = await ctx.client.post(
        "/api/v1/catalog/tariffs",
        headers=ctx.headers,
        json={
            "name": "Xbox free",
            "equipment_type": "xbox",
            "duration_minutes": 60,
            "price_cents": 0,
            "valid_from": "2026-01-01T00:00:00Z",
        },
    )
    assert free.status_code == 400


async def test_xbox_time_restricted_tariff_enforces_sale_and_usage_windows(xbox_context):
    """Продажа отклоняется вне окна продажи и при закрытом окне использования."""
    ctx = xbox_context
    freeze_clock(ctx, datetime.datetime(2026, 8, 27, 12, 0, tzinfo=datetime.UTC))
    closed_sale = await create_windowed_tariff(
        ctx,
        sale_window=(9 * 60, 10 * 60),
        usage_window=(9 * 60, 17 * 60),
    )
    assert closed_sale.status_code == 201, closed_sale.text
    assert (await sell(ctx, tariff_id=closed_sale.json()["id"])).status_code == 409

    closed_usage = await create_windowed_tariff(
        ctx,
        sale_window=(9 * 60, 17 * 60),
        usage_window=(18 * 60, 23 * 60),
    )
    assert closed_usage.status_code == 201, closed_usage.text
    assert (await sell(ctx, tariff_id=closed_usage.json()["id"])).status_code == 409
    assert not await ctx.app.state.sessions.list(
        workstation_id=uuid.UUID(ctx.place["id"]), active_only=True
    )


async def test_xbox_session_deadline_is_capped_by_usage_window(xbox_context):
    """Срок Xbox-сессии и продление ограничены закрытием usage-окна; остаток сгорает."""
    ctx = xbox_context
    clock = freeze_clock(ctx, datetime.datetime(2026, 8, 27, 22, 30, tzinfo=datetime.UTC))
    tariff = await create_windowed_tariff(
        ctx,
        sale_window=(22 * 60, 23 * 60),
        usage_window=(22 * 60, 23 * 60 + 15),
    )
    assert tariff.status_code == 201, tariff.text
    close_at = datetime.datetime(2026, 8, 27, 23, 15, tzinfo=datetime.UTC)

    first = await sell(ctx, tariff_id=tariff.json()["id"])
    assert first.status_code == 200, first.text
    session = await active_session(ctx)
    assert datetime.datetime.fromisoformat(session["expires_at"]) == close_at

    extended = await sell(
        ctx,
        session_id=session["id"],
        tariff_id=tariff.json()["id"],
    )
    assert extended.status_code == 200, extended.text
    assert datetime.datetime.fromisoformat((await active_session(ctx))["expires_at"]) == close_at

    clock.moment = datetime.datetime(2026, 8, 27, 23, 20, tzinfo=datetime.UTC)
    assert await ctx.app.state.xbox.expire() >= 1
    completed = await ctx.app.state.sessions.get(uuid.UUID(session["id"]))
    assert completed.status.value == "completed"
    assert completed.ended_at == close_at
    assert (
        await sell(ctx, session_id=session["id"], tariff_id=tariff.json()["id"])
    ).status_code == 409


async def test_xbox_catalog_available_tariffs_filters_equipment_and_sale_window(xbox_context):
    """Фильтр каталога возвращает только доступные сейчас Xbox-тарифы оператора."""
    ctx = xbox_context
    freeze_clock(ctx, datetime.datetime(2026, 8, 27, 12, 0, tzinfo=datetime.UTC))
    open_tariff = await create_windowed_tariff(
        ctx,
        sale_window=(9 * 60, 17 * 60),
        usage_window=(9 * 60, 17 * 60),
    )
    closed_tariff = await create_windowed_tariff(
        ctx,
        sale_window=(18 * 60, 23 * 60),
        usage_window=(18 * 60, 23 * 60),
    )
    assert open_tariff.status_code == 201, open_tariff.text
    assert closed_tariff.status_code == 201, closed_tariff.text
    pc_tariff = await ctx.client.post(
        "/api/v1/catalog/tariffs",
        headers=ctx.headers,
        json={
            "name": f"PC {uuid.uuid4().hex[:8]}",
            "duration_minutes": 60,
            "price_cents": 10000,
            "valid_from": "2026-01-01T00:00:00Z",
        },
    )
    assert pc_tariff.status_code == 201, pc_tariff.text

    available = await ctx.client.get(
        "/api/v1/catalog/available-tariffs",
        headers=ctx.headers,
        params={"equipment_type": "xbox", "sale_channel": "operator", "audience": "guest"},
    )
    assert available.status_code == 200, available.text
    tariffs = available.json()
    names = {tariff["name"] for tariff in tariffs}
    assert all(tariff["equipment_type"] == "xbox" for tariff in tariffs)
    assert open_tariff.json()["name"] in names
    assert ctx.tariff["name"] in names
    assert closed_tariff.json()["name"] not in names

    self_service = await ctx.client.get(
        "/api/v1/catalog/available-tariffs",
        headers=ctx.headers,
        params={"equipment_type": "xbox", "audience": "guest"},
    )
    assert self_service.status_code == 200, self_service.text
    assert self_service.json() == []

    default = await ctx.client.get(
        "/api/v1/catalog/available-tariffs",
        headers=ctx.headers,
        params={"audience": "guest"},
    )
    assert default.status_code == 200, default.text
    default_names = {tariff["name"] for tariff in default.json()}
    assert all(tariff["equipment_type"] == "pc" for tariff in default.json())
    assert pc_tariff.json()["name"] in default_names
    assert open_tariff.json()["name"] not in default_names
    assert closed_tariff.json()["name"] not in default_names


async def test_xbox_endpoints_require_operator_and_pc_catalog_excludes_xbox(xbox_context):
    """Xbox не продаётся без авторизации и не попадает в тарифы клиента ПК."""
    ctx = xbox_context
    unauthenticated = await ctx.client.post(
        "/api/v1/xbox/sales",
        headers={"Idempotency-Key": str(uuid.uuid4())},
        json={
            "workstation_id": ctx.place["id"],
            "tariff_id": ctx.tariff["id"],
            "payment_parts": [{"method": "transfer", "amount_cents": 10000}],
        },
    )
    assert unauthenticated.status_code == 401
    available = await ctx.client.get(
        "/api/v1/catalog/available-tariffs", headers=ctx.headers, params={"audience": "guest"}
    )
    assert available.status_code == 200, available.text
    assert all(tariff["equipment_type"] == "pc" for tariff in available.json())


async def test_xbox_sale_extension_and_retry_preserve_one_session(xbox_context):
    """Оплата запускает гостя, повтор не добавляет время, допродажа продлевает тот же сеанс."""
    ctx = xbox_context
    assert ctx.place["device_id"] is None
    assert ctx.place["status"] == "online"
    key = str(uuid.uuid4())
    first = await sell(ctx, key)
    assert first.status_code == 200, first.text
    session = await active_session(ctx)
    assert session["source"] == "xbox"
    assert session["client_id"] is None
    assert session["login_grant_minutes"] == 0
    first_end = datetime.datetime.fromisoformat(session["expires_at"])
    repeated = await sell(ctx, key)
    assert repeated.json()["id"] == first.json()["id"]
    extension_key = str(uuid.uuid4())
    extended = await sell(ctx, extension_key, session["id"])
    assert extended.status_code == 200, extended.text
    assert (await sell(ctx, extension_key, session["id"])).json()["id"] == extended.json()["id"]
    current = await active_session(ctx)
    assert current["id"] == session["id"]
    assert datetime.datetime.fromisoformat(current["expires_at"]) == first_end + datetime.timedelta(
        hours=1
    )
    # Archiving a tariff cannot rewrite the purchased duration or snapshot name.
    await ctx.client.post(
        f"/api/v1/catalog/tariffs/{ctx.tariff['id']}/archive", headers=ctx.headers
    )
    places = await ctx.client.get("/api/v1/workstations", headers=ctx.headers)
    snapshot = next(p for p in places.json() if p["id"] == ctx.place["id"])["session_snapshot"]
    assert snapshot["active_tariff"]["name"] == "Xbox час"
    assert snapshot["active_tariff"]["remaining_minutes"] == 120
    assert snapshot["device_id"] is None


async def test_xbox_sale_quantity_adds_units_once_and_rejects_conflicting_retry(xbox_context):
    """N единиц Xbox-тарифа продаются одним платежом; повтор ключа безопасен."""
    ctx = xbox_context
    key = str(uuid.uuid4())
    parts = [{"method": "transfer", "amount_cents": 20000}]
    first = await sell(ctx, key, tariff_quantity=2, payment_parts=parts)
    assert first.status_code == 200, first.text
    payment = first.json()
    assert payment["tariff_quantity"] == 2
    assert payment["total_price_cents"] == 20000
    session = await active_session(ctx)
    assert datetime.datetime.fromisoformat(session["expires_at"]) - datetime.datetime.fromisoformat(
        session["started_at"]
    ) == datetime.timedelta(minutes=120)
    active = await ctx.app.state.sessions.list(
        workstation_id=uuid.UUID(ctx.place["id"]), active_only=True
    )
    assert [item.id for item in active] == [uuid.UUID(session["id"])]

    repeated = await sell(ctx, key, tariff_quantity=2, payment_parts=parts)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["id"] == payment["id"]
    current = await active_session(ctx)
    assert current["expires_at"] == session["expires_at"]
    assert len(await ctx.app.state.sessions.list(workstation_id=uuid.UUID(ctx.place["id"]))) == 1

    conflict = await sell(
        ctx,
        key,
        tariff_quantity=1,
        payment_parts=[{"method": "transfer", "amount_cents": 10000}],
    )
    assert conflict.status_code == 409, conflict.text
    same_total = await sell(ctx, key, tariff_quantity=1, payment_parts=parts)
    assert same_total.status_code == 409, same_total.text
    for invalid in (0, 11):
        response = await sell(ctx, tariff_quantity=invalid, payment_parts=parts)
        assert response.status_code == 422, response.text


async def test_xbox_sell_application_rejects_tariff_quantity_outside_range(xbox_context):
    """Прямой вызов XboxService.sell отклоняет количество вне 1..10 без оплаты и сессии."""
    ctx = xbox_context
    for quantity in (0, 11):
        key = str(uuid.uuid4())
        with pytest.raises(ApplicationError) as raised:
            await ctx.app.state.xbox.sell(
                workstation_id=uuid.UUID(ctx.place["id"]),
                tariff_id=uuid.UUID(ctx.tariff["id"]),
                actor_id="operator",
                idempotency_key=key,
                payment_parts=[{"method": "transfer", "amount_cents": 10000}],
                tariff_quantity=quantity,
            )
        assert raised.value.code is ErrorCode.INVALID_ARGUMENT
        assert await ctx.app.state.guest_payments.get_by_idempotency_key(key) is None
    assert not await ctx.app.state.sessions.list(
        workstation_id=uuid.UUID(ctx.place["id"]), active_only=True
    )


async def test_xbox_extension_quantity_adds_units_once_and_books_total_once(xbox_context):
    """N единиц продлевают занятую Xbox-сессию одной оплатой; повтор не добавляет время и деньги."""
    ctx = xbox_context
    first = await sell(ctx)
    assert first.status_code == 200, first.text
    session = await active_session(ctx)
    first_end = datetime.datetime.fromisoformat(session["expires_at"])
    key = str(uuid.uuid4())
    parts = [{"method": "transfer", "amount_cents": 20000}]
    extended = await sell(ctx, key, session["id"], tariff_quantity=2, payment_parts=parts)
    assert extended.status_code == 200, extended.text
    payment = extended.json()
    assert payment["tariff_quantity"] == 2
    assert payment["total_price_cents"] == 20000
    current = await active_session(ctx)
    assert current["id"] == session["id"]
    assert datetime.datetime.fromisoformat(current["expires_at"]) == first_end + datetime.timedelta(
        minutes=120
    )

    repeated = await sell(ctx, key, session["id"], tariff_quantity=2, payment_parts=parts)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["id"] == payment["id"]
    assert (await active_session(ctx))["expires_at"] == current["expires_at"]
    assert len(await ctx.app.state.sessions.list(workstation_id=uuid.UUID(ctx.place["id"]))) == 1

    if ctx.postgres:
        sold_at = datetime.datetime.fromisoformat(payment["created_at"])
        day = sold_at.astimezone(datetime.timezone(datetime.timedelta(hours=3))).replace(
            hour=0,
            minute=0,
            second=0,
            microsecond=0,
        )
        filters = {
            "start_at": day.isoformat(),
            "end_at": (day + datetime.timedelta(days=1)).isoformat(),
            "equipment_type": "xbox",
            "workstation_key": ctx.place["id"],
            "operation_type": "session",
        }
        report = await ctx.client.get("/api/analytics/finance", headers=ctx.headers, params=filters)
        journal = await ctx.client.get(
            "/api/analytics/finance/journal", headers=ctx.headers, params=filters
        )
        assert report.status_code == 200, report.text
        assert journal.status_code == 200, journal.text
        assert report.json()["flow"]["recognized_revenue_cents"] == 30000
        assert journal.json()["total_cents"] == 30000
        assert journal.json()["total_count"] == 2
        items = {row["operation_reference"]: row["amount_cents"] for row in journal.json()["items"]}
        assert items == {
            f"guest_session_payment:{first.json()['id']}": 10000,
            f"guest_session_payment:{payment['id']}": 20000,
        }


async def test_xbox_concurrent_sales_do_not_collect_second_payment(xbox_context):
    """Две продажи на свободное место дают один сеанс и один подтверждённый платёж."""
    ctx = xbox_context
    results = await asyncio.gather(sell(ctx), sell(ctx))
    assert sorted(r.status_code for r in results) == [200, 409]
    session = await active_session(ctx)
    assert len(await ctx.app.state.sessions.list(workstation_id=uuid.UUID(ctx.place["id"]))) == 1
    if ctx.postgres:
        finance = await ctx.client.get(
            "/api/analytics/finance",
            headers=ctx.headers,
            params={
                "start_at": "2026-01-01T00:00:00Z",
                "end_at": "2027-01-01T00:00:00Z",
                "equipment_type": "xbox",
                "workstation_key": ctx.place["id"],
                "tariff_key": ctx.tariff["id"],
            },
        )
        assert finance.status_code == 200, finance.text
        assert finance.json()["flow"]["payment_received_cents"] == 10000
    assert session["guest_payment_id"] is not None


async def test_xbox_stop_burns_time_without_restart_or_new_payment(xbox_context):
    """Досрочное завершение сжигает время; повтор безопасен и новая допродажа запрещена."""
    ctx = xbox_context
    key = str(uuid.uuid4())
    payment = await sell(ctx, key)
    assert payment.status_code == 200
    session = await active_session(ctx)
    stopped = await ctx.client.post(
        f"/api/v1/xbox/sessions/{session['id']}/stop", headers=ctx.headers
    )
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["status"] == "completed"
    again = await ctx.client.post(
        f"/api/v1/xbox/sessions/{session['id']}/stop", headers=ctx.headers
    )
    assert again.json()["ended_at"] == stopped.json()["ended_at"]
    assert (await sell(ctx, session_id=session["id"])).status_code == 409
    assert (await sell(ctx, key)).json()["id"] == payment.json()["id"]
    assert not await ctx.app.state.sessions.list(
        workstation_id=uuid.UUID(ctx.place["id"]), active_only=True
    )
    if ctx.postgres:
        sold_at = datetime.datetime.fromisoformat(payment.json()["created_at"])
        day = sold_at.astimezone(datetime.timezone(datetime.timedelta(hours=3))).replace(
            hour=0,
            minute=0,
            second=0,
            microsecond=0,
        )
        filters = {
            "start_at": day.isoformat(),
            "end_at": (day + datetime.timedelta(days=1)).isoformat(),
            "equipment_type": "xbox",
            "workstation_key": ctx.place["id"],
            "operation_type": "session",
        }
        report = await ctx.client.get("/api/analytics/finance", headers=ctx.headers, params=filters)
        journal = await ctx.client.get(
            "/api/analytics/finance/journal",
            headers=ctx.headers,
            params=filters,
        )
        assert journal.status_code == 200, journal.text
        assert (
            journal.json()["total_cents"]
            == report.json()["flow"]["recognized_revenue_cents"]
            == 10_000
        )
        assert journal.json()["total_count"] == 1
        (row,) = journal.json()["items"]
        assert row["operation_reference"] == f"guest_session_payment:{payment.json()['id']}"
        assert row["workstation_key"] == ctx.place["id"]
        assert row["tariff_name"] == "Xbox час"


async def test_finance_journal_matches_all_pages_after_top_up_retry(xbox_context):
    """Повтор пополнения не удваивает доход, а расход депозита виден отдельно."""
    ctx = xbox_context
    if not ctx.postgres:
        pytest.skip("Финансовый журнал читает подтверждённые операции из PostgreSQL")
    start = datetime.datetime.now(datetime.UTC)
    created = await ctx.client.post(
        "/api/v1/clients",
        headers=ctx.headers,
        json={"nickname": f"Journal{uuid.uuid4().hex[:8]}"},
    )
    created.raise_for_status()
    client_id = uuid.UUID(created.json()["id"])
    url = f"/api/v1/clients/{client_id}/top-up"
    ids = []
    for amount in (20_000, 10_000):
        headers = {**ctx.headers, "Idempotency-Key": str(uuid.uuid4())}
        body = {
            "amount_cents": amount,
            "reason": "Пополнение",
            "payment_parts": [{"method": "transfer", "amount_cents": amount}],
        }
        first = await ctx.client.post(url, headers=headers, json=body)
        repeat = await ctx.client.post(url, headers=headers, json=body)
        first.raise_for_status()
        repeat.raise_for_status()
        assert first.json()["operation_id"] == repeat.json()["operation_id"]
        ids.append(first.json()["operation_id"])
    await ctx.app.state.clients.debit(client_id, 3_000, "Игра", "system", str(uuid.uuid4()))
    filters = {
        "start_at": start.isoformat(),
        "end_at": datetime.datetime.now(datetime.UTC).isoformat(),
    }
    report = await ctx.client.get("/api/analytics/finance", headers=ctx.headers, params=filters)
    assert report.json()["flow"]["recognized_revenue_cents"] == 30_000
    journal = "/api/analytics/finance/journal"
    for offset, amount, source_id in zip((0, 1), (10_000, 20_000), reversed(ids), strict=True):
        response = await ctx.client.get(
            journal,
            headers=ctx.headers,
            params={**filters, "limit": 1, "offset": offset},
        )
        response.raise_for_status()
        page = response.json()
        (item,) = page["items"]
        assert (page["total_cents"], page["total_count"], item["amount_cents"]) == (
            30_000,
            2,
            amount,
        )
        assert item["operation_reference"] == f"balance_operation:{source_id}"
    for metric, expected in (("wallet_debit_cents", 3_000), ("refunds_cents", None)):
        response = await ctx.client.get(
            journal,
            headers=ctx.headers,
            params={**filters, "metric": metric},
        )
        response.raise_for_status()
        assert response.json()["total_cents"] == expected


async def test_xbox_expiration_uses_saved_deadline_after_downtime(xbox_context):
    """После простоя сервер закрывает сеанс по сохранённому сроку без лишнего времени."""
    ctx = xbox_context
    assert (await sell(ctx)).status_code == 200
    session = await active_session(ctx)
    deadline = datetime.datetime.fromisoformat(session["expires_at"])
    clock = SimpleNamespace(now=lambda: deadline + datetime.timedelta(hours=4))
    ctx.app.state.xbox._clock = clock
    ctx.app.state.sessions._clock = clock
    assert await ctx.app.state.xbox.expire() >= 1
    completed = await ctx.app.state.sessions.get(uuid.UUID(session["id"]))
    assert completed.ended_at == deadline
    assert await ctx.app.state.xbox.expire() == 0


async def test_xbox_rejects_pc_tariffs_balance_device_commands_and_profiles(xbox_context):
    """Сервер отклоняет ПК-тарифы, депозит, профиль гостя и команды ПК на Xbox."""
    ctx = xbox_context
    pc_tariff = await ctx.client.post(
        "/api/v1/catalog/tariffs",
        headers=ctx.headers,
        json={
            "name": "PC общий",
            "duration_minutes": 60,
            "price_cents": 10000,
            "valid_from": "2026-01-01T00:00:00Z",
        },
    )
    assert (await sell(ctx, tariff_id=pc_tariff.json()["id"])).status_code == 409
    assert (
        await sell(ctx, payment_parts=[{"method": "balance", "amount_cents": 10000}])
    ).status_code == 400
    assert (await sell(ctx, guest_id=str(uuid.uuid4()))).status_code == 422
    direct = await ctx.client.post(
        "/api/v1/guest-payments",
        headers={**ctx.headers, "Idempotency-Key": str(uuid.uuid4())},
        json={
            "workstation_id": ctx.place["id"],
            "tariff_id": ctx.tariff["id"],
            "payment_parts": [{"method": "transfer", "amount_cents": 10000}],
        },
    )
    assert direct.status_code == 409
    start = await ctx.client.post(
        "/api/v1/sessions",
        headers={**ctx.headers, "Idempotency-Key": str(uuid.uuid4())},
        json={"workstation_id": ctx.place["id"], "source": "xbox"},
    )
    assert start.status_code == 409
    command = await ctx.client.post(
        f"/api/v1/workstations/{ctx.place['id']}/commands",
        headers={**ctx.headers, "Idempotency-Key": str(uuid.uuid4())},
        json={"command_type": "display.lock"},
    )
    assert command.status_code == 409


async def test_xbox_rejects_minute_tariff_and_pc_sale_of_xbox_tariff(xbox_context):
    """Поминутный Xbox-тариф и продажа Xbox-времени на ПК отвергаются сервером."""
    ctx = xbox_context
    invalid = await ctx.client.post(
        "/api/v1/catalog/tariffs",
        headers=ctx.headers,
        json={
            "name": "Xbox поминутно",
            "equipment_type": "xbox",
            "duration_minutes": 1,
            "price_cents": 100,
            "billing_mode": "per_minute",
            "price_per_minute_cents": 100,
            "valid_from": "2026-01-01T00:00:00Z",
        },
    )
    assert invalid.status_code == 400
    pc = await ctx.client.post(
        "/api/v1/workstations",
        headers=ctx.headers,
        json={"name": "PC", "device_id": str(uuid.uuid4())},
    )
    assert pc.status_code == 201
    assert (await sell(ctx, workstation_id=pc.json()["id"])).status_code == 409
    direct = await ctx.client.post(
        "/api/v1/guest-payments",
        headers={**ctx.headers, "Idempotency-Key": str(uuid.uuid4())},
        json={
            "workstation_id": pc.json()["id"],
            "tariff_id": ctx.tariff["id"],
            "payment_parts": [{"method": "transfer", "amount_cents": 10000}],
        },
    )
    assert direct.status_code == 409


async def test_xbox_cash_sale_is_atomic_with_session_and_duplicate(xbox_context, monkeypatch):
    """PostgreSQL откатывает наличную оплату при сбое сессии; повтор даёт один приход."""
    ctx = xbox_context
    if not ctx.postgres:
        pytest.skip("Transaction rollback requires PostgreSQL")
    cash = ctx.app.state.cash_shifts
    shift = await cash.open(
        register_id=f"xbox-{uuid.uuid4()}",
        opening_balance_cents=0,
        opened_by="operator",
        idempotency_key=str(uuid.uuid4()),
    )
    original = ctx.app.state.sessions.apply_xbox_payment

    async def failed_session(payment):
        raise RuntimeError("Injected session persistence failure")

    monkeypatch.setattr(ctx.app.state.sessions, "apply_xbox_payment", failed_session)
    key = str(uuid.uuid4())
    with pytest.raises(RuntimeError, match="Injected"):
        await sell(
            ctx,
            key,
            cash_shift_id=str(shift.id),
            payment_parts=[{"method": "cash", "amount_cents": 10000}],
        )
    assert await ctx.app.state.guest_payments.get_by_idempotency_key(key) is None
    assert (await cash.get(shift.id)).expected_close_cents == 0
    assert not await ctx.app.state.sessions.list(
        workstation_id=uuid.UUID(ctx.place["id"]), active_only=True
    )
    monkeypatch.setattr(ctx.app.state.sessions, "apply_xbox_payment", original)
    first = await sell(
        ctx,
        key,
        cash_shift_id=str(shift.id),
        payment_parts=[{"method": "cash", "amount_cents": 10000}],
    )
    assert first.status_code == 200, first.text
    repeated = await sell(
        ctx,
        key,
        cash_shift_id=str(shift.id),
        payment_parts=[{"method": "cash", "amount_cents": 10000}],
    )
    assert repeated.json()["id"] == first.json()["id"]
    assert (await cash.get(shift.id)).expected_close_cents == 10000


async def test_xbox_extension_and_expiration_race_cannot_resurrect_session(xbox_context):
    """Допродажа одновременно с закрытием не возобновляет завершённую сессию."""
    ctx = xbox_context
    assert (await sell(ctx)).status_code == 200
    session = await active_session(ctx)
    stop, extend = await asyncio.gather(
        ctx.client.post(f"/api/v1/xbox/sessions/{session['id']}/stop", headers=ctx.headers),
        sell(ctx, session_id=session["id"]),
    )
    assert stop.status_code == 200
    assert extend.status_code in {200, 409}
    result = await ctx.app.state.sessions.get(uuid.UUID(session["id"]))
    assert result.status.value == "completed"
    assert not await ctx.app.state.sessions.list(
        workstation_id=uuid.UUID(ctx.place["id"]), active_only=True
    )
