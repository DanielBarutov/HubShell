import datetime
import typing
import uuid

from gameclub_backend.modules.catalog.domain import Product
from gameclub_backend.modules.sales.domain import ProductSale
from gameclub_backend.modules.sessions.domain import Session


class ProductLookup(typing.Protocol):
    async def get_product(self, product_id: uuid.UUID) -> Product | None:
        """Return the current product card."""


class ProductSaleRepository(typing.Protocol):
    async def get_by_id(self, sale_id: uuid.UUID) -> ProductSale | None:
        """Return one durable sale by ID."""

    async def get_by_idempotency_key(self, idempotency_key: str) -> ProductSale | None:
        """Return a sale created by the same request key."""

    async def create_pending(self, sale: ProductSale) -> ProductSale:
        """Reserve stock and persist one pending sale atomically."""

    async def complete(self, sale: ProductSale) -> ProductSale:
        """Mark a pending sale as completed."""

    async def cancel(self, sale: ProductSale) -> ProductSale:
        """Cancel a pending sale and return reserved stock."""

    async def mark_needs_review(
        self,
        sale: ProductSale,
        error: str,
        now: datetime.datetime | None = None,
    ) -> ProductSale:
        """Persist an unresolved settlement without repeating side effects."""

    async def mark_retryable(
        self,
        sale: ProductSale,
        error: str,
        now: datetime.datetime,
    ) -> ProductSale:
        """Persist a transient failure with a durable next-attempt timestamp."""

    async def reopen_for_reconciliation(
        self,
        sale: ProductSale,
        now: datetime.datetime,
    ) -> ProductSale:
        """Persist the explicit supervisor transition back to pending."""

    async def list_sales(
        self,
        start_at: datetime.datetime | None = None,
        end_at: datetime.datetime | None = None,
        client_id: uuid.UUID | None = None,
        limit: int = 100,
    ) -> list[ProductSale]:
        """Return completed sales for operator and analytics reads."""

    async def read_completed_client_sales(
        self, client_id: uuid.UUID, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> list[ProductSale]:
        """Return confirmed sales completed within the requested period."""

    async def list_recoverable(
        self,
        limit: int = 100,
        now: datetime.datetime | None = None,
    ) -> list[ProductSale]:
        """Return pending sales whose settlement can be retried safely."""


class ClientSale(typing.Protocol):
    async def debit(
        self,
        client_id: uuid.UUID,
        amount_cents: int,
        reason: str,
        actor_id: str,
        idempotency_key: str,
    ) -> tuple[object, object]:
        """Debit a client's spendable balance."""


class CashSaleSettlement(typing.Protocol):
    async def settle(
        self,
        shift_id: uuid.UUID,
        amount_cents: int,
        sale_idempotency_key: str,
        actor_id: str,
    ) -> None:
        """Record a confirmed product sale in an open cash shift."""


class Clock(typing.Protocol):
    def now(self) -> datetime.datetime:
        """Return an aware UTC datetime."""


class ActiveSessionLookup(typing.Protocol):
    async def get_active_for_client(self, client_id: uuid.UUID) -> Session | None:
        """Return the session that gates availability of a registered buyer's bonuses."""
