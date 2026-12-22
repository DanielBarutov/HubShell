import dataclasses
import datetime
import hashlib
import re
import secrets
import uuid
from collections.abc import Mapping, Sequence

from anyio import CapacityLimiter, to_thread

from gameclub_backend.application.errors import ApplicationError, ErrorCode
from gameclub_backend.modules.auth.domain import Principal, SubjectType
from gameclub_backend.modules.client_groups.application.ports import ClientGroupRepository
from gameclub_backend.modules.clients.application.bonus import (
    BonusCommand,
    BonusEarningCommand,
    BonusGameQuote,
    BonusOperation,
)
from gameclub_backend.modules.clients.application.bonus_reporting import BonusReport
from gameclub_backend.modules.clients.application.history import (
    HistoryEntry,
    HistoryKind,
    HistoryPosition,
    MinuteSessionHistory,
    PackageHistory,
    ProductSaleHistory,
    SessionHistory,
    build_balance_history,
    describe_package_purchases,
    describe_product_sales,
    describe_session,
    page_history,
    read_legacy_minute_sessions,
)
from gameclub_backend.modules.clients.application.ports import ClientRepository, Clock
from gameclub_backend.modules.clients.bonus import (
    BonusOperationKind,
    BonusPolicy,
    BonusSource,
    BonusWallet,
)
from gameclub_backend.modules.clients.domain import (
    BalanceOperation,
    BalanceOperationType,
    Client,
    Nickname,
    PhoneNumber,
    normalize_phone,
)
from gameclub_backend.modules.payment_methods.domain import (
    PaymentPart,
    normalize_payment_parts,
    validate_mixed_cash_transfer,
)

# Keep password-verification cost for accounts that cannot authenticate.
_DUMMY_PASSWORD_HASH = f"scrypt${'00' * 16}${'00' * 64}"


class UtcClock:
    def now(self) -> datetime.datetime:
        return datetime.datetime.now(datetime.UTC)


class ClientService:
    async def read_bonus_report(
        self, start_at: datetime.datetime, end_at: datetime.datetime
    ) -> BonusReport:
        if start_at.tzinfo is None or end_at.tzinfo is None or start_at >= end_at:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT, "Bonus report requires an aware [start, end) period"
            )
        return await self._repository.read_bonus_report(
            start_at.astimezone(datetime.UTC), end_at.astimezone(datetime.UTC)
        )

    def __init__(
        self,
        repository: ClientRepository,
        clock: Clock | None = None,
        groups: ClientGroupRepository | None = None,
    ) -> None:
        self._repository = repository
        self._clock = clock or UtcClock()
        self._groups = groups
        self._password_workers = CapacityLimiter(2)

    async def _default_group_id(self) -> str | None:
        if self._groups is None:
            return None
        group = await self._groups.get_default()
        return group.id if group is not None else None

    async def create(
        self,
        nickname: str,
        phone: str | None = None,
        discount_category: str | None = None,
        client_group_id: str | None = None,
    ) -> Client:
        try:
            normalized_nickname = Nickname(nickname).value
        except ValueError as error:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT,
                str(error),
            ) from error
        try:
            normalized_phone = PhoneNumber(phone).value if phone else None
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error

        selected_group_id = await self._resolve_group_id(client_group_id)
        now = self._clock.now()
        client = Client(
            id=uuid.uuid4(),
            nickname=normalized_nickname,
            phone=normalized_phone or None,
            discount_category=discount_category,
            balance_cents=0,
            balance_bonus=0,
            created_at=now,
            updated_at=now,
            client_group_id=selected_group_id,
        )
        try:
            return await self._repository.save(client)
        except ValueError as error:
            raise ApplicationError(ErrorCode.CONFLICT, str(error)) from error

    async def register_portal(
        self,
        nickname: str,
        phone: str,
        password: str,
    ) -> Client:
        normalized_nickname = nickname.strip()
        normalized_phone = phone.strip()
        self._validate_portal_password(password)
        try:
            Nickname(normalized_nickname)
            canonical_phone = PhoneNumber(normalized_phone).value
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        if await self._repository.get_by_nickname(normalized_nickname) is not None:
            raise ApplicationError(ErrorCode.CONFLICT, "Nickname is already registered")
        if await self._repository.get_by_phone(canonical_phone) is not None:
            raise ApplicationError(ErrorCode.CONFLICT, "Phone is already registered")

        now = self._clock.now()
        client = Client(
            id=uuid.uuid4(),
            nickname=normalized_nickname,
            phone=canonical_phone,
            discount_category=None,
            balance_cents=0,
            balance_bonus=0,
            created_at=now,
            updated_at=now,
            password_hash=await to_thread.run_sync(
                self._hash_password, password, limiter=self._password_workers
            ),
            client_group_id=await self._default_group_id(),
        )
        try:
            return await self._repository.save(client)
        except ValueError as error:
            raise ApplicationError(ErrorCode.CONFLICT, str(error)) from error

    async def authenticate_portal(self, identifier: str, password: str) -> Client:
        client = await self._find_login_client(identifier)
        if client is None or client.blocked_at is not None:
            raise ApplicationError(ErrorCode.UNAUTHENTICATED, "Invalid client credentials")
        if client.password_reset_required:
            if password.strip():
                raise ApplicationError(ErrorCode.UNAUTHENTICATED, "Invalid client credentials")
            try:
                return await self._repository.consume_password_reset_login(
                    client.id,
                    self._clock.now(),
                )
            except ValueError as error:
                raise ApplicationError(
                    ErrorCode.UNAUTHENTICATED,
                    "Invalid client credentials",
                ) from error
        self._validate_portal_password(password)
        if not await to_thread.run_sync(
            self._verify_password, password, client.password_hash, limiter=self._password_workers
        ):
            raise ApplicationError(ErrorCode.UNAUTHENTICATED, "Invalid client credentials")
        return client

    async def verify_account_password(self, identifier: str, password: str) -> uuid.UUID | None:
        """Verify a password without permitting or consuming a Windows reset login."""
        if not password.strip() or not 4 <= len(password) <= 128:
            return None
        client = await self._find_login_client(identifier, canonical_phone_only=True)
        password_hash = self._enabled_password_hash(client)
        matched = await to_thread.run_sync(
            self._verify_password,
            password,
            password_hash or _DUMMY_PASSWORD_HASH,
            limiter=self._password_workers,
        )
        return client.id if client is not None and password_hash and matched else None

    async def account_password_enabled(self, client_id: uuid.UUID) -> bool:
        """Return whether the account can use password-backed authentication."""
        return bool(self._enabled_password_hash(await self._repository.get(client_id)))

    async def read_enabled_account_balance(self, client_id: uuid.UUID) -> int | None:
        """Return the monetary balance only if the same account snapshot permits access."""
        client = await self._repository.get(client_id)
        if client is None or not self._enabled_password_hash(client):
            return None
        return client.balance_cents

    @staticmethod
    def _enabled_password_hash(client: Client | None) -> str | None:
        if client is None or client.blocked_at is not None or client.password_reset_required:
            return None
        return client.password_hash

    async def _find_login_client(
        self, identifier: str, *, canonical_phone_only: bool = False
    ) -> Client | None:
        identifier = identifier.strip()
        if not identifier:
            return None
        client = await self._repository.get_by_nickname(identifier)
        if client is None:
            if canonical_phone_only and not re.fullmatch(r"\+?7[0-9]{10}", identifier):
                return None
            phone = normalize_phone(identifier)
            if len(phone) == 11 and phone.startswith("7"):
                return await self._repository.get_by_phone(phone)
        return client

    async def update(
        self,
        client_id: uuid.UUID,
        nickname: str,
        phone: str | None = None,
        discount_category: str | None = None,
        client_group_id: str | None = None,
    ) -> Client:
        client = await self.get(client_id)
        try:
            normalized_nickname = Nickname(nickname).value
            normalized_phone = PhoneNumber(phone).value if phone else None
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        selected_group_id = client.client_group_id
        if client_group_id is not None:
            selected_group_id = await self._resolve_group_id(client_group_id)
        return await self._repository.save(
            dataclasses.replace(
                client,
                nickname=normalized_nickname,
                phone=normalized_phone or None,
                discount_category=discount_category.strip() if discount_category else None,
                client_group_id=selected_group_id,
                updated_at=self._clock.now(),
            )
        )

    async def delete(self, client_id: uuid.UUID) -> None:
        client = await self.get(client_id)
        await self._repository.save(dataclasses.replace(client, blocked_at=self._clock.now()))

    async def reset_password(self, client_id: uuid.UUID) -> None:
        client = await self.get(client_id)
        await self._repository.save(
            dataclasses.replace(
                client,
                password_hash=None,
                password_reset_required=True,
                password_reset_login_used=False,
                updated_at=self._clock.now(),
            )
        )

    async def set_portal_password(self, client_id: uuid.UUID, password: str) -> Client:
        self._validate_portal_password(password)
        client = await self.get(client_id)
        if client.blocked_at is not None:
            raise ApplicationError(ErrorCode.UNAUTHENTICATED, "Invalid client credentials")
        return await self._repository.save(
            dataclasses.replace(
                client,
                password_hash=await to_thread.run_sync(
                    self._hash_password, password, limiter=self._password_workers
                ),
                password_reset_required=False,
                password_reset_login_used=False,
                updated_at=self._clock.now(),
            )
        )

    @staticmethod
    def _hash_password(password: str) -> str:
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=2**14,
            r=8,
            p=1,
        )
        return f"scrypt${salt.hex()}${digest.hex()}"

    @staticmethod
    def _verify_password(password: str, encoded: str | None) -> bool:
        if not encoded or not encoded.startswith("scrypt$"):
            return False
        try:
            _, salt_hex, digest_hex = encoded.split("$", maxsplit=2)
            salt = bytes.fromhex(salt_hex)
            expected = bytes.fromhex(digest_hex)
            actual = hashlib.scrypt(
                password.encode("utf-8"),
                salt=salt,
                n=2**14,
                r=8,
                p=1,
            )
        except (TypeError, ValueError):
            return False
        return secrets.compare_digest(actual, expected)

    @staticmethod
    def _validate_portal_password(password: str) -> None:
        if not password.strip() or not 4 <= len(password) <= 128:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT,
                "Password must contain from 4 to 128 characters",
            )

    async def search(self, query: str, field: str) -> list[Client]:
        normalized_query = query.strip().lower()
        if field not in {"nickname", "phone"}:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT,
                "Search field must be nickname or phone",
            )
        if field == "nickname" and len(normalized_query) < 3:
            raise ApplicationError(
                ErrorCode.INVALID_ARGUMENT,
                "Nickname search starts at 3 characters",
            )
        if field == "phone":
            normalized_query = normalize_phone(normalized_query)
            if len(normalized_query) < 4:
                raise ApplicationError(
                    ErrorCode.INVALID_ARGUMENT,
                    "Phone search starts at 4 digits",
                )
        return await self._repository.search(normalized_query, field)

    async def list_clients(self) -> list[Client]:
        return await self._repository.list_clients()

    async def get(self, client_id: uuid.UUID) -> Client:
        client = await self._repository.get(client_id)
        if client is None:
            raise ApplicationError(ErrorCode.NOT_FOUND, "Client not found")
        return client

    async def _resolve_group_id(self, group_id: str | None) -> str | None:
        selected = group_id.strip().lower() if group_id else await self._default_group_id()
        if self._groups is None:
            return selected
        if selected is None:
            raise ApplicationError(ErrorCode.CONFLICT, "Default client group is not configured")
        group = await self._groups.get(selected)
        if group is None or not group.active:
            raise ApplicationError(ErrorCode.CONFLICT, "Client group is not active")
        return group.id

    async def list_operations(
        self,
        client_id: uuid.UUID,
        limit: int = 50,
    ) -> list[BalanceOperation]:
        await self.get(client_id)
        bounded_limit = max(1, min(limit, 100))
        return await self._repository.list_operations(client_id, bounded_limit)

    async def read_history(
        self,
        principal: Principal,
        client_id: uuid.UUID,
        start_at: datetime.datetime,
        end_at: datetime.datetime,
        kind: HistoryKind | None,
        session_id: uuid.UUID | None,
        before: HistoryPosition | None,
        limit: int,
        read_sessions: SessionHistory | None = None,
        read_product_sales: ProductSaleHistory | None = None,
        read_packages: PackageHistory | None = None,
        read_minute_sessions: MinuteSessionHistory | None = None,
    ) -> tuple[list[HistoryEntry], HistoryPosition | None]:
        if principal.subject_type != SubjectType.OPERATOR or not principal.can("clients.manage"):
            raise ApplicationError(
                ErrorCode.PERMISSION_DENIED, "Client history requires clients.manage"
            )
        if (
            start_at.utcoffset() is None
            or end_at.utcoffset() is None
            or not datetime.timedelta(0) < end_at - start_at <= datetime.timedelta(days=31)
            or not 1 <= limit <= 100
            or (session_id is not None and kind not in (None, HistoryKind.MINUTES))
            or (
                before is not None
                and (
                    before.occurred_at.utcoffset() is None
                    or not start_at <= before.occurred_at < end_at
                )
            )
        ):
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Invalid client history filters")
        await self.get(client_id)
        entries = []
        purchase_debits: dict[str, int] = {}
        if (
            read_product_sales is not None
            and session_id is None
            and kind in (None, HistoryKind.DEBIT, HistoryKind.PRODUCT_SALE)
        ):
            sales, purchase_debits = describe_product_sales(
                await read_product_sales(client_id, start_at, end_at)
            )
            if kind != HistoryKind.DEBIT:
                entries.extend(sales)
        if (
            read_packages is not None
            and session_id is None
            and kind in (None, HistoryKind.DEBIT, HistoryKind.PACKAGE_PURCHASE)
        ):
            packages, package_debits = describe_package_purchases(
                await read_packages(client_id, start_at, end_at)
            )
            purchase_debits.update(package_debits)
            if kind != HistoryKind.DEBIT:
                entries.extend(packages)
        if kind in (None, HistoryKind.TOP_UP, HistoryKind.MINUTES, HistoryKind.DEBIT):
            operations = await self._repository.read_balance_history(client_id, start_at, end_at)
            legacy_minutes = (
                await read_legacy_minute_sessions(client_id, operations, read_minute_sessions)
                if read_minute_sessions is not None and kind != HistoryKind.TOP_UP
                else {}
            )
            entries.extend(
                build_balance_history(operations, kind, session_id, purchase_debits, legacy_minutes)
            )
        if read_sessions is not None and session_id is None and kind in (None, HistoryKind.SESSION):
            entries.extend(
                describe_session(session, start_at)
                for session in await read_sessions(client_id, start_at, end_at)
            )
        return page_history(entries, before, limit)

    async def top_up(
        self,
        client_id: uuid.UUID,
        amount_cents: int,
        bonus_amount: int,
        reason: str,
        actor_id: str,
        idempotency_key: str,
        payment_parts: Sequence[PaymentPart | Mapping[str, object]] | None = None,
    ) -> tuple[Client, BalanceOperation]:
        normalized_key = self._required_idempotency_key(idempotency_key)
        normalized_reason = reason.strip()
        normalized_actor = actor_id.strip()
        try:
            normalized_parts = normalize_payment_parts(payment_parts, amount_cents)
            if any(part.method not in {"cash", "transfer"} for part in normalized_parts):
                raise ValueError("Top-up payment supports cash or transfer")
            validate_mixed_cash_transfer(normalized_parts)
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        existing = await self._repository.get_operation_by_key(normalized_key)
        if existing is not None:
            self._validate_existing_operation(
                existing,
                client_id=client_id,
                amount_cents=amount_cents,
                bonus_amount=bonus_amount,
                reason=normalized_reason,
                actor_id=normalized_actor,
                operation_type=BalanceOperationType.TOP_UP,
                payment_parts=normalized_parts,
            )
            return await self.get(client_id), existing
        client = await self.get(client_id)
        try:
            updated = client.top_up(amount_cents, bonus_amount, self._clock.now())
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        try:
            operation = BalanceOperation(
                id=uuid.uuid4(),
                client_id=client_id,
                amount_cents=amount_cents,
                bonus_amount=bonus_amount,
                reason=normalized_reason,
                actor_id=normalized_actor,
                idempotency_key=normalized_key,
                created_at=self._clock.now(),
                operation_type=BalanceOperationType.TOP_UP,
                payment_parts=normalized_parts,
            )
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        try:
            applied_client, applied_operation = await self._repository.apply_balance_operation(
                updated,
                operation,
            )
        except ValueError as error:
            error_code = (
                ErrorCode.NOT_FOUND if str(error) == "Client not found" else ErrorCode.CONFLICT
            )
            raise ApplicationError(error_code, str(error)) from error
        self._validate_existing_operation(
            applied_operation,
            client_id=client_id,
            amount_cents=amount_cents,
            bonus_amount=bonus_amount,
            reason=normalized_reason,
            actor_id=normalized_actor,
            operation_type=BalanceOperationType.TOP_UP,
            payment_parts=normalized_parts,
        )
        return applied_client, applied_operation

    async def get_bonus_wallet(self, client_id: uuid.UUID) -> BonusWallet:
        try:
            return await self._repository.get_bonus_wallet(client_id)
        except ValueError as error:
            raise ApplicationError(ErrorCode.NOT_FOUND, str(error)) from error

    async def adjust_bonus(
        self,
        client_id: uuid.UUID,
        amount_cents: int,
        principal: Principal,
        reason: str,
        idempotency_key: str,
    ) -> BonusOperation:
        if principal.subject_type is not SubjectType.OPERATOR or not principal.can(
            "clients.manage"
        ):
            raise ApplicationError(ErrorCode.PERMISSION_DENIED, "Bonus adjustment is not permitted")
        key = self._required_idempotency_key(idempotency_key)
        try:
            command = BonusCommand(
                client_id,
                BonusOperationKind.ADJUST,
                amount_cents,
                principal.subject_id,
                reason,
                f"operator-bonus:{key}",
            )
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        return await self.apply_bonus_operation(command)

    async def apply_bonus_operation(self, command: BonusCommand) -> BonusOperation:
        """Internal owner port; callers supply authorized, server-calculated commands."""
        try:
            return await self._repository.apply_bonus_operation(command, self._clock.now())
        except ValueError as error:
            code = ErrorCode.NOT_FOUND if str(error) == "Client not found" else ErrorCode.CONFLICT
            raise ApplicationError(code, str(error)) from error

    async def list_bonus_operations(
        self, client_id: uuid.UUID, limit: int = 100
    ) -> list[BonusOperation]:
        await self.get(client_id)
        return await self._repository.list_bonus_operations(client_id, limit)

    async def list_bonus_operations_by_prefix(
        self, client_id: uuid.UUID, prefix: str
    ) -> list[BonusOperation]:
        return await self._repository.read_bonus_operations_by_prefix(client_id, prefix)

    async def begin_bonus_session(self, client_id: uuid.UUID, session_id: uuid.UUID) -> BonusPolicy:
        try:
            return await self._repository.begin_bonus_session(client_id, session_id)
        except ValueError as error:
            code = ErrorCode.NOT_FOUND if str(error) == "Client not found" else ErrorCode.CONFLICT
            raise ApplicationError(code, str(error)) from error

    async def get_bonus_policy(
        self, client_id: uuid.UUID | None = None, session_id: uuid.UUID | None = None
    ) -> BonusPolicy:
        try:
            return await self._repository.get_bonus_policy(client_id, session_id)
        except ValueError as error:
            code = ErrorCode.NOT_FOUND if str(error) == "Client not found" else ErrorCode.CONFLICT
            raise ApplicationError(code, str(error)) from error

    async def update_bonus_policy(
        self, policy: BonusPolicy, principal: Principal, idempotency_key: str
    ) -> BonusPolicy:
        if principal.subject_type is not SubjectType.OPERATOR or not principal.can(
            "settings.manage"
        ):
            raise ApplicationError(
                ErrorCode.PERMISSION_DENIED, "Bonus settings change is not permitted"
            )
        key = self._required_idempotency_key(idempotency_key)
        try:
            return await self._repository.update_bonus_policy(
                policy, principal.subject_id, key, self._clock.now()
            )
        except ValueError as error:
            raise ApplicationError(ErrorCode.CONFLICT, str(error)) from error

    async def confirm_bonus_earning(self, command: BonusEarningCommand) -> None:
        try:
            await self._repository.confirm_bonus_earning(command, self._clock.now())
        except ValueError as error:
            raise ApplicationError(ErrorCode.CONFLICT, str(error)) from error

    async def finish_bonus_session(self, client_id: uuid.UUID, session_id: uuid.UUID) -> None:
        try:
            await self._repository.finish_bonus_session(client_id, session_id, self._clock.now())
        except ValueError as error:
            raise ApplicationError(ErrorCode.CONFLICT, str(error)) from error

    async def get_pending_bonus_cents(self, client_id: uuid.UUID) -> int:
        await self.get(client_id)
        return await self._repository.get_pending_bonus_cents(client_id)

    async def quote_bonus_game(
        self,
        client_id: uuid.UUID,
        price_cents: int,
        use_bonus: bool,
        session_id: uuid.UUID | None = None,
        *,
        include_session_reserved: bool = False,
    ) -> BonusGameQuote:
        if not isinstance(use_bonus, bool):
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Bonus choice must be a boolean")
        try:
            state = await self._repository.get_bonus_payment_state(client_id, session_id)
            spendable = state.wallet.available_cents + (
                state.session_reserved_cents if include_session_reserved else 0
            )
            allowed = (
                state.program_enabled
                and state.policy.enabled
                and state.balance_cents >= 0
                and spendable > 0
                and state.policy.payment_limit_bps > 0
                and price_cents > 0
            )
            payment = state.policy.payment(
                price_cents,
                spendable,
                state.balance_cents,
                use_bonus=use_bonus and state.program_enabled,
            )
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        can_pay = payment.money_cents == 0 or await self.can_debit(
            client_id, payment.money_cents, allow_negative_balance=True
        )
        rate = state.policy.rate(BonusSource.GAME)
        # Minute previews include the fractional reward already carried by this source.
        previous_money = state.session_minute_money_cents if include_session_reserved else 0
        earned = (
            previous_money + payment.money_cents
        ) * rate // 10000 - previous_money * rate // 10000
        return BonusGameQuote(
            state.policy.rate(BonusSource.GAME),
            price_cents,
            payment.bonus_cents,
            payment.money_cents,
            earned,
            state.policy.payment_limit_bps,
            state.wallet.available_cents,
            state.wallet.reserved_cents,
            allowed,
            can_pay,
        )

    async def debit(
        self,
        client_id: uuid.UUID,
        amount_cents: int,
        reason: str,
        actor_id: str,
        idempotency_key: str,
        allow_negative_balance: bool = False,
    ) -> tuple[Client, BalanceOperation]:
        normalized_key = self._required_idempotency_key(idempotency_key)
        normalized_reason = reason.strip()
        normalized_actor = actor_id.strip()
        existing = await self._repository.get_operation_by_key(normalized_key)
        if existing is not None:
            self._validate_existing_operation(
                existing,
                client_id=client_id,
                amount_cents=-amount_cents,
                bonus_amount=0,
                reason=normalized_reason,
                actor_id=normalized_actor,
                operation_type=BalanceOperationType.DEBIT,
                payment_parts=(),
            )
            return await self.get(client_id), existing
        client = await self.get(client_id)
        minimum_balance_cents = 0
        if allow_negative_balance and self._groups is not None and client.client_group_id:
            group = await self._groups.get(client.client_group_id)
            if group is not None and group.active:
                minimum_balance_cents = group.minimum_balance_cents
        try:
            updated = client.debit(
                amount_cents,
                self._clock.now(),
                minimum_balance_cents=minimum_balance_cents,
            )
        except ValueError as error:
            raise ApplicationError(ErrorCode.CONFLICT, str(error)) from error
        try:
            operation = BalanceOperation(
                id=uuid.uuid4(),
                client_id=client_id,
                amount_cents=-amount_cents,
                bonus_amount=0,
                reason=normalized_reason,
                actor_id=normalized_actor,
                idempotency_key=normalized_key,
                created_at=self._clock.now(),
                operation_type=BalanceOperationType.DEBIT,
                payment_parts=(),
            )
        except ValueError as error:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, str(error)) from error
        try:
            applied_client, applied_operation = await self._repository.apply_balance_operation(
                updated,
                operation,
                minimum_balance_cents=minimum_balance_cents,
            )
        except ValueError as error:
            message = str(error)
            raise ApplicationError(ErrorCode.CONFLICT, message) from error
        self._validate_existing_operation(
            applied_operation,
            client_id=client_id,
            amount_cents=-amount_cents,
            bonus_amount=0,
            reason=normalized_reason,
            actor_id=normalized_actor,
            operation_type=BalanceOperationType.DEBIT,
            payment_parts=(),
        )
        return applied_client, applied_operation

    async def can_debit(
        self,
        client_id: uuid.UUID,
        amount_cents: int,
        allow_negative_balance: bool = False,
    ) -> bool:
        """Return whether a future debit is permitted without changing the ledger."""
        if amount_cents < 0:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Debit amount must not be negative")
        client = await self.get(client_id)
        minimum_balance_cents = 0
        if allow_negative_balance and self._groups is not None and client.client_group_id:
            group = await self._groups.get(client.client_group_id)
            if group is not None and group.active:
                minimum_balance_cents = group.minimum_balance_cents
        return client.balance_cents - amount_cents >= minimum_balance_cents

    @staticmethod
    def _required_idempotency_key(value: str) -> str:
        normalized = value.strip()
        if not normalized or len(normalized) > 128:
            raise ApplicationError(ErrorCode.INVALID_ARGUMENT, "Idempotency key is required")
        return normalized

    @staticmethod
    def _validate_existing_operation(
        operation: BalanceOperation,
        *,
        client_id: uuid.UUID,
        amount_cents: int,
        bonus_amount: int,
        reason: str,
        actor_id: str,
        operation_type: BalanceOperationType,
        payment_parts: tuple[PaymentPart, ...] = (),
    ) -> None:
        if operation.client_id != client_id:
            raise ApplicationError(
                ErrorCode.CONFLICT,
                "Idempotency key belongs to another client",
            )
        if (
            operation.operation_type is not operation_type
            or operation.amount_cents != amount_cents
            or operation.bonus_amount != bonus_amount
            or operation.reason != reason
            or operation.actor_id != actor_id
            or operation.payment_parts != payment_parts
        ):
            raise ApplicationError(
                ErrorCode.CONFLICT,
                "Idempotency key belongs to another balance operation",
            )
