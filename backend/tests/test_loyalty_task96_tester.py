import datetime
import uuid

import pytest

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.clients.application.bonus import BonusCommand
from gameclub_backend.modules.clients.bonus import BonusOperationKind
from gameclub_backend.modules.clients.loyalty import (
    LoyaltyReward,
    loyalty_reward_key,
    loyalty_reward_reason,
)
from test_loyalty_task85 import (
    PRINCIPAL,
    _create_promotion,
    _env,
    _seed_interval,
)

pytestmark = pytest.mark.unit


async def test_new_reward_operation_uses_task_reason_and_stays_stable_on_reread():
    """
    Проверяет, что новая награда создаёт бонусную операцию с причиной
    «Награда за задание {promotion_id} #{n}», а повторное чтение карточки
    не создаёт дублей и не меняет сохранённую причину.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task96ReasonFox")
    promotion = await _create_promotion(
        env.service, now, title="Reason", threshold=60, reward_cents=100
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(minutes=60),
    )

    first = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(first.rewards) == 1
    operations = await env.clients.list_bonus_operations(client.id)
    assert len(operations) == 1
    operation = operations[0]
    assert operation.command.reason == f"Награда за задание {promotion.id} #1"
    assert operation.command.idempotency_key == loyalty_reward_key(client.id, promotion.id, 1)
    assert first.rewards[0].bonus_operation_id == operation.id

    repeated = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(repeated.rewards) == 1
    operations_after = await env.clients.list_bonus_operations(client.id)
    assert [item.id for item in operations_after] == [operation.id]
    assert operations_after[0].command.reason == f"Награда за задание {promotion.id} #1"
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 100


async def test_recovered_reward_without_promotion_row_uses_task_fallback_title():
    """
    Проверяет восстановление истории из бонусной операции без строки награды
    и без существующего задания: награда получает название
    «Задание {promotion_id}», а причина и число операций не меняются.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task96FallbackFox")
    promotion_id = uuid.uuid4()
    reason = loyalty_reward_reason(promotion_id, 1)
    operation = await env.clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.ADJUST,
            250,
            "loyalty",
            reason,
            loyalty_reward_key(client.id, promotion_id, 1),
        )
    )

    first = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(first.rewards) == 1
    reward = first.rewards[0]
    assert reward.promotion_id == promotion_id
    assert reward.promotion_title == f"Задание {promotion_id}"
    assert reward.reward_cents == 250
    assert reward.bonus_operation_id == operation.id

    repeated = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert [item.id for item in repeated.rewards] == [reward.id]
    operations = await env.clients.list_bonus_operations(client.id)
    assert [item.id for item in operations] == [operation.id]
    assert operations[0].command.reason == reason


async def test_legacy_promotion_reason_operation_is_recovered_without_rewrite():
    """
    Проверяет, что историческая операция с причиной «Награда за акцию ...»
    распознаётся как награда: карточка восстанавливает награду без CONFLICT
    и дублей, а причина бонусной операции остаётся старой.
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task96LegacyFox")
    promotion = await _create_promotion(
        env.service, now, title="Legacy", threshold=60, reward_cents=100
    )
    start = now - datetime.timedelta(minutes=30)
    await _seed_interval(
        env.intervals,
        client.id,
        uuid.uuid4(),
        "cs2",
        start,
        start + datetime.timedelta(minutes=60),
    )
    old_reason = f"Награда за акцию {promotion.id} #1"
    operation = await env.clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.ADJUST,
            100,
            "loyalty",
            old_reason,
            loyalty_reward_key(client.id, promotion.id, 1),
        )
    )

    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert len(card.rewards) == 1
    assert card.rewards[0].promotion_title == "Legacy"
    assert card.rewards[0].bonus_operation_id == operation.id
    assert card.promotions[0].awarded_count == 1
    operations = await env.clients.list_bonus_operations(client.id)
    assert [item.id for item in operations] == [operation.id]
    assert operations[0].command.reason == old_reason
    assert (await env.clients.get_bonus_wallet(client.id)).total_cents == 100

    repeated = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert [item.id for item in repeated.rewards] == [card.rewards[0].id]
    operations_after = await env.clients.list_bonus_operations(client.id)
    assert [item.id for item in operations_after] == [operation.id]
    assert operations_after[0].command.reason == old_reason


async def test_existing_task_titled_like_legacy_fallback_is_not_rewritten():
    """
    Проверяет, что существующее задание с настоящим названием
    «Акция {promotion_id}» в истории наград сохраняет своё название
    и не подменяется fallback-подписью «Задание {promotion_id}».
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)
    client = await env.clients.create("Task96RealTitleFox")
    promotion = await _create_promotion(env.service, now, title="placeholder", active=False)
    real_title = f"Акция {promotion.id}"
    await env.service.update_promotion(
        promotion.id,
        PRINCIPAL,
        title=real_title,
        starts_at=promotion.starts_at,
        ends_at=promotion.ends_at,
        condition=promotion.condition,
        game_key=promotion.game_key,
        threshold=promotion.threshold,
        reward_cents=promotion.reward_cents,
        repeatable=promotion.repeatable,
        active=promotion.active,
    )
    reason = loyalty_reward_reason(promotion.id, 1)
    operation = await env.clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.ADJUST,
            100,
            "loyalty",
            reason,
            loyalty_reward_key(client.id, promotion.id, 1),
        )
    )
    await env.repository.save_reward(
        LoyaltyReward(
            uuid.uuid4(),
            client.id,
            promotion.id,
            real_title,
            1,
            100,
            now,
            operation.id,
        )
    )

    card = await env.service.get_client_loyalty(client.id, PRINCIPAL)
    assert [reward.promotion_title for reward in card.rewards] == [real_title]
    stored = await env.repository.list_rewards(client.id)
    assert [reward.promotion_title for reward in stored] == [real_title]


@pytest.mark.api
async def test_legacy_fallback_reward_title_is_displayed_as_task_without_rewrite(api_context):
    """
    Проверяет, что заранее сохранённая награда с подписью «Акция {promotion_id}»
    в HTTP-ответе показывается как «Задание {promotion_id}», при этом строка
    награды в хранилище и причина бонусной операции не изменяются.
    """
    api = api_context
    clients = api.application.state.clients
    now = datetime.datetime.now(datetime.UTC)
    client = await clients.create("Task96StoredLegacyTitleFox")
    promotion_id = uuid.uuid4()
    old_title = f"Акция {promotion_id}"
    old_reason = f"Награда за акцию {promotion_id} #1"
    operation = await clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.ADJUST,
            100,
            "loyalty",
            old_reason,
            loyalty_reward_key(client.id, promotion_id, 1),
        )
    )
    await api.application.state.loyalty._repository.save_reward(
        LoyaltyReward(
            uuid.uuid4(),
            client.id,
            promotion_id,
            old_title,
            1,
            100,
            now,
            operation.id,
        )
    )

    response = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert response.status_code == 200
    rewards = response.json()["rewards"]
    assert len(rewards) == 1
    assert rewards[0]["promotion_title"] == f"Задание {promotion_id}"

    stored = await api.application.state.loyalty._repository.list_rewards(client.id)
    assert [reward.promotion_title for reward in stored] == [old_title]
    operations = await clients.list_bonus_operations(client.id)
    assert [item.command.reason for item in operations] == [old_reason]


@pytest.mark.api
async def test_custom_reward_title_starting_with_action_word_is_not_rewritten(api_context):
    """
    Проверяет, что произвольное сохранённое название «Акция выходного дня»
    не подменяется при чтении карточки клиента и остаётся в ответе как есть.
    """
    api = api_context
    clients = api.application.state.clients
    now = datetime.datetime.now(datetime.UTC)
    client = await clients.create("Task96CustomTitleFox")
    promotion_id = uuid.uuid4()
    custom_title = "Акция выходного дня"
    reason = loyalty_reward_reason(promotion_id, 1)
    operation = await clients.apply_bonus_operation(
        BonusCommand(
            client.id,
            BonusOperationKind.ADJUST,
            100,
            "loyalty",
            reason,
            loyalty_reward_key(client.id, promotion_id, 1),
        )
    )
    await api.application.state.loyalty._repository.save_reward(
        LoyaltyReward(
            uuid.uuid4(),
            client.id,
            promotion_id,
            custom_title,
            1,
            100,
            now,
            operation.id,
        )
    )

    response = await api.client.get(f"/api/v1/clients/{client.id}/loyalty", headers=api.headers)
    assert response.status_code == 200
    rewards = response.json()["rewards"]
    assert len(rewards) == 1
    assert rewards[0]["promotion_title"] == custom_title
    stored = await api.application.state.loyalty._repository.list_rewards(client.id)
    assert [reward.promotion_title for reward in stored] == [custom_title]


async def test_promotion_errors_use_task_wording_without_old_terms():
    """
    Проверяет, что ошибки неизвестного задания и невалидного порога содержат
    русское сообщение про задание и не содержат «Promotion» или «акци».
    """
    now = datetime.datetime(2026, 12, 22, 12, tzinfo=datetime.UTC)
    env = await _env(now)

    with pytest.raises(ApplicationError) as missing:
        await env.service.update_promotion(
            uuid.uuid4(),
            PRINCIPAL,
            title="Unknown",
            starts_at=now - datetime.timedelta(hours=1),
            ends_at=now + datetime.timedelta(hours=1),
            condition="visits",
            game_key=None,
            threshold=1,
            reward_cents=100,
            repeatable=False,
            active=True,
        )
    assert missing.value.code is ErrorCode.NOT_FOUND
    assert "задани" in missing.value.message.lower()
    assert "Promotion" not in missing.value.message
    assert "акци" not in missing.value.message.lower()

    with pytest.raises(ApplicationError) as invalid:
        await _create_promotion(env.service, now, threshold=0)
    assert invalid.value.code is ErrorCode.INVALID_ARGUMENT
    assert "порог задания" in invalid.value.message.lower()
    assert "Promotion" not in invalid.value.message
    assert "акци" not in invalid.value.message.lower()
