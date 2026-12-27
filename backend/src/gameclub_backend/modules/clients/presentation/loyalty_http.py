import typing
import uuid

from fastapi import APIRouter, Depends, status
from pydantic import AwareDatetime, BaseModel, Field

from gameclub_backend.modules.auth.domain import Principal
from gameclub_backend.modules.clients.application.loyalty import LoyaltyService
from gameclub_backend.modules.clients.loyalty import (
    MAX_CENTS,
    MAX_REWARD_CENTS,
    ClientLoyalty,
    LoyaltyGameProcess,
    LoyaltyPromotion,
    LoyaltyPromotionProgress,
    LoyaltyReward,
    PromotionCondition,
)
from gameclub_backend.presentation.http.auth import require_permissions


class LoyaltyPromotionBody(BaseModel):
    title: str = Field(min_length=1, max_length=128)
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    condition: PromotionCondition
    game_key: str | None = None
    threshold: int = Field(strict=True, gt=0, le=MAX_CENTS)
    reward_cents: int = Field(strict=True, gt=0, le=MAX_REWARD_CENTS)
    repeatable: bool = Field(strict=True)
    active: bool = Field(strict=True)


class LoyaltyGameResponse(BaseModel):
    key: str
    title: str


class LoyaltyProcessBody(BaseModel):
    title: str = Field(min_length=1, max_length=128)
    process_name: str = Field(min_length=1, max_length=128)


class LoyaltyProcessActiveBody(BaseModel):
    active: bool = Field(strict=True)


class LoyaltyProcessResponse(BaseModel):
    id: uuid.UUID
    key: str
    title: str
    process_name: str
    active: bool
    created_at: str
    updated_at: str

    @classmethod
    def from_domain(cls, process: LoyaltyGameProcess) -> "LoyaltyProcessResponse":
        return cls(
            id=process.id,
            key=process.key,
            title=process.title,
            process_name=process.process_name,
            active=process.active,
            created_at=process.created_at.isoformat(),
            updated_at=process.updated_at.isoformat(),
        )


class LoyaltyPromotionResponse(BaseModel):
    id: uuid.UUID
    title: str
    starts_at: str
    ends_at: str
    condition: str
    game_key: str | None
    threshold: int
    reward_cents: int
    repeatable: bool
    active: bool
    created_at: str
    updated_at: str

    @classmethod
    def from_domain(cls, promotion: LoyaltyPromotion) -> "LoyaltyPromotionResponse":
        return cls(
            id=promotion.id,
            title=promotion.title,
            starts_at=promotion.starts_at.isoformat(),
            ends_at=promotion.ends_at.isoformat(),
            condition=promotion.condition.value,
            game_key=promotion.game_key,
            threshold=promotion.threshold,
            reward_cents=promotion.reward_cents,
            repeatable=promotion.repeatable,
            active=promotion.active,
            created_at=promotion.created_at.isoformat(),
            updated_at=promotion.updated_at.isoformat(),
        )


class LoyaltyGameSummaryResponse(BaseModel):
    game_key: str
    title: str
    minutes: int


class LoyaltyPromotionProgressResponse(BaseModel):
    id: uuid.UUID
    title: str
    starts_at: str
    ends_at: str
    condition: str
    game_key: str | None
    threshold: int
    reward_cents: int
    repeatable: bool
    active: bool
    progress: int
    awarded_count: int
    rewarded_cents: int
    status: str

    @classmethod
    def from_domain(cls, progress: LoyaltyPromotionProgress) -> "LoyaltyPromotionProgressResponse":
        promotion = progress.promotion
        return cls(
            id=promotion.id,
            title=promotion.title,
            starts_at=promotion.starts_at.isoformat(),
            ends_at=promotion.ends_at.isoformat(),
            condition=promotion.condition.value,
            game_key=promotion.game_key,
            threshold=promotion.threshold,
            reward_cents=promotion.reward_cents,
            repeatable=promotion.repeatable,
            active=promotion.active,
            progress=progress.progress,
            awarded_count=progress.awarded_count,
            rewarded_cents=progress.rewarded_cents,
            status=progress.status,
        )


class LoyaltyRewardResponse(BaseModel):
    id: uuid.UUID
    promotion_id: uuid.UUID
    promotion_title: str
    achievement_number: int
    reward_cents: int
    issued_at: str
    bonus_operation_id: uuid.UUID

    @classmethod
    def from_domain(cls, reward: LoyaltyReward) -> "LoyaltyRewardResponse":
        return cls(
            id=reward.id,
            promotion_id=reward.promotion_id,
            promotion_title=reward.promotion_title,
            achievement_number=reward.achievement_number,
            reward_cents=reward.reward_cents,
            issued_at=reward.issued_at.isoformat(),
            bonus_operation_id=reward.bonus_operation_id,
        )


class ClientLoyaltyResponse(BaseModel):
    games: list[LoyaltyGameSummaryResponse]
    promotions: list[LoyaltyPromotionProgressResponse]
    rewards: list[LoyaltyRewardResponse]

    @classmethod
    def from_domain(cls, loyalty: ClientLoyalty) -> "ClientLoyaltyResponse":
        return cls(
            games=[
                LoyaltyGameSummaryResponse(
                    game_key=game.game_key, title=game.title, minutes=game.minutes
                )
                for game in loyalty.games
            ],
            promotions=[
                LoyaltyPromotionProgressResponse.from_domain(progress)
                for progress in loyalty.promotions
            ],
            rewards=[LoyaltyRewardResponse.from_domain(reward) for reward in loyalty.rewards],
        )


def create_loyalty_router(service: LoyaltyService) -> APIRouter:
    router = APIRouter(prefix="/api/v1/loyalty", tags=["loyalty"])
    settings_operator = typing.Annotated[Principal, Depends(require_permissions("settings.manage"))]

    @router.get("/games", response_model=list[LoyaltyGameResponse])
    async def list_games(principal: settings_operator) -> list[LoyaltyGameResponse]:
        return [
            LoyaltyGameResponse(key=game.key, title=game.title)
            for game in await service.list_games(principal)
        ]

    @router.get("/processes", response_model=list[LoyaltyProcessResponse])
    async def list_processes(principal: settings_operator) -> list[LoyaltyProcessResponse]:
        return [
            LoyaltyProcessResponse.from_domain(process)
            for process in await service.list_processes(principal)
        ]

    @router.post(
        "/processes",
        response_model=LoyaltyProcessResponse,
        status_code=status.HTTP_201_CREATED,
    )
    async def create_process(
        body: LoyaltyProcessBody, principal: settings_operator
    ) -> LoyaltyProcessResponse:
        return LoyaltyProcessResponse.from_domain(
            await service.create_process(principal, **body.model_dump())
        )

    @router.put("/processes/{process_id}", response_model=LoyaltyProcessResponse)
    async def update_process(
        process_id: uuid.UUID,
        body: LoyaltyProcessActiveBody,
        principal: settings_operator,
    ) -> LoyaltyProcessResponse:
        return LoyaltyProcessResponse.from_domain(
            await service.update_process(process_id, principal, active=body.active)
        )

    @router.get("/promotions", response_model=list[LoyaltyPromotionResponse])
    async def list_promotions(
        principal: settings_operator,
    ) -> list[LoyaltyPromotionResponse]:
        return [
            LoyaltyPromotionResponse.from_domain(promotion)
            for promotion in await service.list_promotions(principal)
        ]

    @router.post(
        "/promotions",
        response_model=LoyaltyPromotionResponse,
        status_code=status.HTTP_201_CREATED,
    )
    async def create_promotion(
        body: LoyaltyPromotionBody, principal: settings_operator
    ) -> LoyaltyPromotionResponse:
        promotion = await service.create_promotion(principal, **body.model_dump())
        return LoyaltyPromotionResponse.from_domain(promotion)

    @router.put("/promotions/{promotion_id}", response_model=LoyaltyPromotionResponse)
    async def update_promotion(
        promotion_id: uuid.UUID,
        body: LoyaltyPromotionBody,
        principal: settings_operator,
    ) -> LoyaltyPromotionResponse:
        promotion = await service.update_promotion(promotion_id, principal, **body.model_dump())
        return LoyaltyPromotionResponse.from_domain(promotion)

    return router


def create_client_loyalty_router(service: LoyaltyService) -> APIRouter:
    router = APIRouter(prefix="/api/v1/clients", tags=["clients"])
    clients_operator = typing.Annotated[Principal, Depends(require_permissions("clients.manage"))]

    @router.get("/{client_id}/loyalty", response_model=ClientLoyaltyResponse)
    async def get_client_loyalty(
        client_id: uuid.UUID, principal: clients_operator
    ) -> ClientLoyaltyResponse:
        return ClientLoyaltyResponse.from_domain(
            await service.get_client_loyalty(client_id, principal)
        )

    return router
