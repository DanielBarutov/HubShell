import datetime
import typing
import uuid

from gameclub_backend.modules.catalog.domain import (
    DiscountRule,
    Product,
    ProductCategory,
    Tariff,
    TariffAudience,
    TariffLifecycle,
)


class CatalogRepository(typing.Protocol):
    async def save_category(self, category: ProductCategory) -> ProductCategory:
        """Persist a product or drink category."""

    async def list_categories(self) -> list[ProductCategory]:
        """Return catalog categories."""

    async def get_category(self, category_id: str) -> ProductCategory | None:
        """Return a catalog category by stable key."""

    async def delete_category(self, category_id: str) -> None:
        """Delete a catalog category."""

    async def save_product(self, product: Product) -> Product:
        """Persist a product."""

    async def list_products(self) -> list[Product]:
        """Return all products."""

    async def get_product(self, product_id: uuid.UUID) -> Product | None:
        """Return a product by ID."""

    async def delete_product(self, product_id: uuid.UUID) -> None:
        """Remove a product from the catalog."""

    async def save_tariff(self, tariff: Tariff) -> Tariff:
        """Persist a tariff."""

    async def save_tariff_if_lifecycle(
        self,
        tariff: Tariff,
        expected_lifecycle: TariffLifecycle,
    ) -> Tariff | None:
        """Persist a tariff only when its stored lifecycle matches the expected one."""

    async def create_tariff(self, tariff: Tariff) -> Tariff:
        """Create an immutable tariff version and assign its next version number."""

    async def list_tariffs(self) -> list[Tariff]:
        """Return all tariffs ordered for operator display."""

    async def get_tariff(self, tariff_id: uuid.UUID) -> Tariff | None:
        """Return a tariff by ID."""

    async def find_tariffs(
        self,
        group_id: str | None,
        moment: datetime.datetime,
        audience: TariffAudience = TariffAudience.ALL,
    ) -> list[Tariff]:
        """Return tariffs applicable at a moment."""

    async def save_discount_rule(self, rule: DiscountRule) -> DiscountRule:
        """Persist an extensible discount rule."""

    async def list_discount_rules(self) -> list[DiscountRule]:
        """Return discount rules ordered for operator display."""

    async def find_discount_rules(
        self,
        category: str | None,
        moment: datetime.datetime,
    ) -> list[DiscountRule]:
        """Return discount rules applicable at a moment."""


class ZoneRate(typing.Protocol):
    @property
    def per_minute_price_cents(self) -> int:
        """Return the configured metered price for a zone."""

    @property
    def updated_at(self) -> datetime.datetime | None:
        """Return when the zone configuration was last changed."""

    @property
    def per_minute_rate_updated_at(self) -> datetime.datetime | None:
        """Return when the zone metered rate was last changed."""


class ZoneRateLookup(typing.Protocol):
    async def get(self, group_id: str) -> ZoneRate | None:
        """Return the configured rate for a workstation zone."""


class ProductInventory(typing.Protocol):
    async def reserve_stock(
        self,
        product_id: uuid.UUID,
        quantity: int,
        expected_price_cents: int,
        expected_cost_price_cents: int,
    ) -> None:
        """Reserve product stock using the catalog-owned product snapshot."""

    async def release_stock(self, product_id: uuid.UUID, quantity: int) -> None:
        """Return stock reserved by a pending sale."""
