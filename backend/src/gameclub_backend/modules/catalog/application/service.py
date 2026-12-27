import datetime
import math
import uuid

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.domain.equipment import EquipmentType
from gameclub_backend.modules.catalog.application.ports import CatalogRepository, ZoneRateLookup
from gameclub_backend.modules.catalog.domain import (
    BillingMode,
    CatalogSnapshot,
    DiscountRule,
    Product,
    ProductCategory,
    Quote,
    Tariff,
    TariffAudience,
    TariffLifecycle,
    TariffSaleChannel,
)


class UtcClock:
    def now(self) -> datetime.datetime:
        return datetime.datetime.now(datetime.UTC)


class CatalogService:
    def __init__(
        self,
        repository: CatalogRepository,
        zones: ZoneRateLookup | None = None,
        clock: UtcClock | None = None,
    ) -> None:
        self._repository = repository
        self._zones = zones
        self._clock = clock or UtcClock()

    @staticmethod
    def _zone_per_minute_tariff_key(group_id: str) -> str:
        return f"zone:{group_id.strip().lower()}:per_minute"

    async def create_product(
        self,
        name: str,
        category: str,
        price_cents: int,
        cost_price_cents: int = 0,
        stock_quantity: int = 0,
        active: bool = True,
    ) -> Product:
        if (
            not name.strip()
            or not category.strip()
            or price_cents < 0
            or cost_price_cents < 0
            or stock_quantity < 0
        ):
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid product data")
        try:
            product = Product(
                id=uuid.uuid4(),
                name=name.strip(),
                category=category.strip(),
                price_cents=price_cents,
                active=active,
                cost_price_cents=cost_price_cents,
                stock_quantity=stock_quantity,
            )
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        return await self._repository.save_product(product)

    async def list_products(self) -> list[Product]:
        return await self._repository.list_products()

    async def get_product(self, product_id: uuid.UUID) -> Product | None:
        return await self._repository.get_product(product_id)

    async def update_product(
        self,
        product_id: uuid.UUID,
        name: str,
        category: str,
        price_cents: int,
        cost_price_cents: int,
        stock_quantity: int,
        active: bool = True,
    ) -> Product:
        current = await self._repository.get_product(product_id)
        if current is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Product not found")
        if (
            not name.strip()
            or not category.strip()
            or price_cents < 0
            or cost_price_cents < 0
            or stock_quantity < 0
        ):
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid product data")
        try:
            updated = Product(
                id=current.id,
                name=name.strip(),
                category=category.strip(),
                price_cents=price_cents,
                active=active,
                cost_price_cents=cost_price_cents,
                stock_quantity=stock_quantity,
            )
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        return await self._repository.save_product(updated)

    async def delete_product(self, product_id: uuid.UUID) -> None:
        if await self._repository.get_product(product_id) is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Product not found")
        await self._repository.delete_product(product_id)

    async def create_category(self, category_id: str, name: str, kind: str) -> ProductCategory:
        normalized_id = category_id.strip().lower().replace(" ", "-")
        try:
            category = ProductCategory(normalized_id, name.strip(), kind.strip().lower())
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        if await self._repository.get_category(category.id) is not None:
            raise ApplicationError(ErrorCode.CONFLICT, "Catalog category already exists")
        return await self._repository.save_category(category)

    async def list_categories(self) -> list[ProductCategory]:
        return await self._repository.list_categories()

    async def update_category(self, category_id: str, name: str, kind: str) -> ProductCategory:
        if await self._repository.get_category(category_id.strip().lower()) is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Catalog category not found")
        try:
            category = ProductCategory(
                category_id.strip().lower(), name.strip(), kind.strip().lower()
            )
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        return await self._repository.save_category(category)

    async def delete_category(self, category_id: str) -> None:
        normalized_id = category_id.strip().lower()
        if await self._repository.get_category(normalized_id) is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Catalog category not found")
        if any(
            product.category == normalized_id for product in await self._repository.list_products()
        ):
            raise ApplicationError(
                ErrorCode.CONFLICT,
                "Catalog category is used by a product",
            )
        await self._repository.delete_category(normalized_id)

    async def create_tariff(
        self,
        name: str,
        group_id: str | None,
        duration_minutes: int,
        price_cents: int,
        valid_from: datetime.datetime,
        valid_to: datetime.datetime | None,
        tariff_key: str | None = None,
        lifecycle: TariffLifecycle | str = TariffLifecycle.PUBLISHED,
        billing_mode: BillingMode | str = BillingMode.BLOCK,
        price_per_minute_cents: int = 0,
        free_minutes: int = 0,
        time_restricted: bool = False,
        sale_window_start_minute: int | None = None,
        sale_window_end_minute: int | None = None,
        usage_window_start_minute: int | None = None,
        usage_window_end_minute: int | None = None,
        window_timezone: str | None = None,
        audience: TariffAudience | str = TariffAudience.ALL,
        sale_channel: TariffSaleChannel | str = TariffSaleChannel.BOTH,
        equipment_type: EquipmentType = EquipmentType.PC,
    ) -> Tariff:
        try:
            equipment_type = EquipmentType(equipment_type)
            lifecycle = TariffLifecycle(lifecycle)
        except (TypeError, ValueError) as error:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT, "Invalid tariff lifecycle"
            ) from error
        try:
            billing_mode = BillingMode(billing_mode)
        except (TypeError, ValueError) as error:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT,
                "Invalid tariff billing mode",
            ) from error
        try:
            audience = TariffAudience(audience)
        except (TypeError, ValueError) as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid tariff audience") from error
        try:
            sale_channel = TariffSaleChannel(sale_channel)
        except (TypeError, ValueError) as error:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT,
                "Invalid tariff sale channel",
            ) from error
        if (
            not name.strip()
            or duration_minutes <= 0
            or price_cents < 0
            or price_per_minute_cents < 0
            or free_minutes < 0
        ):
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid tariff data")
        if billing_mode is BillingMode.PER_MINUTE and price_per_minute_cents <= 0:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT,
                "Per-minute tariff must have a positive minute price",
            )
        if valid_from.tzinfo is None or valid_to and valid_to.tzinfo is None:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Tariff dates must include timezone")
        if valid_to and valid_to <= valid_from:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Tariff period is invalid")
        if equipment_type is EquipmentType.XBOX:
            if (
                price_cents <= 0
                or billing_mode is not BillingMode.BLOCK
                or price_per_minute_cents
                or free_minutes
            ):
                raise ApplicationError(
                    ErrorCode.INVALID_ARGUMENT, "Xbox requires a simple block tariff"
                )
            audience, sale_channel = TariffAudience.GUEST, TariffSaleChannel.OPERATOR
        try:
            tariff = Tariff(
                equipment_type=equipment_type,
                id=uuid.uuid4(),
                name=name.strip(),
                group_id=group_id,
                duration_minutes=duration_minutes,
                price_cents=price_cents,
                valid_from=valid_from,
                valid_to=valid_to,
                active=lifecycle is TariffLifecycle.PUBLISHED,
                tariff_key=tariff_key.strip()
                if tariff_key and tariff_key.strip()
                else f"tariff-{uuid.uuid4().hex}",
                lifecycle=lifecycle,
                billing_mode=billing_mode,
                price_per_minute_cents=price_per_minute_cents,
                free_minutes=free_minutes,
                time_restricted=time_restricted,
                sale_window_start_minute=sale_window_start_minute,
                sale_window_end_minute=sale_window_end_minute,
                usage_window_start_minute=usage_window_start_minute,
                usage_window_end_minute=usage_window_end_minute,
                window_timezone=window_timezone.strip() if window_timezone else None,
                audience=audience,
                sale_channel=sale_channel,
            )
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        return await self._repository.create_tariff(tariff)

    async def list_tariffs(self) -> list[Tariff]:
        return await self._repository.list_tariffs()

    async def list_tariffs_for_group(self, group_id: str | None) -> list[Tariff]:
        normalized_group_id = group_id.strip().lower() if group_id else None
        return [
            tariff
            for tariff in await self._repository.list_tariffs()
            if tariff.group_id is None or tariff.group_id.strip().lower() == normalized_group_id
        ]

    async def list_available_tariffs(
        self,
        group_id: str | None,
        audience: TariffAudience,
        moment: datetime.datetime | None = None,
        equipment_type: EquipmentType | None = None,
        sale_channel: TariffSaleChannel = TariffSaleChannel.SELF_SERVICE,
    ) -> list[Tariff]:
        now = moment or self._clock.now()
        try:
            buyer_audience = TariffAudience(audience)
            channel = TariffSaleChannel(sale_channel)
            buyer_equipment = EquipmentType(equipment_type) if equipment_type is not None else None
        except (TypeError, ValueError) as error:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT, "Invalid tariff catalog filter"
            ) from error
        normalized_group_id = group_id.strip().lower() if group_id else None
        return [
            tariff
            for tariff in await self._repository.list_tariffs()
            if tariff.billing_mode is BillingMode.BLOCK
            and tariff.active
            and tariff.lifecycle is TariffLifecycle.PUBLISHED
            and tariff.valid_from <= now
            and (tariff.valid_to is None or now < tariff.valid_to)
            and (tariff.group_id is None or tariff.group_id.strip().lower() == normalized_group_id)
            and (buyer_equipment is None or tariff.equipment_type == buyer_equipment)
            and tariff.is_visible_to(now, buyer_audience)
            and tariff.is_sellable_through(channel)
        ]

    async def get_tariff(self, tariff_id: uuid.UUID) -> Tariff | None:
        return await self._repository.get_tariff(tariff_id)

    async def publish_tariff(self, tariff_id: uuid.UUID) -> Tariff:
        tariff = await self._repository.get_tariff(tariff_id)
        if tariff is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Tariff not found")
        try:
            return await self._repository.save_tariff(tariff.publish())
        except ValueError as error:
            raise ApplicationError(ErrorCode.CONFLICT, str(error)) from error

    async def archive_tariff(self, tariff_id: uuid.UUID) -> Tariff:
        tariff = await self._repository.get_tariff(tariff_id)
        if tariff is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Tariff not found")
        try:
            return await self._repository.save_tariff(tariff.archive())
        except ValueError as error:
            raise ApplicationError(ErrorCode.CONFLICT, str(error)) from error

    async def restore_tariff(self, tariff_id: uuid.UUID) -> Tariff:
        tariff = await self._repository.get_tariff(tariff_id)
        if tariff is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Tariff not found")
        try:
            restored = tariff.restore()
        except ValueError as error:
            raise ApplicationError(ErrorCode.CONFLICT, str(error)) from error
        saved = await self._repository.save_tariff_if_lifecycle(
            restored,
            TariffLifecycle.ARCHIVED,
        )
        if saved is None:
            raise ApplicationError(ErrorCode.CONFLICT, "Tariff lifecycle changed")
        return saved

    async def _zone_rate_state(
        self,
        group_id: str | None,
    ) -> tuple[int, datetime.datetime | None] | None:
        if self._zones is None or group_id is None:
            return None
        zone = await self._zones.get(group_id)
        if zone is None:
            return None
        rate_updated_at = getattr(zone, "per_minute_rate_updated_at", None)
        return (
            zone.per_minute_price_cents,
            rate_updated_at if rate_updated_at is not None else getattr(zone, "updated_at", None),
        )

    async def _current_zone_rate(self, group_id: str | None) -> int | None:
        state = await self._zone_rate_state(group_id)
        return state[0] if state is not None else None

    @staticmethod
    def _zone_rate_disabled_at(
        zone_rate: int,
        zone_updated_at: datetime.datetime | None,
        moment: datetime.datetime,
    ) -> bool:
        if zone_rate > 0:
            return False
        if zone_updated_at is None:
            return True
        return moment >= zone_updated_at

    def _is_stale_zone_tariff(
        self,
        tariff: Tariff,
        group_id: str | None,
        zone_rate: int | None,
    ) -> bool:
        if zone_rate is None or tariff.group_id is None or group_id is None:
            return False
        return (
            tariff.billing_mode is BillingMode.PER_MINUTE
            and tariff.tariff_key == self._zone_per_minute_tariff_key(tariff.group_id)
            and tariff.group_id.strip().lower() == group_id.strip().lower()
            and tariff.price_per_minute_cents != zone_rate
        )

    def _is_current_zone_snapshot(
        self,
        tariff: Tariff,
        group_id: str | None,
        zone_rate: int | None,
    ) -> bool:
        if zone_rate is None or tariff.group_id is None or group_id is None:
            return False
        return (
            tariff.billing_mode is BillingMode.PER_MINUTE
            and tariff.tariff_key == self._zone_per_minute_tariff_key(tariff.group_id)
            and tariff.group_id.strip().lower() == group_id.strip().lower()
            and tariff.price_per_minute_cents == zone_rate
        )

    async def _is_stale_zone_tariff_at(
        self,
        tariff: Tariff,
        group_id: str | None,
        moment: datetime.datetime,
    ) -> bool:
        state = await self._zone_rate_state(group_id)
        zone_rate = state[0] if state is not None else None
        if not self._is_stale_zone_tariff(tariff, group_id, zone_rate):
            return False
        assert tariff.group_id is not None and zone_rate is not None
        zone_updated_at = state[1] if state is not None else None
        if zone_rate <= 0:
            return self._zone_rate_disabled_at(zone_rate, zone_updated_at, moment)
        key = self._zone_per_minute_tariff_key(tariff.group_id)
        return any(
            item.id != tariff.id
            and item.tariff_key == key
            and item.billing_mode is BillingMode.PER_MINUTE
            and item.price_per_minute_cents == zone_rate
            for item in await self._repository.find_tariffs(tariff.group_id, moment)
        )

    async def is_tariff_current_for_group(
        self,
        tariff: Tariff,
        group_id: str | None,
        moment: datetime.datetime | None = None,
    ) -> bool:
        if moment is None:
            zone_rate = await self._current_zone_rate(group_id)
            return not self._is_stale_zone_tariff(tariff, group_id, zone_rate)
        return not await self._is_stale_zone_tariff_at(tariff, group_id, moment)

    async def sync_per_minute_tariff(
        self,
        group_id: str,
        group_name: str,
        price_per_minute_cents: int,
        moment: datetime.datetime,
    ) -> None:
        """Keep the zone-owned metered tariff snapshot aligned with its rate."""
        normalized_group_id = group_id.strip().lower()
        if not normalized_group_id or not group_name.strip() or price_per_minute_cents < 0:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid zone per-minute rate")
        if moment.tzinfo is None:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Tariff dates must include timezone")

        key = self._zone_per_minute_tariff_key(normalized_group_id)
        internal = [
            tariff for tariff in await self._repository.list_tariffs() if tariff.tariff_key == key
        ]
        current = next(
            (
                tariff
                for tariff in internal
                if tariff.active
                and tariff.lifecycle is TariffLifecycle.PUBLISHED
                and tariff.price_per_minute_cents == price_per_minute_cents
                and tariff.applies_at(moment, normalized_group_id)
            ),
            None,
        )
        if price_per_minute_cents > 0 and current is not None:
            for tariff in internal:
                if tariff.id == current.id or tariff.lifecycle is not TariffLifecycle.PUBLISHED:
                    continue
                archived = tariff.archive()
                if archived != tariff:
                    await self._repository.save_tariff(archived)
            return

        for tariff in internal:
            if tariff.lifecycle is not TariffLifecycle.PUBLISHED:
                continue
            archived = tariff.archive()
            if archived != tariff:
                await self._repository.save_tariff(archived)
        if price_per_minute_cents == 0:
            return
        await self.create_tariff(
            name=f"{group_name.strip()} · Поминутно",
            group_id=normalized_group_id,
            duration_minutes=1,
            price_cents=0,
            valid_from=moment,
            valid_to=None,
            tariff_key=key,
            lifecycle=TariffLifecycle.PUBLISHED,
            billing_mode=BillingMode.PER_MINUTE,
            price_per_minute_cents=price_per_minute_cents,
        )

    async def create_discount_rule(
        self,
        category: str,
        percent_bps: int,
        priority: int,
        valid_from: datetime.datetime,
        valid_to: datetime.datetime | None,
    ) -> DiscountRule:
        normalized_category = category.strip().lower()
        if not normalized_category or percent_bps < 0 or percent_bps > 10_000 or priority < 0:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid discount rule data")
        if valid_from.tzinfo is None or valid_to and valid_to.tzinfo is None:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT, "Discount dates must include timezone"
            )
        if valid_to and valid_to <= valid_from:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Discount period is invalid")
        rule = DiscountRule(
            id=uuid.uuid4(),
            category=normalized_category,
            percent_bps=percent_bps,
            priority=priority,
            valid_from=valid_from,
            valid_to=valid_to,
            active=True,
        )
        return await self._repository.save_discount_rule(rule)

    async def list_discount_rules(self) -> list[DiscountRule]:
        return await self._repository.list_discount_rules()

    async def snapshot(self) -> CatalogSnapshot:
        tariffs = [
            tariff
            for tariff in await self._repository.list_tariffs()
            if tariff.active and tariff.lifecycle is TariffLifecycle.PUBLISHED
        ]
        discount_rules = [
            rule for rule in await self._repository.list_discount_rules() if rule.active
        ]
        return CatalogSnapshot(tuple(tariffs), tuple(discount_rules))

    async def find_per_minute_tariff(
        self,
        group_id: str | None,
        moment: datetime.datetime,
    ) -> Tariff | None:
        """Return the applicable per-minute tariff for a workstation zone."""
        if moment.tzinfo is None:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid tariff lookup input")
        state = await self._zone_rate_state(group_id)
        zone_rate = state[0] if state is not None else None
        zone_updated_at = state[1] if state is not None else None
        if (
            zone_rate is not None
            and zone_rate <= 0
            and self._zone_rate_disabled_at(zone_rate, zone_updated_at, moment)
        ):
            return None
        matching = [
            tariff
            for tariff in await self._repository.find_tariffs(group_id, moment)
            if tariff.billing_mode is BillingMode.PER_MINUTE
        ]
        if group_id is not None:
            internal = [
                tariff
                for tariff in matching
                if tariff.tariff_key == self._zone_per_minute_tariff_key(group_id)
            ]
            if internal:
                # A restored old internal snapshot can be published again; the
                # current zone rate stays authoritative over stale snapshots.
                if zone_rate is not None:
                    current_internal = [
                        tariff for tariff in internal if tariff.price_per_minute_cents == zone_rate
                    ]
                    if current_internal:
                        internal = current_internal
                matching = internal
        return min(
            matching,
            key=lambda item: (item.price_per_minute_cents, item.duration_minutes, str(item.id)),
            default=None,
        )

    async def quote(
        self,
        duration_minutes: int,
        group_id: str | None,
        moment: datetime.datetime,
        discount_category: str | None = None,
        audience: TariffAudience = TariffAudience.ALL,
    ) -> Quote:
        if duration_minutes <= 0 or moment.tzinfo is None:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid quote input")
        try:
            buyer_audience = TariffAudience(audience)
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid tariff audience") from error
        tariffs = await self._repository.find_tariffs(group_id, moment, buyer_audience)
        state = await self._zone_rate_state(group_id)
        zone_rate = state[0] if state is not None else None
        zone_updated_at = state[1] if state is not None else None
        current_zone_available = any(
            self._is_current_zone_snapshot(tariff, group_id, zone_rate) for tariff in tariffs
        )
        zone_rate_disabled = zone_rate is not None and self._zone_rate_disabled_at(
            zone_rate, zone_updated_at, moment
        )
        matching = [
            tariff
            for tariff in tariffs
            if tariff.is_visible_to(moment, buyer_audience)
            and not (
                (current_zone_available or zone_rate_disabled)
                and self._is_stale_zone_tariff(tariff, group_id, zone_rate)
            )
            if tariff.billing_mode is BillingMode.PER_MINUTE
            or tariff.duration_minutes >= duration_minutes
        ]
        if not matching:
            raise ApplicationError(ErrorCode.NOT_FOUND, "No applicable tariff found")
        normalized_category = discount_category.strip().lower() if discount_category else None
        rules = await self._repository.find_discount_rules(normalized_category, moment)
        selected_rule = max(
            rules,
            key=lambda item: (item.priority, item.percent_bps, str(item.id)),
            default=None,
        )
        discount_percent_bps = selected_rule.percent_bps if selected_rule else 0
        tariff = min(
            matching,
            key=lambda item: (
                self._gross_price(item, duration_minutes, 1),
                item.duration_minutes,
                str(item.id),
            ),
        )
        price_before_discount_cents = self._gross_price(tariff, duration_minutes, 1)
        discount_amount_cents = price_before_discount_cents * discount_percent_bps // 10_000
        return Quote(
            tariff_id=tariff.id,
            duration_minutes=duration_minutes,
            price_cents=price_before_discount_cents - discount_amount_cents,
            price_before_discount_cents=price_before_discount_cents,
            discount_amount_cents=discount_amount_cents,
            discount_percent_bps=discount_percent_bps,
            discount_category=normalized_category,
        )

    async def quote_for_tariff(
        self,
        tariff_id: uuid.UUID,
        group_id: str | None,
        moment: datetime.datetime,
        discount_category: str | None = None,
        duration_minutes: int | None = None,
        quantity: int = 1,
        audience: TariffAudience = TariffAudience.ALL,
    ) -> Quote:
        if moment.tzinfo is None:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid quote input")
        tariff = await self._repository.get_tariff(tariff_id)
        try:
            buyer_audience = TariffAudience(audience)
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid tariff audience") from error
        if tariff is None or not tariff.applies_at(moment, group_id, buyer_audience):
            raise ApplicationError(ErrorCode.NOT_FOUND, "Selected tariff is not applicable")
        if await self._is_stale_zone_tariff_at(tariff, group_id, moment):
            raise ApplicationError(ErrorCode.NOT_FOUND, "Selected tariff is not applicable")
        if quantity <= 0 or duration_minutes is not None and duration_minutes <= 0:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid tariff quote quantity")
        normalized_category = discount_category.strip().lower() if discount_category else None
        rules = await self._repository.find_discount_rules(normalized_category, moment)
        selected_rule = max(
            rules,
            key=lambda item: (item.priority, item.percent_bps, str(item.id)),
            default=None,
        )
        discount_percent_bps = selected_rule.percent_bps if selected_rule else 0
        quoted_duration = duration_minutes or tariff.duration_minutes * quantity
        price_before_discount_cents = self._gross_price(tariff, quoted_duration, quantity)
        discount_amount_cents = price_before_discount_cents * discount_percent_bps // 10_000
        return Quote(
            tariff_id=tariff.id,
            duration_minutes=quoted_duration,
            price_cents=price_before_discount_cents - discount_amount_cents,
            price_before_discount_cents=price_before_discount_cents,
            discount_amount_cents=discount_amount_cents,
            discount_percent_bps=discount_percent_bps,
            discount_category=normalized_category,
        )

    @staticmethod
    def _gross_price(tariff: Tariff, duration_minutes: int, quantity: int) -> int:
        if tariff.billing_mode is BillingMode.PER_MINUTE:
            billable_minutes = max(0, duration_minutes - tariff.free_minutes)
            return billable_minutes * tariff.price_per_minute_cents
        units = max(quantity, math.ceil(duration_minutes / tariff.duration_minutes))
        return tariff.price_cents * units
