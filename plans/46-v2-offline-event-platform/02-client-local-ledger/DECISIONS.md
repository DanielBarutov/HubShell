# Ledger V2 — ключевые решения: signed snapshot + local journal

## Signed snapshot
- Сервер владеет выпуском snapshot (`OfflineSessionSnapshot`, protobuf, deterministic payload, Ed25519 подпись); ключи только на сервере, private key вне Git.
- Snapshot привязан к device и содержит balance, debt limit, queue пакетов, login grant, каталог тарифов (снимки цен/зоны/времени, не mutable ссылки) и версию правил; TTL нового входа и policy проверяет клиентский verifier (device/TTL/policy).
- Одна PostgreSQL-транзакция: Session + snapshot bytes + key_id + payload hash + exclusive lease + audit + `LoginSnapshotIssued` outbox. Повтор возвращает исходные bytes, не новый snapshot (migration 0068).
- Несовпадение snapshot_id/version в local fact с active lease → stop до inbox/chain/audit/outbox; snapshot/lease/audit publish остаются атомарны.
- Snapshot-verify обязателен до ledger; неподписанный/чужой device/TTL/policy violations → access-gate, не financial proof.

## Local journal (ClientLedger)
- Клиент является локальным владельцем V2 session decisions после valid snapshot — pending-facts, не финансовый proof; сервер остаётся владельцем баланса и итогового решения.
- Atomic local transaction: state mutation + immutable ledger fact + ClientOutbox одной локальной операцией (temp file → flush → atomic replace); не может существовать только в памяти.
- Fact types: LOGIN_GRANT_CONSUME, LOGIN_GRANT_BURN, PACKAGE_PURCHASE, PACKAGE_CONSUME, PER_MINUTE_DEBIT, PACKAGE_BURN, SESSION_STOP, DEPOSIT_CREDIT, REFUND, CORRECTION; sums в integer cents.
- Ledger не мутирует баланс; пополнение (BalanceCreditApplied) — идемпотентная delta с deposit_operation_id, только сервером.
- Crash/reboot не оставляют применённое списание без события или событие без списания.
- Clock rollback / разрыв цепочки / reuse sequence / несовпадение snapshot → NEEDS_REVIEW; новые финансовые действия запрещены до синхронизации.

## Общие принципы
- Kafka at-least-once; дедупликация via inbox/outbox + operation_id + idempotency, не single-execution.
- Heartbeat — наличие устройства + watermarks, не financial confirmation, не замена журнала.
- V2-only cutover: V1 runtime/fallback удаляются; V1-сессии не переносятся.
