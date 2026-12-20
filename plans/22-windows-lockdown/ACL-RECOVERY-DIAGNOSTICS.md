# ACL Desktop: классификация сбоев, повтор и восстановление (TASK-62)

Статус: `in_progress` — реализация и Linux-проверки выполнены; разбор логов
PC9/VIP3 и проверка сценариев на реальном Windows-ПК остаются открытыми.
Связано с TASK-50 и TASK-63; общий сбор логов и причины deferred обновления
сюда не входят.

## Цель

Отличить ожидаемую гонку старта Watchdog/pipe от реального отказа Windows ACL,
не скрыть реальный отказ подавлением дублей и показать оператору безопасную
причину. Desktop при любом отказе остаётся защищённым: применение не считается
успешным, пока ACL не подтверждён проверкой `ReadOnlyDesktop`.

## Причины и границы

Единый безопасный классификатор (чистый helper, общий для GUI и Watchdog):

- ожидаемая гонка старта: `pipe_not_ready` (pipe отсутствует/занят/не успел
  подключиться за отведённое время), `service_starting` (pipe есть, но сервер
  ещё не готов: PID/сессия сервера недоступны);
- реальные отказы: `access_denied`, `acl_changed`, `desktop_writable`,
  `redirected_path`, `timeout`, `io_error`, `protected_state_error`,
  `invalid_state`, `windows_error`, `operation_failed`, а также существующие
  `policy_conflict`, `layout_missing` для политик/раскладки;
- у каждой ошибки сохраняются `stage`, `hresult` (hex `0x........`), `win32`
  (если есть); сырой текст исключения и произвольные пути в структурированную
  строку/отчёт/heartbeat не попадают. Для ошибок ACL допускается только
  штатный путь Desktop по действующему правилу `CLIENT-RESTRICTIONS.md`;
- `WindowsDesktopAclClient.SyncAsync` больше не сворачивает любую ошибку канала
  в `IOException("Desktop ACL service is unavailable")`: ошибка классифицируется
  внутри (с развёрткой inner exception), отмена по внешнему токену
  пробрасывается как `OperationCanceledException`, результат отказа возвращается
  как `DesktopAclResult` с безопасными кодами. Протокол `HubShell.DesktopAcl`
  остаётся совместимым со старыми клиентами: список `Reason` в ответе сервиса не
  расширяется неизвестными старым клиентам значениями; новые причины канала
  (`pipe_not_ready`, `service_starting`, `timeout`) используются в GUI-логах,
  статусе и отчёте heartbeat.

## Повтор и логирование

Общий чистый трекер попыток/серии отказов (тестируется на Linux):

- быстрая серия: до 5 попыток (`attempts=1..5`);
- задержка перед следующей попыткой после неудачи: `1s, 2s, 4s, 8s`; после
  исчерпания быстрой серии — `30s` с потолком, попытки продолжаются (защита
  должна вернуться сама);
- каждая уникальная причина в серии логируется один раз; повтор той же причины
  увеличивает счётчик без новой строки; смена причины логирует новую уникальную
  строку со следующим номером попытки;
- при исчерпании быстрой серии (5 неудач) один раз пишется итоговая строка
  `outcome=failed ... attempts=5 elapsed_ms=...`; для ожидаемой гонки старта
  именно на этом пороге отказ становится видимым оператору (до порога —
  только `outcome=retry`);
- обязательный итог после любого отказа: при успехе — одна строка
  `outcome=recovered ... reason=<последняя причина> hresult=... [win32=...]
  attempts=<всего> elapsed_ms=<от первой неудачи>`; при первом успехе без
  отказов — существующая `applied`/`restored`/`lifted` с `attempts=1
  elapsed_ms=<длительность попытки>`;
- успех сбрасывает серию: новый отказ после успеха снова логируется, дубли
  прошлой серии его не подавляют; успех также пишется, даже если повтор не
  переприменял уже применённое состояние (явный `recovered`);
- одна и та же строка не подавляется между разными `operation`/`stage`/
  `reason`/кодами; счётчик и время считаются по монотонному времени.

Формат структурированной строки GUI `windows-restrictions` (INFO, совместим с
текущими полями; новые поля — в конце, поэтому старые строки остаются
валидными для Alloy):

```text
outcome=<failed|retry|applied|restored|lifted|recovered> operation=<...> stage=<...>
[setting=<...>] [settings=<...>] version=<...>
[reason=<...> hresult=0x........ [win32=<n>] [path="..."]]
[attempts=<n> elapsed_ms=<n>]
```

- `retry` используется только для ожидаемой гонки старта до порога;
- `recovered` заменяет `applied`/`restored` в том проходе, где серия завершилась
  успехом, и содержит последнюю причину, `attempts` и `elapsed_ms`;
- для `failed`/`retry` обязательны `reason`, `hresult` и (если есть) `win32`;
- Watchdog пишет те же поля в Event Log с префиксом `Desktop ACL:` (без
  `version`/`settings`); при отказе `Handle` выставляет `_restrictionDirty` и
  сервис сам повторяет защиту до подтверждённого успеха, не полагаясь только на
  следующий запрос GUI;
- `WindowsRestrictionsCoordinator` не сбрасывает и не подавляет диагностику
  так, чтобы терять восстановление или новый отказ; ожидаемая гонка старта до
  порога не выставляет `_failed`, не отдаёт `failedVersion`/`failedReason` в
  heartbeat и не показывает оператору ошибку, но вход остаётся заблокирован
  (`!_initialized`/несовпадение версии);
- реальный отказ (или исчерпание гонки старта) выставляет `_failed`,
  `_failedLocally`, безопасный код причины, блокирует вход и отображается в
  локальном статусе GUI; успешное восстановление снимает ошибку и отдаёт
  `appliedVersion`.

## Статус, heartbeat и оператор

- `WindowsRestrictionsReportSnapshot` получает `FailedReason` (безопасный код);
  heartbeat передаёт его в новом обратимом поле
  `WindowsRestrictionsReport.failed_reason = 3` рядом с `failed_version`.
  Пустой отчёт, как и раньше, сбрасывает `applied_version`, `failed_version` и
  `failed_reason`; старый сервер игнорирует новое поле, новый сервер принимает
  отсутствие поля от старого клиента.
- Backend проверяет `failed_reason` по общему allowlist безопасных кодов и
  отклоняет неизвестное непустое значение `INVALID_ARGUMENT`; хранит и отдаёт
  его в HTTP `windows_restrictions_failed_reason` без миграции (JSONB уже есть).
- Frontend показывает у ПК статус «Ошибка» с безопасным кодом причины (например,
  в подписи/подсказке) и продолжает различать «Ожидает применения» / «Применено»;
  ошибка ACL никогда не отображается как успех.
- GUI-подсказка статуса также содержит безопасный код реального отказа; для
  ожидаемой гонки старта ошибка не показывается.

## Alloy, контракты, планы

- Regex `windows-restrictions` и drop-allowlist во всех 8 `pc*.alloy`:
  добавить исходы `retry|recovered`, причины `pipe_not_ready|service_starting|
  timeout`, необязательные `attempts=<n> elapsed_ms=<n>` после `path`; старые
  строки без новых полей продолжают проходить. Не менять общие правила
  Event Log/файлового конвейера (это TASK-63).
- `check_pipeline.py::test_restrictions`: принять новые и старые строки,
  отбросить неизвестные исходы/причины/поля и секреты.
- Обновить `win-client/PRODUCT-CONTRACT.md`, `backend/PRODUCT-CONTRACT.md`,
  `frontend/PRODUCT-CONTRACT.md`, `win-client/deploy/alloy/README.md`.
- После проверок обновить `plans/VERIFICATION.md` и `plans/SUMMARY.md`.

## Проверки и сценарии

Linux-проверки (не доказывают Windows runtime):

- unit-тесты классификатора, трекера/backoff, форматирования и allowlist
  (включая раскрытие wrapper-ошибки, `pipe_not_ready`/`service_starting`/
  `timeout`, `access_denied`, `acl_changed`, `desktop_writable`,
  `protected_state_error`, `invalid_state`, `redirected_path`, `windows_error`,
  счётчик/подавление дублей, `recovered`, исчерпание, новый отказ после успеха,
  сохранение `_failed` до реального успеха и безопасные коды без текста);
- `dotnet test win-client/tests/GameClub.Client.Tests.csproj -p:Platform=x64`;
- сборка `win-client/GameClub.Client.Windows.sln` Release x64 (GUI + Watchdog);
- backend: генерация proto, ruff check/format изменённых файлов, целевые тесты
  `tests/test_zone_wallpaper.py` (отметить, если PostgreSQL DSN недоступен);
- frontend: целевые тесты `GroupSettingsPanel`, typecheck и production build;
- `python3 win-client/deploy/alloy/check_pipeline.py alloy` (если бинарник
  `alloy` доступен, иначе отметить);
- `git diff --check`, `graphify update .`.

Сценарии для реального Windows-ПК (остаются открытыми до выполнения на ПК):

1. GUI стартует раньше pipe Watchdog → в логах `retry reason=pipe_not_ready`,
   затем `recovered`, оператор ошибки не видит, вход заблокирован до success.
2. Рестарт Watchdog во время работы GUI → классификация `service_starting`/
   `pipe_not_ready`, восстановление без тихого успеха.
3. Одновременная смена ACL/стороннее изменение → `acl_changed`/`desktop_writable`
   с `stage`, `hresult`, `win32`, попытками, финальный статус; Desktop защищён.
4. `access_denied`/повреждённое состояние (`protected_state_error`/
   `invalid_state`) → реальный отказ виден в статусе/heartbeat с кодом,
   повтор не ослабляет проверки.
5. Временная ошибка и последующее восстановление → `recovered` с причиной,
   попытками и временем; новый отказ после успеха снова логируется.
6. На PC9/VIP3 и других проблемных ПК разобрать локальные Event Log
   `HubShell.Watchdog`, `client.log` (`windows-restrictions`,
   `client-diagnostic`) и `desktop-acl.json` без копирования персональных данных
   и путей в трекер; установить причину каждого наблюдённого сбоя. Без доступа к
   этим ПК пункт остаётся блокером приёмки.

## Критерии готовности

- Ожидаемая гонка старта не выглядит ошибкой для оператора, но пишется в лог
  как `retry` с причиной и затем `recovered`.
- Реальные отказы ACL не скрываются дублями: уникальная причина, `stage`,
  `hresult`/`win32`, попытки и финальный статус; Desktop остаётся защищённым.
- Безопасные коды причины доходят до GUI, статуса, heartbeat и операторской
  панели; ошибка не становится тихим успехом.
- ACL-логи читаемо доходят до Loki после обновления конфигов/клиента (общий
  ремонт логов — TASK-63).
- Сценарии проверены на реальном Windows-ПК; без этого задача не `done`.
