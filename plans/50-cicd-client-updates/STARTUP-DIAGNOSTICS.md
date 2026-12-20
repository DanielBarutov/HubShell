# TASK-50: причины deferred и полное логирование обновления

Статус: реализация по протоколу ниже. Связанные задачи: TASK-63 (общий
конвейер логов/Alloy), TASK-62 (ACL Desktop). Без реального Windows-ПК
пункты приёмки по PC9/VIP3 и native DPAPI/SCM/ACL остаются открытыми.

## Принцип

Любой отказ, отложение, откат, успех или падение обновления описывается
одной записью:

- `result` — прежний конечный результат для heartbeat/UI:
  `current | updated | deferred | unavailable | rolled_back | failed`;
- `reason` — стабильный machine-readable код `[a-z][a-z0-9_]{0,63}`
  (неизвестное не схлопывается в безликий `deferred`);
- `detail` — необязательная безопасная строка `key=value,...` длиной до 200
  символов, только `[A-Za-z0-9_.:+/=,-]`, без пробелов, путей, текста ошибок,
  секретов, содержимого ledger, хешей, токенов и ПДн.

`detail` строится из ограниченного набора: `error=<TypeName>`,
`hresult=0xXXXXXXXX`, `win32=<int>`, `http_status=<int>`,
`grpc_status=<StatusCode>`, `timeout=true`, `ledger_status=<...>`,
`outbox=N,portal=N,transfer=N,minute=N,server_events=N`,
`active=<bool>,pending=N,ledger_status=<none|Active|NeedsReview>`,
`stage=<journal stage>`, `enrollment=Pending|Disabled|Rejected`.

## Коды reason

Успех: `current`, `client_ready`, `service_ready`.

Отложение/готовность:
- `ledger_active` (detail `ledger_status=Active`)
- `ledger_needs_review` (detail `ledger_status=NeedsReview`)
- `pending_facts` (detail счётчиков outbox/portal/transfer/minute/server_events)
- `service_update_pending` (detail `stage=<stage>` или ошибка чтения журнала)
- `service_update_unavailable`
- `gui_not_ready` (detail `active=...,pending=...,ledger_status=...`)
- `update_state_fault` (detail `error=...,hresult=...`)
- `server_address_missing`
- `device_unbound`
- `device_token_unavailable`
- `device_not_enrolled` (detail `enrollment=...`)
- `legacy_update_pending`
- `release_unavailable` (detail типа ошибки/кода сети)
- `preflight_unavailable` (detail `http_status=...` / `grpc_status=...` /
  `timeout=true` / `http_error=...`)
- `preflight_rejected` (detail `http_status=...` / `error=...`)
- `preflight_failed` (неизвестный exit code/сбой процесса проверки; detail
  `exit_code=...`)
- `checkpoint_unconfirmed` (detail `confirmed=false`)
- `ledger_unreadable` (detail `error=<Type>,hresult=0x...[,win32=...]`)
- прежние причины Watchdog: `probe_timeout`, `close_failed`,
  `process_start_failed`, `pipe_unavailable`, `version_mismatch`, `gui_exited`,
  `confirmation_failed`, `interrupted_update`, `restore_failed`,
  `replace_failed`.
- прежние причины Worker: `stop_failed`, `stop_timeout`, `backup_failed`,
  `start_failed`, `start_timeout`, `ready_timeout`, `finalize_failed`,
  `target_mismatch`, `rollback_failed`, `unexpected_error`.

Новые коды добавить в allowlist Alloy и в `check_pipeline.py`; неизвестный
`reason` и `detail` с недопустимыми символами/длиной должны отбрасываться.

## Передача

- `--update-preflight`: дочерний процесс пишет атомарно
  `.update-preflight.json` (`attempt_id`, `result`, `reason`, `detail`,
  ≤1024 байт, проверка reparse/размера) и код выхода по таблице
  `UpdatePreflight.ToExitCode` (0 — готов; 2–5 прежние коды; 6–18 отдельные
  новые причины; 19 — `preflight_failed`; неизвестное — 1 с fallback
  `preflight_failed`). Watchdog удаляет старый файл до запуска, проверяет `attemptId` и при отсутствии/порче файла использует
  reason из кода выхода. В `client.log` preflight пишет безопасную строку
  с reason/detail.
- IPC: `UpdateIpcStatus` добавляет `ErrorDetail`; `ErrorCode` = reason.
  `UpdateIpcRequest` для `manual-result` добавляет `Reason`, `Detail`.
  Размер строки pipe остаётся ≤4096 байт.
- Локальный результат: `.startup-update-result` остаётся прежней строкой
  `result` для совместимости; рядом пишется `.startup-update-detail.json`
  (`result`, `reason`, `detail`, `attemptId`, ≤1024 байт, reparse/размер).
  Чтение detail валидирует коды и detail. Heartbeat отправляет
  `startup-update.result=<result>` и, если reason задан и отличается от
  result, `startup-update.reason=<reason>`.
- Прогресс: `UpdateProgress` получает необязательные `Reason`, `Detail`;
  окно HubUpdater показывает понятный текст, код и что делать.
- API/UI: backend уже принимает `error_code` (`[a-z0-9_.-]{1,64}`) в отчётах
  и capabilities; backend-схемы не меняются. Frontend `adapters.ts` читает
  `startup-update.reason=` и выводит текст + код + действие в
  `clientUpdateResult` (карточка ПК и таблица настроек). В независимой
  таблице настроек также показывается `error_code` и подсказка.

## Логи обновления

Единый формат (Event Log 3801 для Watchdog/Worker, `client.log` для
preflight/GUI):

```
update_stage attempt_id=<32hex> watchdog=<release> old=<release> target=<release>
  source=<manual|startup|recovery|unknown> stage=<stage> result=started
  reason=<reason|none> [detail=<safe>] elapsed_ms=<ms>
update_result attempt_id=<32hex> watchdog=<release> old=<release> target=<release>
  source=<manual|startup|recovery|unknown> stage=<stage>
  result=<current|updated|deferred|unavailable|rolled_back|failed>
  reason=<reason> [detail=<safe>] elapsed_ms=<ms> [exit_code=<int>]
```

(single line без переносов; поля в этом порядке). `stage`: `discover`,
`prepare`, `download`, `verify`, `preflight`, `close`, `replace`, `install`,
`stop_service`, `start_service`, `launch`, `readiness`, `readiness_timeout`,
`rollback`, `rolled_back`, `recovery`, `completed`, `failed`.
`release`: `commit-<7..40hex> | development | unknown` (+ прежние версии
`v?N.N.N`). На одну попытку — ровно одна строка `update_result`; успех:
`stage=completed result=current reason=current` или
`stage=completed result=updated reason=client_ready|service_ready`.
GUI-only успех логирует Watchdog (`client_ready`), service update — Worker
(`service_ready`); worker-owned попытку Watchdog не логирует. Неожиданное
исключение `UpdateWorker` логирует один `update_result` с полным набором
полей и `reason=unexpected_error`.

Alloy: 8 конфигов `win-client/deploy/alloy/pc*.alloy` и `check_pipeline.py`
принимают обе строки (`update_result`/`update_stage`), новые stage/reason/
result/`unknown` source и необязательный `detail` по строгой грамматике;
неизвестное отбрасывается. Общие правила/пути/категории не расширять —
это TASK-63.

## Проверки

- Linux: `dotnet test win-client/tests/GameClub.Client.Tests.csproj
  -c Release -p:Platform=x64`; сборки `GameClub.Client.Windows`,
  `GameClub.Client.Watchdog`, `UpdateWorker`, `Updater` Release win-x64 без
  предупреждений; `python3 -m py_compile
  win-client/deploy/alloy/check_pipeline.py`; запуск `check_pipeline.py`,
  если есть `alloy`; frontend tests + typecheck + production build; `git diff
  --check`.
- Не доказано Linux-проверками: native Windows DPAPI/ACL/SCM/WTS/pipe,
  реальные Alloy/Loki на ПК, PC9/VIP3. Их результат фиксируется отдельно.
