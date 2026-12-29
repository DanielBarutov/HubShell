# GameClub / HubShell — сводка проекта

### 2026-12-29 — метрики Prometheus для live-слотов (TASK-106)

После live-деплоя сервисы работают с суффиксами `-a`/`-b`, а Prometheus скрейпил базовые имена и держал все прикладные цели в `down`. `deploy/observability/prometheus.yml` переведён на `dns_sd_configs` по базовым именам и именам слотов `-a`/`-b` с портами `9108`–`9111`; Docker DNS резолвит только работающие контейнеры, поэтому локальный стек и live-слоты работают без постоянных down-целей. В дашборде `v2-platform.json` regex логов допускает суффикс слота, `DOCKER.md` обновлён. Проверено: `promtool check config` — SUCCESS, `scripts/check-compose.py`, JSON дашборда и `git diff --check`. Не проверено: живой scrape после синхронизации конфига и перезапуска Prometheus на сервере.

### 2026-12-29 — настраиваемые уведомления слева от виджета (TASK-105)

Уведомление после входа TASK-103 заменено списком настраиваемых уведомлений: backend-модуль `widget_notifications` и таблица `widget_notifications` (миграция `20261229_0107`), CRUD `/api/v1/widget-notifications` с правом `settings.manage`, обязательной аудиторией «Клиенты»/«Гости», длительностью 1..86400 секунд, текстом до 512 Unicode-кодовых точек, необязательным http/https QR с числовым портом, ревизиями и атомарным аудитом; старые настройка, API и поле 17 удалены. Миграция переносит старую одиночную настройку (клиенты с прежним QR, гости без QR, 20 секунд), downgrade не включает настройку без обоих текстов и хотя бы одного включённого уведомления. Бюджет поля 18 heartbeat — 1 000 000 байт, проверяется в блокирующей транзакции записи; PNG берутся из кэша сохранённых ревизий, промахи и QR кандидата считаются вне цикла событий без публикации кэша кандидата. Админка получила вкладку «Уведомления слева от виджета» со списком, формой, подтверждением удаления, локальным обновлением из ответов мутаций и общей блокировкой на время запроса. Win-client показывает все подходящие уведомления одновременно в отдельном неактивирующем окне слева от виджета вверху рабочей области: тема зоны через `DynamicResource`, QR справа или под текстом в компактном режиме <280 DIP с переносом подписей, отдельные таймеры, крестик/«Не интересно» скрывают только своё, «Интересно» отменяет автоскрытие и защищено от гонки таймера, повторный вход сбрасывает, восстановление не показывает, lock/logout/maintenance очищают, heartbeat меняет только снимок. Обновлены три продуктовых контракта, план 55, README, VERIFICATION.

Проверено на Linux: backend `ruff check` и smoke-импорт чистые, `alembic heads` — `20261229_0107`, 79 passed / 12 skipped (PostgreSQL без DSN); frontend 39 тестов, typecheck и production build; win-client обе сборки решений 0 ошибок/предупреждений, целевые 26/26 (полный прогон ранее 672/673 с предсуществующим флейком `V2AccessGateTests`, изолированно проходит); Linux-скриншоты `output/widget-notifications-client-linux.png`, `output/widget-notifications-guest-linux.png`, `output/widget-notifications-compact-linux.png`. Tester добавил независимые тесты и регрессии. Bughunter: четыре раунда (9 → 4 → 2 → 0 находок) → `APPROVED`. Не проверены: реальная PostgreSQL без DSN, нативное окно и позиция/фокус/DPI на Windows-ПК.

### 2026-12-29 — уведомление после входа с QR-кодом (TASK-103)

В админке добавлена live-only вкладка «Уведомление после входа» (право `settings.manage`): включение, текст аккаунта, текст гостя (по умолчанию «Бонусные рубли доступны только при входе в аккаунт.»), необязательная http/https-ссылка для QR (до 1024 символов и 1024 байт UTF-8, непустой хост). `GET/PUT /api/v1/post-login-notification/settings` отдают `revision` и `updated_at`, пишут аудит `post_login_notification.settings_updated` с `request_id`; миграция `20261229_0106`. Backend формирует PNG QR через `qrcode` и кэширует по ревизии и ссылке; невалидная сохранённая legacy-ссылка очищается при чтении, heartbeat не падает. `DeviceHeartbeatResponse` поле 17 `PostLoginNotificationSettings` всегда заполняется; старый сервер считается выключенным. Windows-клиент после входа, регистрации или гостевого доступа показывает панель поверх верхней части виджета 20 секунд: аккаунту текст и QR, гостю только текст; длинный текст прокручивается, битый PNG не мешает тексту, блокировка, выход и обслуживание скрывают уведомление, восстановление сессии не показывает. Обновлены три продуктовых контракта, README и план 54.

Проверено на Linux: backend Ruff check/format чистые, pytest по шести файлам 27 passed и 1 skipped без DSN; frontend 25 тестов, typecheck и production build; win-client сборка `GameClub.Client.sln` Debug и `GameClub.Client.Windows.sln` Debug x64 без ошибок/предупреждений, полный `dotnet test` 684 + 2 passed до финальных правок, целевые тесты 45/45 после них; `git diff --check`. Tester добавил независимые регрессии (backend 21, frontend 12, win-client 10). Bughunter: три раунда находок (5 → 2 → 1) → `APPROVED`. Сделаны Linux-скриншоты `output/post-login-notification-account-linux.png` и `output/post-login-notification-guest-linux.png` (headless Skia). Не проверены: реальная PostgreSQL без DSN, нативное окно Windows, позиция панели, читаемость QR и фокус на Windows-ПК.

### 2026-12-28 — перенос игровых сохранений через SMB (TASK-104)

В админке добавлена настройка игры (вкладка «Игровые сохранения», право `settings.manage`): включение, папка игры на SMB, локальный путь и список процессов; изменения идут через `GET/PUT /api/v1/game-saves/settings`, аудит `game_saves.settings_updated`, `revision` и поле 16 heartbeat. Windows-клиент при входе очищает локальную папку и восстанавливает `\\nas\game-saves\<игра>\<client_id>`, при выходе завершает процессы, выгружает сохранения, удерживает перезагрузку до успеха, показывает обратный отсчёт 30 секунд и статусы; пустая локальная папка не затирает SMB, недоступный SMB не блокирует вход, ожидающая выгрузка и снимок активной сессии переживают перезагрузку службы/клиента. Tester добавил edge- и интеграционные тесты; Bughunter — 5 раундов замечаний (11 → 9 → 4 → 2) → `APPROVED`. Проверено на Linux: backend Ruff check чистый, game-saves тесты 80 + 3 passed (PostgreSQL-тест пропущен без DSN); frontend 13 тестов и production build; win-client сборка Debug и полный `dotnet test` — 673 + 2 passed (GameSaves 69). Не проверены: реальные Windows/SMB, завершение процессов и перезагрузка на двух ПК, путь VODKA, живой PostgreSQL.

### 2026-12-28 — проектирование переноса игровых сохранений (TASK-102)

Согласована простая схема через SMB-шару `\\nas\game-saves`: папка игры задаётся в админке, внутри неё — папки по `client_id`. На входе локальная папка сохранений очищается и заполняется копией с SMB; на выходе указанные в админке процессы игры и лаунчера завершаются, после чего папка копируется обратно с заменой. Если локальная папка пустая, существующие сохранения на SMB не перезаписываются. При ошибке выгрузки таймер перезагрузки с уведомлением за 30 секунд продлевается и попытки повторяются. Файлы остаются в исходном виде; без барьеров, поколений и слияния. План — `plans/53-game-saves/PLAN.md`, реализация — TASK-104.

### 2026-12-28 — ACL Desktop: самовосстановление при применении (TASK-89)

Применение ограничения (`read_only_desktop=true`) теперь симметрично
самовосстанавливается: чужой writable ACL Desktop принимается за новый
`Original`, `Restricted` пересчитывается с сохранением чужих ACE/Deny и
применяется с откатом пары состояния при гонке; чужой read-only ACL, пустое
состояние с read-only личным Desktop (включая personal==public) и смена
личного Desktop при уже заполненном состоянии дают `acl_changed` без ложного
`Ok=true, Active=false`. Read-only общий Desktop по контракту не меняется.
Оператор в GUI видит человекочитаемый текст с регламентом сброса прав Desktop
в обслуживании (подтверждение менеджера и запись в журнал); в heartbeat/логах
остаётся безопасный код. Проверено на Linux: `dotnet test` — 604/604 (первый
прогон с известным несвязанным флаком), `WindowsDesktopAcl` — 33/33, Release
`GameClub.Client.Windows.sln` — 0 ошибок/предупреждений, `git diff --check`.
Tester добавил регрессии, Bughunter — 5 раундов замечаний → `APPROVED`. Не
проверены: реальные NTFS ACL/WTS/impersonation/junction/смена пользователя и
повторный apply через Watchdog на Windows-ПК VIP-зоны, Event Log и GUI-подсказка.

### 2026-12-28 — вход после завершённой сервером V2-сессии (TASK-101)

После конфликта `ALREADY_EXISTS` от `ResumePortal` аккаунтный ledger после
рестарта проверяется по refresh-снимку: отсутствие или `completed` сессии
переводят ledger в Stopped и разблокируют вход без удаления файла. Введён
однозначный серверный detail `V2 session is completed or missing for this device
and account` (включая `NOT_FOUND`); активная сессия без lease/с несовпадением
возвращает `Active V2 session requires reconciliation`, старый detail и любой
иной конфликт сохраняют блокировку без refresh и остановки ledger. Обновлены
`win-client/PRODUCT-CONTRACT.md` и план 46. Проверено на Linux: backend
`test_v2_offline_login.py` — 26 passed, Ruff; .NET build Debug — 0 ошибок,
`V2RecoveryConflictTests` — 11/11, полный `dotnet test` — 597 + 2 passed;
`git diff --check`. Tester добавил регрессии, Bughunter — 3 раунда находок
(разделение active-lease/отсутствия, смешанные версии и refresh при конфликте
сверки, приёмочный холодный рестарт) → `APPROVED`. Не проверены: native Windows
и живой рестарт, смешанные версии backend/клиента; в одном промежуточном
полном прогоне интермиттентно падал существующий `V2AccessGateTests` из-за
гонки dispose/countdown вне задачи.

### 2026-12-27 — live-деплой при активных сессиях (TASK-100)

Реализован отдельный выключенный по умолчанию live-путь релиза N при активных
играх на N−1: подписанная совместимость пары бандлов (`backendProtocol`,
`databaseRevision`, `v2Topics`, `steamGuestSchema`, `ciVerified`; schema 1 и
старый schema 2 читаются обычной доставкой, но не допускаются в live),
`compose.live.yml` с HAProxy-прокси, слотами `-a/-b`, отдельными Steam Guest
init/worker, ротация gRPC-каналов (`GAMECLUB_GRPC_MAX_CONNECTION_AGE_MS`).
`prepare_live`/`finalize_prepared_live`/`update_live` и CLI
`--prepare-live`/`--live` обеспечивают допуск до изменений, проверку бэкапов
без остановки, readiness HTTP/gRPC/frontend/steam/Kafka/образов/конфигурации,
переключение маршрутов и фоновых обработчиков с проверкой сессий, drain
старого слота, возобновляемый откат и повтор после сбоя runner/Dockhand.
`sync-client-release --live-state` назначает клиентский релиз по активному
слоту. Обновлены `DOCKER.md`, план 50 `LIVE-DEPLOY.md` и контракты.
Проверено на Linux: script-наборы 93/59/20/11/15/4 + gRPC-ротация 8 OK,
`check-compose.py` и `git diff --check`; Tester добавил независимые регрессии,
Bughunter — несколько раундов до финального `APPROVED` для выключенного live.
Не проверены: реальные HAProxy/PostgreSQL/Kafka/Windows, включённый live-флаг,
контрольное V2-событие, сборка Steam Guest (`dotnet` отсутствует),
наблюдаемость слотов; два остаточных P2/P3 и стендовая приёмка остаются
условиями включения live.

### 2026-12-27 — свои процессы в заданиях (TASK-95)

Оператор с `settings.manage` добавляет/отключает свои Windows-процессы
(название + `*.exe`) в `GET/POST /api/v1/loyalty/processes` и
`PUT /api/v1/loyalty/processes/{id}`; создание/переключение аудируются
(`loyalty_process.created/updated`, `details` с `key`/`active`), известные и
свои дубликаты процессов отклоняются `409`, управляющие/непечатаемые символы —
`400`. Ключ `custom-<16 hex>` неизменен; `revision` монотонно растёт при
переключении. Задания `game_time` принимают базовые игры и свои ключи,
неизвестный ключ отклоняется; прогресс, карточка, портал и аналитика не теряют
свои интервалы и показывают название. V2 `game_launch_interval` для
существующего отключённого своего ключа принимается без разрыва цепочки, но не
сохраняется; неизвестный ключ — conflict. Heartbeat (`custom_game_processes`)
отдаёт все свои процессы с `active`/`revision`; клиент обновляет каталог,
разрывает непрерывность ключа при смене регламента/ревизии (даже между
heartbeat) и продолжает учитывать известные игры. Frontend-блок «Свои процессы»
загружается независимо от заданий. Миграция `20261227_0103`, `20261227_0104`
(`audit_events.details`), голова `20261227_0104`.

Проверено на Linux: backend targeted 177 passed/1 skipped (без DSN), Tester
backend 51/51; frontend 34/34, typecheck/build;
win-client 40/40, сборки sln Debug и Windows x64 Debug без предупреждений;
Ruff/format своих файлов, `alembic heads`, `git diff --check` чистые. BugHunter:
2 раунда находок исправлены и покрыты регрессиями. Не проверены: реальный
PostgreSQL/применение миграций (нет DSN), живой браузер/backend, реальный
Windows-хост и живой Kafka.

### 2026-12-27 — детали тарифа и восстановление архивного тарифа (TASK-77)

В `CatalogScreen` у каждой карточки тарифа добавлено «Подробнее» (зона/группа,
тип оборудования, длительность, цена, режим оплаты, окна продажи/использования,
аудитория, период действия, версия, статус) и «Восстановить» у архивного
тарифа. Восстановление переводит `archived → draft` (`active=false`), затем
обычный `publish` работает; для не-архивного/отсутствующего — `409`/`404`.
Backend получил `POST /api/v1/catalog/tariffs/{id}/restore` с правом
`catalog.manage` и атомарную проверку lifecycle при записи (`save_tariff_if_lifecycle`
в memory/PostgreSQL). Поминутные внутренние тарифы зоны сверяются с текущей
ставкой и отдельным временем её изменения (`per_minute_rate_updated_at`), не
пересчитывают исторические сессии и не начисляют после отключения ставки.
Meter начисляет инкрементально при смене ставки, хранит точные
gross/discount/bps/category и создаёт согласованную `SessionCharge` без
повторного дебета. Миграция `20261227_0102` (одна голова). Обновлены
`backend/PRODUCT-CONTRACT.md`, `frontend/PRODUCT-CONTRACT.md` и план 03.

Проверено на Linux: `test_catalog_tariff_restore_tester.py` — 29 passed,
1 skipped (PostgreSQL без `GAMECLUB_TEST_POSTGRES_DSN`), смежные backend-наборы
— 71 passed (независимый прогон Bughunter — 100 passed, 1 skipped), Ruff
check/format изменённых файлов и `git diff --check` чистые; Bughunter — 9
раундов замечаний → `APPROVED`. Не проверены запуском: frontend
vitest/typecheck/build и production build (в окружении нет Node), применение
миграции на PostgreSQL, живой браузер.

### 2026-12-26/27 — Bot API через edge-nginx и webhook MAX (TASK-93/BUN-8)

`backend-http` теперь доверяет `X-Forwarded-Proto` от встроенного frontend-nginx
и адреса `HUBSHELL_BIND_HOST`, где слушает `edge-nginx`
(`--forwarded-allow-ips 172.30.251.2,${HUBSHELL_BIND_HOST:-127.0.0.1}`, без
`'*'`); обновлены `compose.deploy.yml`, `scripts/check-compose.py`, `DOCKER.md`,
`API.md` и план 51. `python3 scripts/check-compose.py` и `git diff --check` прошли.
В постоянном конфиге `edge-nginx` добавлен `POST /webhook` → `127.0.0.1:8200`,
MAX-подписка на `https://api.bunkerarena.ru/webhook` (`bot_started`,
`message_created`, `message_callback`) создана; внешние 401/200 и `nginx -t`
проверены. Выложен релиз `582d15a` (CD deployment `8876531981` success):
`GAMECLUB_BOT_*` перенесены в TrueNAS `stack.env` (включая валидный
`hsbot_...` occupancy-токен и синхронизацию с ботом), правило про `stack.env`
добавлено в runbook. После выкладки `/api/bot/v1/events` с токеном бота → 200,
прямой HTTP → 403, dummy → 401, `/occupancy` → 200, webhook без секрета → 401;
в логах max ошибок нет. `bot.bunkerarena.ru/bot-login` отдаёт 502: профиль
`login` не запущен.

### 2026-12-27 — виджет при Win+D и сворачивание только в компактный HUD (TASK-97)

В `WindowsClientWindowAdapter` добавлен собственный window proc User-виджета:
блокируются `SC_MINIMIZE` (Win+M) и offscreen/нулевая геометрия в
`WM_WINDOWPOSCHANGING`; проверка каждые 250 мс неактивирующе восстанавливает
скрытое/свёрнутое/offscreen-окно через `ShowWindow(SW_SHOWNOACTIVATE)` и
`SetWindowPos`/`HWND_BOTTOM` с `SWP_NOACTIVATE`, без `Show()`/`Activate()` и
сброса `WindowState`. Offscreen определяется пересечением прямоугольника окна
со всеми экранами (`Screens.All`); при нулевой геометрии восстанавливается
текущий логический размер HUD (`68×280`) или полного виджета (`390×1000`) с
учётом масштаба, при недоступном экране — сохранённый физический размер.
`MainWindow.OnClosing` больше не сворачивает виджет при Alt+F4. Меню трея
использует скрытое owner-окно (`WS_EX_TOOLWINDOW|WS_EX_NOACTIVATE`), не
активирует виджет и при отказе создания owner-окна не вызывает
`TrackPopupMenu` с нулевым HWND. Locked access-gate, Maintenance и глобальный
keyboard hook не менялись. Обновлены `win-client/PRODUCT-CONTRACT.md`,
`win-client/PLAN.md` и `win-client/README.md`.

Проверено на Linux: `GameClub.Client.sln` Debug — 0 предупреждений/ошибок;
`GameClub.Client.Windows.csproj` Debug x64 — 0 предупреждений/ошибок;
`WindowsWidgetVisibility` + `AvaloniaHostSmoke` — 65 passed (BugHunter
независимо 66/66 с `WindowsWidgetClosingTesterTests`); `git diff --check` чист;
`graphify update .` выполнен. Tester добавил независимые policy-регрессии;
BugHunter — 5 раундов замечаний (3+2+2+1+1) → `APPROVED`. Не проверены native
Windows: Win+D/Win+M/Show Desktop, z-order/фокус, меню трея, «Развернуть» и
DPI/мониторы.

### 2026-12-27 — терминология «задания» в UI и новых сообщениях (TASK-96)

Пользовательские «акции» переименованы в «задания»: вкладка настроек и тексты
`LoyaltyPromotionsSettings`/`ClientLoyalty` (включая ошибки, пустые состояния и
валидацию), новая причина награды `Награда за задание {promotion_id} #{n}` и
сообщения валидации/404 про задание; исторические причины `Награда за акцию …`
распознаются без переписывания. Старая сохранённая fallback-подпись
`Акция {id}` показывается как `Задание {id}` только для награды без связанного
задания (с перепроверкой при гонке и кэшем на одно чтение); названия
существующих заданий, строки наград и причины операций не меняются. Внутренние
`promotion*`, API-пути, поля, таблицы и proto не переименованы; в win-client
пользовательских «акций» не было. Обновлены контракты backend/frontend и план
52. Проверено на Linux: backend focused pytest 5 файлов — 100 passed, 1 skipped
(PostgreSQL без `GAMECLUB_TEST_POSTGRES_DSN`), frontend Vitest 4 файла — 32
passed, typecheck и production build, Ruff check и `git diff --check` чистые
(`ruff format --check` — только 5 чужих предсуществующих файлов). Tester
подтвердил независимые регрессии; BugHunter — 4 раунда `CHANGES_REQUIRED` →
`APPROVED`. Не проверены: PostgreSQL с DSN, native Windows, живой браузер.

### 2026-12-23 — live-проверка TASK-86 и TASK-87

На production 23.12 (образ backend/frontend revision `4e7abdf`, 08:26 UTC,
включает `f09b0e5`, `e6fdd2e`, `7a2ad0a`) подтверждено срабатывание обеих
оптимизаций.

TASK-86: вкладка оператора `192.168.0.47` перезагружена в 09:20 UTC на бандл
`index-EG5yAYId.js`; по access-логам nginx 18:51–19:01 UTC полный
`refreshWorkspace` идёт ровно раз в 30 с (10 плановых полных обновлений за
5 минут), карта и брони — раз в 5 с. Prometheus 5/15 минут: полные справочники
0,0386 запроса/с (11,6 за 5 минут; до — 0,20/с, 60 за 5 минут),
`list_workstations`/`list_reservations` — 0,242/с. Гонки map/full/full
защищены ревизиями в `workspaceSlice.ts` (в бандле есть
`mapRequestSequence`/`refreshRequestId`).

TASK-87: Prometheus за 15 минут (около 18:52 UTC, 8 ПК онлайн):
`GetPendingTransfer` — 7,00/с, p95 9,78 мс (до 8/с, 17,8 мс);
`RedeemGuestAccess` — 1,40/с, p95 17,12 мс (до 1,6/с, 21,9 мс); частоты
`GetHealth` 1,60/с и `Heartbeat` 0,801/с не менялись. PostgreSQL
`pg_stat_user_tables` за 15 с: seq_scan `workstation_groups` ~1,6/с против
~10,4/с до. `pg_stat_statements` в production не включён
(`shared_preload_libraries` пуст, расширения нет), поэтому per-method SQL-замер
без рестарта PostgreSQL невозможен; эффект подтверждён p95, табличными
счётчиками и тестами. Детали — `plans/01-workstations/PLAN.md`,
`plans/33-session-transfer/V2-PLAN.md`, `plans/VERIFICATION.md`.

### 2026-12-23 — live-прогресс заданий и наград (доработка TASK-80/81/84)

Проблема из чатов TASK-80/81: прогресс не обновлялся в реальном времени,
требовался выход из сессии и повторный вход. Согласовано с пользователем:
прогресс live в активной сессии по всем условиям, включая траты; награды
начисляются только после `COMPLETED`; UI обновляется без перелогина и
переоткрытия карточки. Правила и объём зафиксированы в
`plans/52-loyalty-tasks/PLAN.md` и `plans/52-loyalty/PLAN.md`, обновлены
`backend/PRODUCT-CONTRACT.md`, `frontend/PRODUCT-CONTRACT.md`,
`win-client/PRODUCT-CONTRACT.md`.

Backend: отображаемый прогресс карточки/портала и `games` учитывают
подтверждённые факты активной сессии (`game_time` — интервалы, `total_time` —
активная сессия до `now` с обрезкой сроком, `visits`/`streak` — дата старта
`Europe/Moscow`, `spend` — все оплаченные списания); выдача наград,
`awarded_count` и подтверждённые суммы — только по `COMPLETED`-фактам;
повторяемый pending показывает порог, после выдачи — остаток; `total_time`,
`visits` и `streak` читают активные и завершённые сессии одним снимком, чтобы
переход `ACTIVE → COMPLETED` не терял вклад сессии. Проверено: целевой
`pytest` — 92 passed / 1 skipped (PostgreSQL без DSN), Ruff check/format
изменённых файлов и `git diff --check` чистые.

Frontend: `ClientLoyalty` перезапрашивает `GET /clients/{id}/loyalty` раз в 5 с
от старта запроса при видимой вкладке, останавливает опрос на скрытой и
обновляется по `visibilitychange` (при занятом запросе откладывает один
немедленный запрос после его завершения), игнорирует устаревшие ответы/смену
`clientId`, запросы сериализуются через общий `pendingRef`, при фоновой ошибке
сохраняет последние данные и показывает ошибку/повтор, при успехе вызывает
`onLoaded`. Проверено: целевые Vitest 3 файла — 27 passed, typecheck,
production build, `git diff --check`; `graphify update .` выполнен.

Win-client: production-код не менялся (portal snapshot обновляется каждые 5 с в
`RunHeartbeatLoopAsync`, `SetPortalSnapshot` публикует `PortalTaskRows`).
Добавлен регрессионный тест `RefreshPortalAsyncUpdatesLiveProgressAndAwardWithoutLocalAccrual`
в `PortalTaskDisplayTests`; 16/16 тестов, сборка `GameClub.Client.sln -p:Platform=x64`
успешна (0 предупреждений/ошибок), `git diff --check` чисто. Награды за
завершённую сессию появляются при следующем чтении (новый вход/возобновление),
т.к. после `COMPLETED` access-gate блокируется и опрос останавливается.

Tester: независимые 10 backend-сценариев (включая переход `ACTIVE → COMPLETED`
в карточке и портале) в `backend/tests/test_loyalty_live_progress_tester.py` и
frontend-регрессии в `frontend/src/features/clients/ClientLoyaltyLivePolling.test.tsx`;
повторные проверки исправлений подтвердили 92 passed / 1 skipped и 27 frontend
тестов. BugHunter: 3 раунда (`CHANGES_REQUIRED`: гонка перехода
`ACTIVE → COMPLETED`, параллельные запросы при смене клиента, пропуск
обновления при возврате видимости; затем `CHANGES_REQUIRED`: дрейф частоты
опроса; все исправлены и покрыты регрессиями) → `APPROVED`. Не проверены:
PostgreSQL-адаптеры с DSN и миграции, живой браузер, живой портал/деплой и
native Windows-приёмка.

### 2026-12-22 — проверка polling карты и гонки обновлений (TASK-86)

Развёрнутый frontend `3cac854` уже содержит исправление TASK-69 (`7a2ad0a`:
5 с — только `workstations`+брони, 30 с — полное обновление, скрытая вкладка
не опрашивает); в контейнере бандл `index-8PI-DQ-l.js` содержит интервалы
`5e3`/`3e4` и `visibilitychange`. Наблюдаемые 60 запросов/5 мин на каждый
справочник создавал один клиент `192.168.0.47` со старой открытой вкладкой:
nginx-логи — полный набор каждые 5 с, Loki — последняя загрузка старого бандла
`index-BPkBWqLV.js` 20.12 19:57, после выкладки 21.12 09:15 запросов `/` и
новых ассетов от этого IP нет. В `workspaceSlice.ts` исправлены две гонки:
ранний map/full ответ теперь применяет карту/брони по ревизии, не дожидаясь
полного запроса; ранний full при перекрытии двух полных обновляет карту/брони,
но не справочники/loading; rejected не стирает применённый снимок;
`clearWorkspace` сбрасывает ревизии. В `workspacePolling.test.tsx` добавлены
регрессии (16 тестов всего). Уточнено: лимит ≤10 полных обновлений/5 мин
относится к плановому 30-секундному таймеру, старт/возврат/мутации — внеплановые.

Проверено на Linux: targeted Vitest 2 файла / 16 passed, typecheck,
production build, `git diff --check`; Tester подтвердил покрытие приёмки;
Bughunter — `APPROVED` (3 раунда находок: гонка map/full, гонка full/full,
усиление тестов). Не проверены: замер после выкладки новой сборки и жёсткой
перезагрузки вкладки на `192.168.0.47`, сама выкладка новой сборки; `graphify`
недоступен в PATH. Детали — `plans/01-workstations/PLAN.md`.

### 2026-12-22 — нагрузка polling пересадки и гостевого доступа (TASK-87)

`WorkstationService.get_device_workstation` возвращает `DeviceWorkstation`
(`id`, `session_mode`, `group_id`) без чтения темы группы; на него переведены
все методы `V2TransferPreparationService` и `V2GuestAccessService.redeem/stop`.
Пустые `GetPendingTransfer` и `RedeemGuestAccess` больше не читают
`workstation_groups`, проверки устройства/архива/прав и payload сохранены;
частоты RPC и Heartbeat, клиент и proto не менялись. Проверено на Linux: целевые
pytest без DSN — 6 passed, 26 skipped; с реальным PostgreSQL 16 на временной БД
(`alembic upgrade head`) — 32 passed; `ruff check .` и `git diff --check` чистые,
изменённые тесты отформатированы; `Bughunter` — `APPROVED`. Не проверен
15-минутный замер до/после после деплоя (до — 3-минутный замер из TASK-87);
native Windows не требуется, клиент не менялся. Детали —
`plans/33-session-transfer/V2-PLAN.md`.

### 2026-12-22 — правила акций и источники прогресса (TASK-85)

Согласованы правила акций в `plans/52-loyalty-tasks/PLAN.md` и
`backend/PRODUCT-CONTRACT.md`: срок `[starts_at, ends_at)` UTC с обрезкой
пересекающих сессий; локальный день визита/серии — `Europe/Moscow`; повторяемая
серия считает полные блоки каждой непрерывной серии и остаток самой поздней;
`game_time` — только подтверждённые интервалы `COMPLETED`-сессий; доступность
`spend` по плану 49 (вне сессии сразу, во время активной сессии — после её
завершения, долг по `paid_cents` ретроспективно; возвраты — правило для
будущего механизма); поздние события по времени факта при `active=true`;
изменение/остановка сохраняют прошлые выдачи и монотонные номера; акции
совместимы независимо, лимит 100 новых наград суммарно за оценку; права
`settings.manage`/`clients.manage`, бессрочное хранение без автоочистки.
Выдача награды, проверка активности и снимок названия/суммы фиксируются
атомарно (`issue_reward_if_active`), остановка сериализуется с выдачей;
нулевая завершённая сессия на нижней границе даёт визит. Тесты:
`tests/test_loyalty_task85.py` — 22 passed; целевой набор — 76 passed, 1 skipped
(PostgreSQL без `GAMECLUB_TEST_POSTGRES_DSN`), Ruff/format, `git diff --check`,
`graphify update .` чистые. Bughunter: 3 находки → исправления → подтверждены
Tester; свежий прогон Bughunter не запрашивался. Не проверены PostgreSQL/
rollback без DSN, возвраты продаж (механизм отсутствует), Windows-приёмка.

### 2026-12-22 — прогресс заданий и выдача наград (TASK-82)

Прогресс лояльности и `games` в карточке читаются из подтверждённых интервалов
Sessions (`game_launch_intervals`) через адаптер в bootstrap; временная таблица
`client_loyalty_game_intervals` и `record_game_interval` удалены миграцией
`20261223_0101`. Ленивая идемпотентная выдача наград через Clients сохраняет
ключ/причину/журнал, восстанавливает историю после сбоя, пробрасывает чужие
конфликты; переполнение кошелька различается типом `BonusStorageLimitError`.
За одно чтение выдаётся не более 100 новых наград суммарно по всем акциям,
остальные добираются последующими чтениями. `ClientPortalSnapshot.tasks`
заполняется для активных действующих акций (порядок новых сверху, остаток/кап
прогресса, подтверждённые выдачи), профиль/кошелёк в первом снимке уже
актуальны; `v2_offline_snapshot_for_device` задачи не заполняет. Обновлены
`backend/PRODUCT-CONTRACT.md`, планы 52 и `VERIFICATION.md`.

Проверено на Linux: backend targeted `54 passed / 1 skipped` (PostgreSQL без
`GAMECLUB_TEST_POSTGRES_DSN`), Ruff check чисто (format — только 5 чужих
предсуществующих файлов), `alembic heads` — `20261223_0101`, `git diff --check`,
`graphify update .`. Tester подтвердил регрессии; Bughunter: три находки →
исправления → ещё одна находка (лимит на акцию вместо чтения) → исправление →
`APPROVED`. Не проверены PostgreSQL с DSN и применение миграции на БД, живой
портал/браузер, нативная Windows-приёмка; часовой пояс визитов по-прежнему UTC
до согласования `TASK-85`.

### 2026-12-22 — акции и прогресс в карточке клиента (TASK-81)

В настройках добавлена вкладка «Акции»: CRUD акций со сроком, условием
(`game_time`, `total_time`, `visits`, `streak`, `spend`), игрой при
необходимости (`cs2`, `dota2`), порогом, суммой бонусов, разово/повторяемо
и активностью. Сервер проверяет права `settings.manage` в HTTP и use case,
параметры и аудит `loyalty_promotion.created/updated` (акция и аудит
сохраняются атомарно). В карточке клиента блок «Задания и акции» показывает
подтверждённые игры/часы, прогресс активных акций и историю выдач
(`GET /api/v1/clients/{id}/loyalty`, право `clients.manage`). Прогресс
считается по фактам в сроке акции: объединение пересекающихся интервалов игры
и точные доли секунд до перевода в минуты, только оплаченная часть денежных
списаний, уникальные UTC-дни визитов, серия дней подряд. Награды начисляются
лениво при чтении карточки через бонусный кошелёк Clients идемпотентно по
`loyalty-reward:{client_id}:{promotion_id}:{n}`; история восстанавливается по
фактическим бонусным операциям, гонка правки суммы акции и выдачи не даёт
409; предел `MAX_REWARD_CENTS = 10^12` и graceful остановка при переполнении.
Миграция `20261222_0101_loyalty_promotions` (три таблицы) поверх head.

Проверено на Linux: backend targeted 46 passed / 1 skipped (PostgreSQL-тест без
`GAMECLUB_TEST_POSTGRES_DSN`), Ruff check/format, `alembic heads` — одна
голова `20261222_0101`; frontend targeted 19 passed, typecheck и production
build; `git diff --check`. `Bughunter`: три раунда `CHANGES_REQUIRED`
(7, 3 и 1 находка), все исправлены и подтверждены `Tester`; свежий прогон
`Bughunter` после последнего исправления не запускался по решению
пользователя. Не проверены PostgreSQL-ветка/миграция с DSN, ручной браузер,
Windows и подключение подтверждённых фактов TASK-83 к лояльности (вход
`record_game_interval` пока без потребителя; правила TASK-85/82/85 остаются
открытыми).

### 2026-12-22 — задания и награды в Windows-клиенте (TASK-80)

В `OfflinePortalSnapshot` добавлен read-only `tasks = 18` (`OfflinePortalTask`):
условие, срок, единица и подтверждённый прогресс, повторяемость, награда и
суммарно выданные бонусы. Backend `ClientPortalSnapshot.tasks` и
`to_v2_portal_snapshot_proto` переносят список (заполнение — TASK-82), старый
сервер без поля даёт пустой список. C# DTO/маппер и `MainViewModel` показывают
задания в карточке «Задания»: после повторного порога явно виден остаток,
без связи данные помечаются устаревшими, при смене клиента/выходе/госте
скрываются; локального начисления и изменений бонусного кошелька/ledger нет.
Запоздалые V2 Refresh/Resume/активация пакета и V2-выход защищены проверкой
поколения/сессии и владельца снимка. Контракт зафиксирован в
`plans/52-loyalty-tasks/PLAN.md` и продуктовых контрактах.

Проверено на Linux: backend 34 passed (включая маппинг задач и
`award_count` uint32), Ruff/format; сборка `GameClub.Client.sln` без
предупреждений; целевые `PortalTaskDisplayTests` 15/15; полный .NET-прогон
508/508; `git diff --check`. Bughunter провёл три раунда, все замечания
исправлены и покрыты тестами; финальный `APPROVED` не запрошен решением
пользователя. Не проверены native Windows UI, реальные данные до
TASK-82/TASK-84 и сквозной сценарий на целевом ПК.

### 2026-12-22 — подтверждённые интервалы запуска игр и отчёт (TASK-83/84/79)

V2-событие `game_launch_interval` (`events.proto` enum 13) с payload только
`game_key`/`started_at`/`ended_at` и snapshot binding; каталог 8 известных игр.
Sessions хранит подтверждённые интервалы в `game_launch_intervals`
(additive-миграция `20261219_0101`), reconciliation проверяет lease/device/
snapshot/sequence/hash-chain, строгий набор ключей и обрезает интервалы по
границам сессии и `occurred_at` (включая закрытую сессию). Аналитика отдаёт
`games` (`game_key`, `game_name`, `played_seconds`, `unique_player_count`) в
`/api/v1/analytics/overview` и `/api/v1/analytics/clients/{id}`: объединение
пересечений/соседних интервалов, обрезка по периоду `[start_at, end_at)`,
точные доли секунд до суммирования. Frontend показывает «Популярность игр» на
вкладке «Обзор» и игры в карточке клиента с info-подсказками, форматом
0 с/минуты/часы и предупреждением, что сумма часов разных игр может превышать
длительность сессий. Windows-клиент ведёт 60-секундные замеры известных игр
только в пользовательской сессии, пишет интервалы в durable V2 outbox;
плановые монотонные тики, проверка режима User и identity ledger в точке
фиксации записи.

Проверено на Linux: backend targeted 68 passed / 2 skipped (PostgreSQL без
`GAMECLUB_TEST_POSTGRES_DSN`), Ruff/format, `alembic heads` — `20261222_0101`;
frontend 27 тестов, typecheck и production build; .NET scoped 17/17, полный
`GameClub.Client.Tests` — 497/497 с внешним исключением чужого некомпилируемого
`PortalTaskDisplayTests.cs`, сборка Windows-проекта Release x64 без
предупреждений/ошибок; `git diff --check`. BugHunter: три раунда
(`CHANGES_REQUIRED` → 8, 4 и 2 находки), все исправлены и подтверждены Tester;
свежий BugHunter после последних двух исправлений не запускался по решению
пользователя (`APPROVED` не выносился). Не проверены PostgreSQL с DSN, живой
Kafka/Compose, браузер и нативный Windows.

### 2026-12-21 — несколько единиц Xbox-тарифа в одной продаже (TASK-68)

В одной продаже Xbox можно указать количество 1–10 (как у ПК-тарифов в окне
продажи): один `GuestSessionPayment` с `tariff_quantity=N`, суммой
`N * price_cents` и длительностью `N * duration_minutes`; на занятом месте
продлевается текущая сессия без новой. `XboxSaleRequest` и `XboxService.sell`
валидируют количество, `apply_xbox_payment` уже применяет `N`; общий
`GuestSessionPaymentService.confirm` при существующем ключе сначала сверяет
поля идентичности (другой `tariff_quantity` → 409), затем сумму частей оплаты.
Frontend `SaleWorkspace` снял Xbox-лимит 1, `confirmXboxSale` передаёт
`tariff_quantity` в JSON, строка Xbox показывает суммарную длительность, ПК-корзина
не изменилась. Контракты backend/frontend и план 48 обновлены.

Проверено на Linux: backend targeted 51 passed / 29 skipped (PostgreSQL/Redis без
`GAMECLUB_TEST_POSTGRES_DSN`), Ruff/format; frontend targeted 54 passed, typecheck
и production build; `Tester` добавил application-тест валидации; `bughunter` нашёл
3 дефекта (тело `/xbox/sales` без `tariff_quantity`, 400 вместо 409 на конфликт
ключа, суммарная длительность в ПК-строке), после исправлений — APPROVED.
Не проверены PostgreSQL-ветки quantity=2 и живой браузер.

### 2026-12-21 — Kafka UI в Compose (TASK-75)

В `compose.local.yml` и `compose.deploy.yml` добавлен `kafka-ui`
(`ghcr.io/kafbat/kafka-ui:v1.5.1`): `KAFKA_CLUSTERS_0_BOOTSTRAPSERVERS=kafka:9092`,
`KAFKA_CLUSTERS_0_READONLY=true`, без `DYNAMIC_CONFIG_ENABLED`, healthcheck
`/actuator/health` через `wget` и `depends_on kafka: service_healthy`. Порты
только на bind-host: локально `127.0.0.1:${GAMECLUB_KAFKA_UI_PORT:-3301}:8080`,
на сервере `${HUBSHELL_BIND_HOST:-127.0.0.1}:3301:8080`. `scripts/check-compose.py`
проверяет образ, env, read-only, отсутствие dynamic config, `depends_on`, точный
healthcheck, `restart`, порты и переопределение `GAMECLUB_KAFKA_UI_PORT`.
Обновлены `.env.example`, `DOCKER.md` (порт, read-only, SSH-туннель с фактическим
bind-host, не замена метрикам/алертам) и `plans/50-cicd-client-updates/DEPLOYMENT.md`.
Фактические consumer groups — `client_session_facts` и `confirmed_analytics`;
`v2-server-outbox` — producer, consumer lag у него нет.

Проверено на Linux: `docker compose config` для обоих файлов,
`python3 scripts/check-compose.py` (включая мутационную проверку healthcheck) и
`git diff --check`. На сервере после синхронизации git stack `hubshell` и полного
deploy: `hubshell-kafka-ui-1` healthy на `192.168.0.21:3301`, UI API видит
читаемый кластер `hubshell`, топики `v2.*`, группы `client_session_facts` и
`confirmed_analytics` с lag 0; запись/удаление отклоняются (`405`, read-only).
App-only CD новый сервис не создаёт — нужен полный стек в Dockhand.

### 2026-12-21 — без `*_created` и панели FastStream/Kafka (TASK-76)

В `x-backend-environment` (`compose.local.yml`, `compose.deploy.yml`) добавлено
`PROMETHEUS_DISABLE_CREATED_SERIES: "true"` для всех backend-сервисов, а
`observability.py` вызывает `disable_created_metrics()` до создания метрик.
В дашборде `GameClub V2 Event Platform` исправлено перекрытие панелей id 10/11 и
добавлены панели FastStream/Kafka id 12–15: published rate по
destination/status, received/processed rate, ошибки и p95 задержки публикации —
только через `rate`/`histogram_quantile` по `faststream_*_total`/`_bucket`, без
абсолютных counter'ов и `*_created`. `scripts/check-compose.py` проверяет
переменную в обоих конфигах; добавлены 4 регрессионных теста, BugHunter после
усиления тестов — `APPROVED`.

Проверено на Linux: `pytest tests/test_observability.py` — 10 passed, Ruff
check/format, `python3 scripts/check-compose.py`, валидный JSON дашборда.
Не проверены живой scrape `/metrics` на 9108–9111 и панели в Grafana на стенде;
исторические серии не чистились и уйдут по retention; метрики брокера Kafka вне
задачи.

### 2026-12-21 — вход не блокируется на время применения ограничений Windows (TASK-73)

Мягкое применение ограничений (инициализация, смена версии, ретраи ACL/реестра,
раскладка, refresh) теперь блокирует вход/регистрацию/гостевой доступ не дольше
30 секунд по монотонному времени; затем вход разрешается, а координатор продолжает
повторы в фоне с ограниченным backoff `1/2/4/8/30s`. `Applied` и успех
подтверждаются только после всех этапов; при реальном отказе/исчерпании быстрых
попыток безопасный `failed_reason` виден в статусе, heartbeat и логах. Жёсткие
блокировки сохраняются до завершения: активное временное снятие, неподтверждённый
возврат и незавершённая очистка Chrome-профиля предыдущего игрока/обслуживания.
Этапы идут в порядке ACL → политики реестра → Chrome cleanup/layout → refresh;
ошибка одного не отменяет независимые, а ошибка сохранения состояния прерывает
проход. Уникальность строк `windows-restrictions` учитывает `setting`; новых полей
и исходов нет. Логика порога вынесена в тестируемый `WindowsRestrictionsEntryPolicy.cs`.
Обновлены `win-client/PRODUCT-CONTRACT.md` и планы 22.

Проверено на Linux: 480/480 .NET-тестов; сборка Windows-решения Release x64 —
0 предупреждений/ошибок; `git diff --check` чистый. Из-за переполненного `/tmp`
прогоны шли с отдельным `TMPDIR`/`DOTNET_CLI_HOME` и `-m:1`. Не проверены связка
координатора с реальным Windows-циклом ACL/реестра/Chrome и ручной сценарий на
Windows; логи PC9/VIP3 остаются открытыми.

### 2026-12-21 — нагрузка от карты и heartbeat (TASK-69)

Кэш `GET /api/v1/workstations` TTL 4 с и статус по `last_seen_at` на чтении;
успешный heartbeat больше не сбрасывает список и делает один атомарный
`UPDATE ... RETURNING` с fallback-чтением для прежних ошибок. Список мест и
групп читается без N+1, gRPC heartbeat переиспользует уже загруженное место и
не читает группу повторно. `GET /workstations` собирает session snapshots
батчами: активные сессии и места один раз, клиенты/пакеты/метры/гостевые
оплаты пачками, тарифы и `find_per_minute_tariff` мемоизируются в запросе;
внешние поля ответа не менялись. Frontend обновляет карту (workstations +
брони на сегодня) каждые 5 с, полный `refreshWorkspace` — раз в 30 с и после
мутаций, скрытые вкладки не опрашивают сервер, гонки ответов защищены.

Проверено на Linux: backend targeted pytest 200+ passed (36 skip без DSN и
Redis), Ruff check чистый; `ruff format --check` ругается только на 5
baseline-файлов, не затронутых изменениями; новые backend-тесты 10/10,
frontend polling 9/9, typecheck и production build прошли. Не проверены:
живой замер до/после по pg_stat_statements и p99 GET /workstations,
PostgreSQL/Redis-ветки, ручная регрессия старта/стопа, продления и кассы на
стенде; `due_events` уведомлений остался per-session.

### 2026-12-21 — временные окна Xbox-тарифов и сессий (TASK-72)

Xbox-тариф с `time_restricted` использует те же ежедневные окна
продажи/расходования и timezone, что у ПК. Продажа проверяет `sale_window` и
`usage_window`, старт/продление вне окна отклоняются; при выходе срока за
ближайшее закрытие usage-окна сессия завершается в момент закрытия, остаток
сгорает. `available-tariffs` получил опциональные `equipment_type`/`sale_channel`
для фильтрации Xbox-тарифов по окну продажи. Frontend показывает окна в форме
Xbox-тарифа и получает доступные Xbox-тарифы с сервера. Обновлены контракты и
планы 48/03.

Проверено на Linux: backend targeted 24 passed/16 skipped (PostgreSQL-ветка без
DSN), Ruff/format; frontend targeted 49 passed, typecheck и production build;
`git diff --check`. Не проверены PostgreSQL с `GAMECLUB_TEST_POSTGRES_DSN`,
живой браузер и реальный backend-запрос с новыми query-параметрами.

### 2026-12-21 — история кассовых смен без ложного «+0,00 ₽» (TASK-70)

В «Истории смен» `CashView` закрытая смена показывает дату и время открытия и
закрытия, ожидаемый и фактический остаток и расхождение с подписью. Нулевое
расхождение выводится как «Без расхождений» (не «+0,00 ₽»), ненулевое — со
знаком и подписью «Расхождение: ...», отсутствующее значение — «—». Backend и
логику автозакрытия не меняли. Правило зафиксировано в
`frontend/PRODUCT-CONTRACT.md` и `plans/09-cash-shifts/PLAN.md`.

Проверено на Linux: `CashScreen.test.tsx` — 4/4 (нулевая, положительная и
отрицательная разница), `frontend` production build успешен. Ручная проверка
UI в браузере не выполнялась.

### 2026-12-21 — ACL Desktop: самовосстановление при выключенном ограничении (TASK-71)

В restore-запросе (`read_only_desktop=false`) служба `HubShell.Watchdog` теперь
принимает чужой текущий ACL Desktop как новую исходную точку, если консольный
пользователь может писать в Desktop: ACL не меняется, сохранённое состояние
очищается, возвращаются `Ok=true`/`Active=false`, после чего штатный reconcile
GUI снимает старые политики и `EntryBlock`. Для read-only/writable-ограниченного
Desktop сохранён `acl_changed`; обычные `apply`/`lift` не менялись. Добавлены
чистый классификатор `ClassifyRestore` и тесты матрицы/идемпотентности, обновлён
`win-client/PRODUCT-CONTRACT.md`.

Проверено на Linux: целевые `WindowsDesktopAclSddlTests` — 8/8; полный .NET-набор
— 464 passed, 1 несвязанное падение `V2AccessGateTests` (плюс первый прогон
остановился на переполненном `/tmp`); сборка Windows solution Release x64 — 0
предупреждений/ошибок; `git diff --check` чистый; `graphify` недоступен.
Native Windows-проверка на PC2/VIP2 и реального ACL/службы остаётся открытой.

### 2026-12-20 — ACL Desktop: классификация сбоев, повтор и восстановление (TASK-62)

Ожидаемая гонка старта (`pipe_not_ready`/`service_starting`) отделена от
реальных отказов ACL (`access_denied`, `acl_changed`, `desktop_writable`,
`redirected_path`, `timeout`, `io_error`, `protected_state_error`,
`invalid_state`, `windows_error` и др.) общим классификатором с `stage`,
`hresult`, `win32` и без сырых сообщений исключений. Трекер попыток ведёт
серию до 5 быстрых попыток с backoff `1/2/4/8/30s`, пишет уникальную причину
один раз, `retry`/`recovered`/`failed` с `attempts`/`elapsed_ms`, не
подавляет новый отказ после успеха. Watchdog повторяет защиту при отказе
`Handle` (`_restrictionDirty`); GUI-координатор не показывает гонку старта
ошибкой оператору, блокирует вход до подтверждённого ACL и передаёт безопасный
`failed_reason` в статус и heartbeat; backend валидирует allowlist и отдаёт
его в HTTP, frontend показывает код причины. Обновлены proto, контракты,
8 Alloy-конфигов, `check_pipeline.py` и README.

Проверено на Linux: 462/462 .NET-тестов, сборка Windows solution Release x64
без предупреждений/ошибок, backend targeted 7 passed/3 skipped (нет DSN),
Ruff/format, frontend targeted 6 passed + typecheck/build, `py_compile` и
`test_club_bundle_matches_pc9`, `git diff --check`. `alloy` и `graphify`
недоступны в PATH; живой Loki, PC9/VIP3, локальные логи и нативная проверка
ACL/pipe/Watchdog на Windows остаются открытыми.

### 2026-12-20 — точные причины deferred и полное логирование обновления (TASK-50)

Введены стабильные `reason` + безопасный `detail` для всех исходов обновления;
`deferred` больше не blind (ledger active/needs_review, pending facts по типам,
ledger read/DPAPI с типом/HRESULT, сеть/сервер, checkpoint, gui_not_ready, state
fault, привязка/токен, service journal, `preflight_failed`). Причины передаются
через exit code/файл preflight, IPC `ErrorCode`/`ErrorDetail`, `.startup-update-detail.json`,
`UpdateProgress`/HubUpdater, heartbeat `startup-update.reason=` и логи. Watchdog,
ServiceUpdateWorker и UpdateWorker пишут `update_stage` и ровно один `update_result`
с `old=`, `reason`, `detail`, успех `current/updated` с причиной; worker-owned не
дублируется. UI показывает причину, код и действие в карточке ПК и настройках;
обновлены контракты, runbook, 8 конфигов Alloy и `check_pipeline.py`.

Проверено на Linux: 462/462 .NET-тестов (целевые 128/128), четыре Windows-сборки
Release x64 без предупреждений, targeted Vitest 32/32, frontend typecheck/build,
`py_compile`, `git diff --check`; полный frontend набор 185/187 с двумя посторонними
падениями. `alloy`/живой Loki, браузер, PC9/VIP3 и native Windows (DPAPI/ACL/SCM/
named pipe/Event Log) не проверены; PC9/VIP3 требуют локальных логов/доступа к ПК.

### 2026-12-20 — сброс цветовых настроек NVIDIA при старте клиента (TASK-61)

Windows-клиент при обычном старте до запуска Avalonia/показа access-gate
применяет нейтральную линейную gamma ramp на все активные дисплеи через GDI
`SetDeviceGammaRamp` с проверкой через `GetDeviceGammaRamp` и до 3 попыток.
Если NVIDIA доступна, через NVAPI сбрасываются target gamma correction
(`NvAPI_DISP_SetTargetGammaCorrection`, нейтральная таблица 3×1024 float по
всем подключённым displayId), Digital Vibrance в 50% и Hue в 0; используется
активный `outputId` и fallback на legacy `NvAPI_SetDVCLevel`. Ошибки и
отсутствие NVIDIA проглатываются; каждый шаг GDI/NVAPI, статусы, `LastError`
и ошибки пишутся в `client.log` с префиксом `color_reset`. Реестр NVIDIA и
профили DRS не меняются. Проверено на Linux: 414/414 .NET-тестов (5 новых),
`GameClub.Client.Windows` Release x64 — 0 предупреждений/ошибок,
`git diff --check`; нативная проверка на Windows остаётся открытой.

### 2026-12-20 — раскладка клавиатуры Windows в access-gate (TASK-59)

В правом верхнем углу access-gate рядом с хешем сборки показывается текущая
раскладка клавиатуры Windows (двухбуквенный код). Windows-адаптер опрашивает
`GetKeyboardLayout(0)` на UI-потоке в Locked/Maintenance и очищает подпись в
User; Linux developer host её не показывает. Проверено на Linux: 409/409 .NET
тестов, сборка `GameClub.Client.Windows` Release x64 без предупреждений,
`git diff --check`; native Windows-проверка переключения раскладки остаётся
открытой.

### 2026-12-19 — runtime backend без raw SQL (PRI-36 / #42)

Убраны все runtime `text()`/`sa.text()`/`exec_driver_sql` (кроме
`modules/analytics/benchmark.py`): advisory-локи переведены на общий SQLAlchemy
helper со статическими именами `lock.advisory_xact*`, аналитика —
на SQLAlchemy Core с атомарным `TRUNCATE` через `sa.DDL`, остальные запросы и
DDL-выражения — на SQLAlchemy/диалектные конструкции. Проверено на Linux:
591 passed в быстром наборе, только два прежних падения; целевые тесты локов,
аналитики, запросов, DDL и AST-запрета raw SQL прошли; Ruff/format/diff чистые.
PostgreSQL 17-тесты и живая Grafana не проверены: нет DSN, Docker daemon
недоступен по правам.

### 2026-12-19 — перезагрузка всех ПК из карточки обновлений

В настройках → «Обновления» добавлена кнопка «Перезагрузить все ПК»: после
подтверждения она отправляет существующую device-команду `system.restart`
каждому доступному не-Xbox ПК (offline/maintenance пропускаются) с отдельным
`Idempotency-Key`, показывает число отправленных и ошибки частичных отказов.
Проверено: 17 тестов `ClientUpdateStatus`, полный frontend набор 169/169,
typecheck и production build; `git diff --check`. Ручная проверка в браузере и
реальная перезагрузка Windows не выполнялись.

### 2026-12-19 — ACL рабочего стола в службе Watchdog и повтор обновления

Изменение и возврат ACL общего и личного Desktop выполняет `HubShell.Watchdog`
(LocalSystem); GUI передаёт службе только намерение и не получает прав
администратора. Служба сама определяет консольную сессию, пользователя и
Desktop, хранит исходный и ограниченный ACL в защищённом состоянии и возвращает
ограничение по сроку, выходу/сбою GUI, перезапуску и перезагрузке. После
локального отката стартовая или ручная проверка снова пытается установить
текущий выпуск. Сборка и 334 C#-теста на Linux прошли; реальная проверка ACL,
службы и обновления на Windows открыта.

### 2026-12-17 — доставка ограничений Windows-клиента (#11)

Шесть настроек зоны сохраняются и передаются через V2 heartbeat. Админка
показывает статус по отчёту ПК, отдельно от сохранённой версии. Добавлены
локальное применение, очистка Chrome и временное снятие по праву зоны.
Привилегированное применение службой остаётся открытым. Поведение требует
[Windows-пилота](22-windows-lockdown/CLIENT-RESTRICTIONS.md#windows-пилот-перед-подключением-службы).

### Обои Windows по зонам — реализовано, приёмка Windows открыта

Одна картинка на зону для рабочего стола Windows и экрана входа HubShell,
без запрета ручной смены обоев. Виджет не меняется. Доставка и критерии
приёмки — в [плане игровых мест](01-workstations/PLAN.md#обои-рабочего-стола-windows-по-зонам--запланировано).

### 2026-10-21 — main и Compose layout (50)

Согласованы main для deploy, проект hubshell и два самостоятельных файла:
compose.local.yml / compose.deploy.yml. Специальные YAML-теги убраны для графа Dockhand.
Стек hubshell получает новые пустые volumes; пользователь позже подключит свои
данные с клиентской базой и ПК. Старые тестовые данные не переносятся.

### 2026-10-19 — CI и отдельная копия NAS (50)

Ветка ci/client-updates опубликована, CI 39296815640 success. Dockhand
hubshell-test: 22 сервиса работают, migrations/topics exit 0; HTTP/auth/frontend
proxy и gRPC проверены. Отдельные пустые тома и секреты, auto-update off.
release/ обновлён из CI, подписи/hash/ZIP/INI проверены. Windows pilot завтра;
полный CD server-stage/cron ещё не проверен. Подробнее: план 50/STATUS.md.

### 2026-10-19 — аудит оставшихся условий (50)

69 scoped backend tests прошли; закрыта прямая PG concurrency матрица для
клиента/гостя/переноса. Runtime клиента после сборки не менялся, артефакты совпали
с BUILD-INFO. Полный план не завершён: публикация/CI ожидает ответа, затем нужны
live NAS/Compose и native Windows pilot. Проверенная граница — план 50/AUDIT.md;
цель blocked по внешним условиям, не complete.

### 2026-10-19 — локальная Windows-поставка (50)

Исходники зафиксированы локально: ci/client-updates, source 0c9d514.
Оба EXE пересобраны без внутреннего сжатия; GUI 108204802 bytes упакован
в EXE-only HubShell.zip 46524393 bytes. Setup ZIP 76279360 bytes;
PE/RSA/ZIP/hash/INI проверки прошли. 238 .NET tests и повторный E2E прошли,
failed polls сохраняют принятые installed/rolled_back результаты. Remote push,
CI/NAS и native Windows ещё не выполнены; публикация ожидает ответа пользователя.

### 2026-10-19 — Linux .NET HTTP E2E (50)

Два настоящих агента проходят TCP HTTP/PostgreSQL доставку: busy/missing gate,
restart backend под barrier, pilot, rollback/failed, retry и отчёт 2/2.
GUI/process/IPC test host симулирует; подписи/ZIP/auth/файлы настоящие.
65 scoped backend и 236 .NET tests прошли. Native Windows/Compose NAS остаются;
публикация ветки и CI запрошена, ответа ещё нет.

### 2026-10-19 — статус доставки в настройках (50)

Operator-only /current отдаёт последнюю доставку и server-owned confirmed/total/
статусы всех PC. Карточка показывает версии/ошибки, обновляется и снимает старые
данные при error/timeout. 64 scoped backend и 18 frontend tests, build прошли.
Браузеры CUA недоступны; visual/native/сквозная доставка остаются непроверенными.

### 2026-10-19 — запускаемый CD исполнитель (50)

CLI соединяет mirror/server stage/backend barrier/report с durable job/lock,
auth refresh и merge digest в Dockhand. Автовыбор возобновляет unfinished job,
затем GitHub latest; checkout только signed commit без dirty replacement.
57 scoped backend, 4 real loopback HTTP и 8 runner tests прошли. Host/cron,
полная Compose проверка, NAS и Windows остаются; реальная доставка не включена.

### 2026-10-19 — зеркало и части CD (50)

CI подписывает server image manifest того же release/commit. Добавлены проверяемое
атомарное зеркало, его read-only mount, ядро фаз CD и полный JSON/text отчёт.
Серверный stage включает dump/restore обеих БД, migration и app-only up/smoke.
56 scoped backend и 236 .NET tests прошли; 6 mirror/6 coordinator/4 server-order
tests, real PostgreSQL restore с контрольной строкой. Полный runner, постоянная
настройка Dockhand, Compose stage целиком и Windows pilot ещё не завершены.

### 2026-10-19 — служба обновления и bootstrap (50)

Standalone watchdog подключает HTTP loop, signed staging, begin-install,
pause/close/replace/health/rollback и восстановление. Machine secret защищён
DPAPI/ACL; установщик принимает индивидуальный enrollment и публичный ключ.
Добавлен HubShell.Setup.zip, HubShell.zip остаётся EXE-only. Проверено:
236 .NET tests, обе Windows-сборки на Linux, 5 ZIP/OpenSSL packager tests.
Native Windows/PowerShell не проверены. CD executor/mirror, статус оператора,
публикация и финальная пересборка EXE остаются в цели; план 50 активен.

### 2026-10-19 — HTTP и GUI обновлений (50)

Client updates подключён к bootstrap/HTTP: updater-only JWT <=900s, hashed credential,
ротация/отзыв, два раунда, конечный begin-install, независимое GUI confirmation.
Миграции 0085/86 защищают состав парка и identity; heartbeat разрешён. Готовность
требует confirmed V2 checkpoint, пустого Kafka outbox недостаточно. Добавлены GUI
блок входа/Windows pipe server и переносимый EXE install/rollback/recovery.
Проверено: 55 backend, 13 admission/snapshot, 227 .NET tests; Linux build, миграции,
Ruff/actionlint. Agent loop/secure config, CD, UI status, публикация и финальные EXE
ещё не готовы; план активен. Текущая сводка — план 50/STATUS.md.

### 2026-10-19 — подписанный пакет обновления (50)

Portable validator службы: RSA/SHA-256, совместимость, размеры/хеши, EXE-only ZIP,
отказ на ссылки/чужие пути/лишние файлы. Packager проверяет PE x64, детерминированно
создаёт ZIP <100 MB и подписанный manifest; CI использует внешний signing secret
и создаёт draft Release. 210 .NET tests, 4 Python/OpenSSL tests, actionlint прошли.
HTTP/auth/IPC/updater/CD и финальная пересборка EXE остаются; план активен.

### 2026-10-19 — ядро общего обновления ПК (50)

Миграции 0083/0084: постоянный Sessions barrier и deployment JSONB reports.
Защищены start/reactivation/transfer; общий lock устраняет гонку входа с барьером.
Доменный/application слой: два раунда всех ПК, пробный ПК, два подтверждения,
ошибка удерживает парк, operator retry не открывает его. 41 тест включая
реальную PostgreSQL/concurrency и session/transfer regression прошёл; scoped
Ruff и downgrade/upgrade новых миграций прошли в отдельной тестовой БД.
HTTP/bootstrap, auth службы, IPC/updater и доставка ещё не подключены.
Полный план остаётся активным; финальная сборка EXE/ZIP — после реализации.

### 2026-10-19 — первый срез CI/CD (50)

Отдельный watchdog host, source install/uninstall и publish/portable scripts;
старый host сохранён. Подготовлены Actions workflow и isolated TrueNAS Compose
по digest, пока без signed release и auto-deploy. Через Dockhand MCP проверены
окружение/repository/registry; сервер не менялся. 201 .NET tests, сборки GUI/службы,
win-x64 publish службы, Compose self-check и Ruff проходят.
План 50 `in_progress`; барьер, updater и отчёт CD ещё не реализованы.
Политика: недоступный ПК блокирует всех; ошибка одного удерживает весь парк.

### 2026-10-19 — план CI/CD и общего обновления ПК

[План 50](50-cicd-client-updates/PLAN.md), `planned`: выпуск сервера и ZIP,
отдельная служба updater, общий опрос всех ПК и разрешение замены только
при отсутствии сеансов на всех ПК. Предложен сохраняемый барьер новых входов,
повторный опрос, подпись пакета, откат EXE и отчёт CD по каждому устройству.
Код и продуктовые контракты не менялись; runtime не проверялся.

### 2026-10-19 — повтор наличной продажи и меню карты

Повтор временно не завершившейся оплаты пакета возобновляет исходный settlement
без второй кассовой записи; needs_review остаётся отдельным supervisor flow.
Повторный запрос после ожидания lock перепроверяет статус. Frontend пропускает
уже купленные пакеты при любой оплате и не показывает pending/review как успех.
Меню места закрывается по внешнему нажатию и Escape; проверено в Chrome mock.
Подробности — планы 31/35 и VERIFICATION. Рабочие данные не изменялись;
точная причина исходного наличного инцидента без текста ошибки не подтверждена.


### 2026-10-19 — исправление ночных пакетов V2

Активация и refresh передают подписанный active package в текущий клиентский
ledger. Постоянный тест ловит прежнюю поминутку после активации; добавлены
окна расходования, фиксированный срок активного окна, burn/stop и защита
остатка от повторных/отстающих ответов. Контракты backend/клиента уточнены;
protobuf расширен совместимыми полями. Детали и проверки — план V2.02 и VERIFICATION.
Обновлять backend-gRPC перед клиентом; production и старые списания не менялись.


### 2026-10-18 — проектирование самостоятельного V2-переноса места

[Черновик плана 33 V2](33-session-transfer/V2-PLAN.md): кнопка клиента/гостя,
выбор ПК, автоматическая авторизация, непрерывный расход времени, новая цена
зоны, подтверждённое сгорание несовместимого активного пакета и обычные стартовые
минуты при отсутствии тарифа. Закрепление target — 60 секунд с durable
expiry/recovery; после успеха источник перезагружается. Старый план 33 помечен
как V1-история. Реализация и контракты не изменены, проверки runtime не проводились.

### 2026-10-17 — отдельная бонусная аналитика

План 49: read-only owner-порт Clients, защищённый API и отчёт во вкладке
«Продажи»: потоки за период отдельно от текущих остатков; бонусы отдельно от
денежной выручки. 99 backend tests passed, 4 skips; 2 новых frontend tests и
production build проходят. Прежний AnalyticsView.test.tsx:215 падает отдельно.
Рабочая БД не менялась; ручная browser/Avalonia и Kafka проверка остаётся.


### 2026-10-17 — политика старых сессий и точная корректировка

[План 49](49-bonus-program/PLAN.md): новые сессии явно фиксируют программу,
неизвестные старые сессии сохраняют отключённую политику и не получают новый
grant молча. Операторская корректировка 0,01 с причиной/историей доступна
во время V2-игры, резерв и деньги защищены. Неопределённый ответ повторяется
с прежними данными/ключом. 159 backend / 16 frontend tests и production build
проходят, 5 skips; scoped Ruff/format/diff проходят. Аналитика и ручные сквозные
проверки ещё открыты; рабочая база не менялась.

### 2026-10-17 — пользовательская бонусная поминутка

[План 49](49-bonus-program/PLAN.md): переключатель Avalonia, серверный quote,
обновление резерва и durable отмена при потере ответа. Cancelled marker
блокирует запоздавший enable; повтор старой отмены не освобождает новый резерв.
Прежний offline бюджет действует в прежних пределах при ожидании увеличения.
177 backend / 186 client tests проходят, 6 skips; Windows-host build на Linux
проходит. Остаются старые сессии/миграционная политика, точная операторская
корректировка, аналитика и ручные сквозные проверки. Рабочая БД не менялась.

### 2026-10-17 — ядро бонусной поминутки V2

[План 49](49-bonus-program/PLAN.md): локальный signed бюджет, durable запрос,
максимальный split 0–100%, подтверждение обеих частей одной транзакцией,
ordered disable/release, серверный quote без резерва. 160 backend / 184 client
tests проходят, 6 infrastructure/memory skips; Windows-host build на Linux,
scoped Ruff/format/diff проходят. Пользовательский UI поминутки, отмена pending
запроса и бонусная аналитика ещё не завершены; рабочая БД не менялась.

### 2026-10-17 — серверная граница бонусного V2-бюджета

[План 49](49-bonus-program/PLAN.md): `EnableMinuteBonus`, история grant и
миграция 0082; выдача после подтверждения sequence/hash, атомарный резерв,
неизменяемые повторы. Server stop/interrupt сохраняет резерв до ordered client
stop. 113 tests passed / 5 skipped с отдельной PostgreSQL. Клиентское применение
и minute split/reconciliation ещё не подключены; план остаётся `in_progress`.

### 2026-10-17 — бонусная оплата пакетов и интерфейсы

[План 49](49-bonus-program/PLAN.md): атомарная оплата пакета бонусами/депозитом
после скидок, серверное подтверждение четырёх сумм, 100% бонусная оплата,
операторские настройки/продажа/точный счёт и Avalonia-покупка. V2 quote защищён
JWT/device/lease; подписанный receipt разделяет деньги и бонусы, pending выбор
сохраняется при перезапуске. Миграции проверены до `20261017_0081` только на
тестовой PostgreSQL. 190 backend / 179 client tests; 103 frontend passed и
1 падение в неизменённом AnalyticsView.test.tsx:215. Scoped Ruff/format (46 файлов),
frontend production и Windows-host build на Linux проходят. Поминутный signed
бюджет, бонусная аналитика и ручные проверки интерфейсов остаются открытыми.

### 2026-10-17 — подтверждённые начисления и FIFO долга

[План 49](49-bonus-program/PLAN.md): подтверждённые начисления за товары/пакеты/V2-минуты, pending до окончания сессии, FIFO-погашение всех долгов, общие настройки и история изменений. Миграции `20261017_0079` / `0080` проверены на отдельной PostgreSQL; working DB не менялась. Подключены bootstrap и workers через owner-порты, денежные V2-обновления перенесены в Clients writer. Проверки: 150 passed / 4 skipped; scoped Ruff/format/diff. Широкий unit/API: 422 passed / 23 skipped / 1 прежнее нарушение docstring-conventions. Остаются открытыми: бонусная оплата, signed V2-бюджет, UI/аналитика и сквозная проверка не завершены.

### 2026-10-17 — бонусный wallet, журнал и резерв

[План 49](49-bonus-program/PLAN.md): wallet в сотых бонуса, журнал, reserve/consume/release, атомарное старое пополнение и ручные API. Миграция `20261017_0078` проверена на отдельной PostgreSQL 17, в рабочей базе не применялась. Локальный read-only аудит: 11 клиентов, бонусы/расхождения 0. 95 scoped test passed, 1 skipped; Ruff/format/diff. Широкий прогон: 411 passed, 23 skipped, 1 прежняя ошибка docstring-проверки на 8 guest/V2-тестах. Четыре старых PostgreSQL-сценария падают на несовместимом `server_owned`; client top-up проходит. Начисления по покупкам, FIFO долга, V2 и UI остаются открытыми.

### 2026-10-16 — расчётное ядро бонусов и аудит остатков

Начат [план 49](49-bonus-program/PLAN.md), статус `in_progress`: чистые расчёты бонусной оплаты/начисления и read-only SQL-аудит legacy-остатков. Согласованы ставки 0–100% с шагом 0,01%, накопление дробей начисления, округление оплаты вниз и погашение старых долгов первым. 46 тестов, включая настоящую временную PostgreSQL, Ruff/format/diff. Рабочая база не запущена; миграция, финансовая интеграция, V2 и UI ещё не реализованы. Пользовательская бонусная оплата пока недоступна.

### 2026-10-16 — согласована бонусная программа

Зафиксированы правила в [плане 49](49-bonus-program/PLAN.md) и трёх продуктовых контрактах: 5% за игру, 2% за товары, оплата только игры до настраиваемых 100%, точность 0,01, без сгорания, ожидание погашения долга и серверный V2-резерв. Статус `planned`; код, миграции и runtime не менялись. До реализации уточнить округление, границы ставок и распределение погашений; проверить единицы старых остатков.

### 2026-10-15 — скидка категории в V2 поминутной игре

Backend выдаёт подписанную цену минуты с учётом `discount_category`; новый
`OfflineTariffSnapshot.is_per_minute = 11` позволяет клиенту продолжать игру
при скидке 100% без списания. В виджете — «Бесплатно»/«∞». Обновлены три
контракта, [план 46](46-v2-offline-event-platform/PLAN.md) и
[проверки](VERIFICATION.md). Linux: 79 backend / 172 client tests,
Windows-host build; Ruff/format/diff проходят. Runtime frontend не менялся.
Развёртывание, PostgreSQL/Kafka и native Windows не проверены. Для применения
обновить backend и клиент, затем войти заново; старые списания не пересчитаны.

### 2026-10-12 — отрицательный баланс и пакетные V2-проекции

- Поминутная reconciliation использует сохранённый signed debt limit; debit
  и подтверждение остаются одной транзакцией. Повтор не списывает деньги вновь.
- Package consume/burn обновляет entitlement через публичный transaction writer
  владельца пакетов. Проверяются клиент, тариф, settlement, текущий остаток и
  единственный active пакет; неоднозначный legacy UUID возвращает conflict.
- Поле баланса активной клиентской сессии читает локальный ledger и обновляется
  после minute commit, не дожидаясь portal snapshot.
- Онлайн-покупка выдаёт подписанный пакет с реальным entitlement ID и ключом
  покупки, поэтому тариф, созданный после входа, можно применить без замены
  ledger. Protobuf расширен: `OfflinePortalSnapshot.purchased_package = 15`,
  `OfflineSessionSnapshotPayload.purchase_idempotency_key = 32`.
- Linux: 49 backend checks с настоящей временной PostgreSQL, 72 C# checks;
  один live Kafka test пропущен. Windows host Release build на Linux: 0 ошибок,
  0 предупреждений. Ruff, format и diff checks проходят.
- Rollout: сначала backend-gRPC и v2-client-facts, затем клиент. Production
  data, старые confirmed facts/DLQ и активные ledger не переписывались. Их
  расхождения требуют отдельной сверки исходных событий; эти тесты не
  подтверждают восстановление прежней продовой цепочки или Windows runtime.


2026-10-12: Avalonia-клиент закрепляет тёмную Fluent-тему независимо от темы ОС,
чтобы вводимый светлый текст оставался виден на тёмных полях. 14 Linux headless
тестов прошли; ручная Windows-проверка ещё не выполнена. См. план 38.

2026-10-11: переносимая self-contained папка `release/` для Windows x64.
Адреса/публичные ключи — в `server.ini`, запуск watchdog на месте в `C:\GameClub`
через `start-service.cmd` от администратора с защитой ACL. Учётные записи не меняются.
Native Windows запуск/SCM/ACL остаются отдельной проверкой.

2026-10-11: реализован постоянный desktop-виджет без изменения Windows-пользователя
и kiosk policy. В Windows User-режиме Topmost выключен; foreground WinEvent скрывает
виджет в других приложениях и возвращает на Explorer Desktop в прежнем состоянии.
Обычное закрытие отменяется, выход убран из трея. Повторный Opened после Hide/Show
не запускает host/recovery повторно и не сбрасывает геометрию HUD. Скрытие владельца
отменяет незавершённое подтверждение и освобождает окно; история повторно показывается. Maintenance после существующей
проверки пароля — обычное окно без Topmost, доступно скрытие через прежнюю кнопку.
Добавлена опциональная LocalSystem-служба HubShell.Watchdog: проверка console-сессии,
запуск GUI с токеном/окружением текущего пользователя, session-local mutex, retry delay,
SCM recovery. Install/uninstall поддерживают службу с явными параметрами; Windows
учётные записи/политики не меняются. Установка только в Program Files от администратора.
Проверено на Linux: 148 .NET тестов, сборки Windows host и Avalonia/Linux;
синтаксис install/uninstall проверен PowerShell Parser 7.4.6 без исполнения скриптов.
Пользователь разрешил исключение из AGENTS.md: глобальный WH_KEYBOARD_LL только в
Locked. Подавляются Win и Win+D/Win+R; при User/Maintenance/Dispose hook снимается.
Unit-проверки: нажатия/отпускания, оба Win, снятие ограничения, доступность Ctrl+Alt+P.
Реальное подавление системных сочетаний на Windows не проверено.
Ctrl+Alt+Del не перехватывается. Native foreground/Win+D, SCM/WTS, restart с настоящим
ledger, Event Log, PowerShell installation и режим менеджера в Windows не проверены.


2026-10-11: крестик зарегистрированного и гостевого виджета сворачивает
клиент в вертикальную HUD-кнопку по `ref/Неоновый Windows 11 с HUD-таймером.png`.
Кнопка 68×280 DIP стоит вплотную к правому краю рабочей области, показывает
остаток сессии ЧЧ:ММ и разворачивает виджет по клику. Переход 260 мс;
закрытия клиента и изменения игровой сессии нет. Блокировка/maintenance
отменяют анимацию и показывают access-gate. Реализация общая для Linux/Windows.
Проверки: 137 .NET тестов (гость/аккаунт, сворачивание/разворачивание,
сохранение сессии, отмена перехода блокировкой, обновление времени после допродажи),
Skia headless-рендер и обе сборки на Linux. Native Windows/DPI и живой
backend-сеанс не проверены.


2026-10-11: история аккаунта, уведомление виджета (включая недостаток средств)
и подтверждения покупки/переноса/выхода приведены к тёмно-бирюзовому оформлению.
Подтверждения используют общую форму с высотой по содержимому, компактными кнопками,
отменой по Escape и начальным фокусом на отмене. Предупреждения и серверные действия
сохранены. История подстраивается по содержимому, длинный список прокручивается.
Проверено: 135 .NET тестов; Skia headless-рендер подтверждения (390×149),
истории и уведомления на Linux; сборки Avalonia/Linux и Windows host.
Живые покупки и native Windows-окна в этой проверке не запускались.


2026-10-11: гостевой V2-виджет оформлен по `ref/Синеокий рабочий стол с панелью HUBSHELL.png`.
Использована общая оболочка 390×до 700 DIP: «Гость», соединение, активная сессия,
оплаченные пакеты и выход. Данные аккаунта не показываются даже при старом portal
snapshot; аккаунт не создаётся. Список берётся из guest ledger, обновляется после
допродажи, скрывает exhausted/burned; отображает честный остаток в минутах.
Сохранено отображение ошибки доставки обновлений. Кнопка переноса отключена:
в референсе есть действие, но утверждённого V2 guest transfer use case/API нет;
сценарий переноса и его правила должны быть определены отдельно.
Проверено на Linux: 134 .NET теста (guest recovery, допродажа, уведомление UI,
изоляция старого профиля, выход), Avalonia/Linux runtime и Windows-host build,
Skia headless-рендер с тестовыми данными и без горизонтального переполнения.
Живые гостевая оплата/допродажа/выход, Windows tray и native smoke не проверены.


2026-10-11: post-login Avalonia widget оформлен по `ref/Панель HUBSHELL на рабочем столе Windows 11.png`.
Добавлены графитово-бирюзовая поверхность, аватар, компактные карточки, строки тарифов
и пакетов со статусами; перенос и история расположены рядом внизу. Существующие данные,
покупка/выход с подтверждением, сброс пароля, бронь и уведомления сохранены.
Окно 390 DIP, высота до 1000 DIP с учётом рабочей области и прокруткой.
Проверено на Linux: 134 .NET теста, Avalonia и Windows-host build без предупреждений,
Skia headless-рендер с тестовыми данными 390×1000 и 390×700, доступность нижних действий
при прокрутке и отсутствие горизонтального переполнения. Пинг и отдельный экран
«Все тарифы» не добавлены. Живые покупка/перенос/выход, Windows tray, позиционирование
на реальном мониторе и прозрачность Windows не проверены.


2026-10-11: регистрация Avalonia оформлена по `ref/Неоновая регистрация в GAMEHUB.png`:
общий фон и карточка места, заголовок, неоновые поля с иконками, кнопки на всю ширину
и отдельный текст справа. Поля, ограничения, маска телефона и V2 flow сохранены.
Ссылка на правила клуба не добавлена: целевой документ отсутствует.
Проверки: Linux runtime build, headless/Skia-рендер формы, 134 .NET теста.
Регистрация через живой backend и Windows native smoke не проверены.


2026-10-11: исправлен вход в аккаунт после завершённого гостевого V2 ledger:
повторный stop использует guest endpoint с payment ID, не account endpoint с пустым client ID.
Сохранён отказ при PermissionDenied; журнал не очищается. Иконки access-gate выровнены
в фиксированных Canvas/Viewbox. Проверено: 133 .NET unit/headless теста и Skia-рендер;
живой повторный вход и Windows smoke не выполнены.


2026-10-11: access-gate Avalonia оформлен по `ref/Неоновый вход в игровой клуб HUBSHELL.png`.
Фон `ref/фон для входа GAMEHUB.png` встроен в общий UI-ресурс Linux/Windows;
центральная карточка места, неоновые кнопки и блок справа заменяют прежнюю двухколоночную форму.
Сохранены вход по нику/телефону, регистрация, скрытый manager route, ошибки и серверная тема.
Восстановление пароля и системные кнопки из картинки не добавлялись.
Проверено: Linux build, 131 unit/headless тест, Skia headless-рендер 1120×680.
Живой backend login, ручной Linux smoke и Windows fullscreen/tray не проверены.


2026-10-11: размер карты мест по умолчанию изменён на 10 столбцов × 4 ряда.
Сохранённые настройки браузера имеют приоритет; 8 тестов MapScreen и production
build проходят. Контракт и frontend-план обновлены.

2026-10-11: исправлена повторная попытка автозакрытия кассы после ручного
открытия новой смены в тот же день (`uq_cash_shifts_close_idempotency_key`).
Расписание проверяет точные ключи выполненных действий; 18 unit-тестов кассы
и jobs проходят. Обновление работающего worker и PostgreSQL integration не выполнены.

Дата среза: `2026-09-17`<br>
Назначение: быстрый вход в проект без загрузки всего репозитория в контекст.

Этот файл фиксирует фактическое состояние кода, планов и проверок на дату среза.
Он не заменяет исходный код и детальные планы: при изменении контракта сначала
обновляются соответствующий план и проверка, затем эта сводка.

## 1. Как пользоваться сводкой

Порядок чтения для новой задачи:

1. `CODEX.md` — обязательные архитектурные и security-правила проекта.
2. Нужный раздел этой сводки — граница модуля, путь к коду и текущий статус.
3. Детальный владеющий план: [`plans/`](./),
   [`frontend/PLAN.md`](../frontend/PLAN.md) или [`win-client/PLAN.md`](../win-client/PLAN.md).
4. [`VERIFICATION.md`](VERIFICATION.md) — что реально проверено и где находится
   граница доказательства.

Обозначения статуса:

- `реализовано` — код и основной сценарий присутствуют;
- `проверено` — есть соответствующий тест, live smoke или другой указанный чек;
- `source-level` — подтверждено чтением/статическим контрактным чеком, но не
  полноценным запуском целевой платформы;
- `осталось` — следующая работа или ограничение, которое нельзя считать закрытым.

## V2: запланированная автономная событийная платформа

В ветке `V2` выполняется master-план
[`46-v2-offline-event-platform`](46-v2-offline-event-platform/PLAN.md). Это
целевая архитектура, не описание уже работающего кода. Она переводит только
Windows business-session path с server-owned gRPC расчёта на автономную сессию
после подписанного snapshot, Kafka, постоянные inbox/outbox и последующую
сверку сервером. V2 будет поставлена атомарной заменой: в конечном релизе нет
V1 runtime, режима workstation, fallback или постепенного переключения ПК.
Существующая PostgreSQL с бизнес-данными сохраняется как server-owned источник
snapshot и истории; V1-сессии не переносятся в V2 неявно.

План разделён на контрактные решения, event contracts, client ledger, server
reconciliation, deposit/payments, analytics, Grafana/Loki/Tempo/Prometheus,
migration и verification. До его выполнения текущие gRPC/product-contract
правила остаются действующими. Нельзя считать V2 реализованным по наличию схем
Storm BPMN или этого плана: нужны реальные PostgreSQL, Kafka, browser и native
Windows доказательства.

Checkpoint `CP-001` от `2026-09-27`: product contracts получили V2-границу, а
в backend добавлен изолированный `eventing_v2` foundation — канонический event
envelope и in-memory inbox duplicate/conflict boundary. Это подтверждено
4 focused unit-тестами и Ruff; Kafka, PostgreSQL outbox/inbox, Windows client,
платёжная доставка и observability ещё не реализованы.

Checkpoint `CP-002` от `2026-09-27`: добавлена additive migration
`20260927_0063_v2_event_inbox` и PostgreSQL adapter с уникальным ключом
producer/operation. 5 focused unit-тестов, Ruff и `alembic heads` прошли;
настоящая PostgreSQL concurrency-проверка не запускалась, потому что в
окружении нет `GAMECLUB_TEST_POSTGRES_DSN`.

Checkpoint `CP-003` от `2026-09-27`: inbox разделён на логические границы по
`consumer_name`, поэтому независимые worker groups смогут один раз обработать
один confirmed event каждая. 6 focused unit-тестов подтверждают duplicate и
fan-out in-memory; реальные Kafka workers и PostgreSQL concurrency evidence
ещё отсутствуют.

Checkpoint `CP-004` от `2026-09-27`: в backend добавлен FastStream поверх
Kafka и постоянная server outbox. Она сохраняет неизменяемый V2-конверт и
не отмечает его отправленным, пока Kafka не подтвердит публикацию; при ошибке
запись остаётся ожидающей повторной отправки. Есть точка подключения группы
`client_session_facts`, но настоящий процесс с PostgreSQL и Kafka ещё не
запускался. 10 focused unit-тестов, Ruff, проверка миграции и `git diff --check`
прошли; это не доказывает работу с реальным брокером или базой.

Checkpoint `CP-005` от `2026-09-27`: V2-конверт получил обязательные связи
причин (`causation_id`), сессии обработки (`correlation_id`) и W3C-трассу
`traceparent`. Входящий Kafka-конверт проходит строгую проверку до вызова
бизнес-обработчика, а FastStream передаёт trace context в заголовках Kafka.
13 focused unit-тестов это проверяют; реальная Kafka/OpenTelemetry-проверка и
совместимость с Windows-клиентом ещё не выполнялись.

Checkpoint `CP-006` от `2026-09-27`: создан общий Protobuf-контракт
`gameclub.events.v2.EventEnvelope`. FastStream теперь передаёт его bytes в
Kafka, а C# transport-проект подключает тот же исходный `.proto`. Номера полей
и reserved range защищены контрактным тестом. 36 Python-проверок и Linux-сборка
C# прошли; они не подтверждают реальное подключение Kafka или запуск на
Windows-ПК.

Checkpoint `CP-007` от `2026-09-27`: в переносимом C# ядре Windows-клиента
реализована V2-модель локального ledger. Она автономно расходует grant,
пакеты и поминутный баланс, покупает известные пакеты, корректно ведёт себя при
раннем выходе и применяет server balance delta один раз. 56 C# тестов прошли
на Linux; долговременное локальное хранилище, Kafka и реальный Windows-ПК ещё
не проверялись.

Checkpoint `CP-008` от `2026-09-27`: V2 ledger и client outbox сохраняются
одним DPAPI-защищённым Windows-файлом. Локальный координатор не позволит
сначала изменить баланс, а потом отдельно пытаться добавить событие в outbox.
58 C# тестов и Linux-сборка Windows-проекта прошли; DPAPI, сбой питания,
диск и права файлов всё ещё требуют проверки на реальном Windows-ПК.

Checkpoint `CP-009` от `2026-09-27`: в защищённый V2-снимок добавлен ClientInbox,
а outbox-отправитель удаляет факт только после ответа транспорта и не нарушает
порядок sequence при ошибке. C# сериализатор формирует полный общий Protobuf
конверт из сохранённого факта. 61 C# тест прошёл; реальный Kafka client/gateway,
retry и проверка Windows всё ещё не реализованы.

Checkpoint `CP-010` от `2026-09-27`: определён подписываемый
`OfflineSessionSnapshot` с balance, grant, пакетами и тарифными снимками.
Клиент создаёт ledger только после проверки подписи; Python и C# проверяют
одинаковые детерминированные bytes payload. 37 Python-проверок и 64 C# теста
прошли. Реальная выдача, ключи подписи и V2 login ещё не реализованы.

Checkpoint `CP-011` от `2026-09-27`: server domain проверяет непрерывность
sequence и hash-chain V2-фактов. Он не может незаметно принять пропуск или
подменённый предыдущий hash. 39 Python-тестов прошли; checkpoint пока не
записан в PostgreSQL и не соединён с реальным FastStream consumer.

Checkpoint `CP-012` от `2026-09-27`: `v2_session_chains` и PostgreSQL
compare-and-save adapter добавляют постоянный checkpoint sequence/hash-chain.
40 Python-тестов прошли. Нужна отдельная проверка на настоящей PostgreSQL с
`GAMECLUB_TEST_POSTGRES_DSN`: локальные тесты не доказывают блокировки и гонки
реальной базы.

Checkpoint `CP-013` от `2026-09-27`: backend подготовлен к подписи snapshot
через изолированный port, без хранения приватного ключа в V2-коде. 41 Python
тест прошёл. Реальный ключ Ed25519, key rotation и выдача snapshot при входе
ещё не реализованы.

Checkpoint `CP-014` от `2026-09-27`: добавлен изолированный Compose profile
`v2` с Kafka KRaft, явным созданием V2 topics и FastStream-процессом
`v2-server-outbox`. Процесс доставляет постоянный server outbox только после
подтверждения Kafka. Compose config, 42 Python-теста, Ruff и `git diff --check`
прошли; consumer клиентских фактов намеренно не включён до готовой одной
PostgreSQL-транзакции inbox+state.

Checkpoint `CP-015` от `2026-09-27`: живой Compose smoke подтвердил цепочку
PostgreSQL `v2_server_outbox` → FastStream → Kafka → Protobuf consumer. В ходе
проверки исправлены отсутствие `faststream[cli]` в образе и передача Kafka key
строкой вместо bytes; уже сохранённый pending факт был корректно доставлен.
Это не доказывает consumer клиентских фактов, финансы, observability или
Windows transport.

Checkpoint `CP-016` от `2026-09-27`: подготовлен source-level контур
наблюдаемости V2: FastStream получает OpenTelemetry/Prometheus middleware,
Compose — Collector, Prometheus, Loki, Tempo, Alloy и Grafana с начальной
панелью. Перед Loki типовые секреты маскируются. Конфигурация Compose и 42
contract-теста прошли, но Docker daemon не смог скачать новые образы из-за
недоступного IPv6 пути к registry; живое доказательство Grafana/метрик/логов/
трасс и Windows instrumentation пока отсутствуют.

Checkpoint `CP-017` от `2026-09-27`: добавлена атомарная server boundary V2
для пополнения. Один PostgreSQL commit пишет balance ledger, payment parts,
cash shift при наличном платеже, audit, immutable deposit и два outbox-факта;
клиент получает только идемпотентную delta без абсолютного баланса и payment
reference. В живой Compose PostgreSQL повтор изменил баланс ровно раз, Kafka
прочитала оба Protobuf facts для клиента и аналитики, а ошибка cash shift
откатила всё. Открыты HTTP/auth/session target, global ledger version,
refund/correction, operator UI, analytics consumer и C# inbound dispatcher.

Checkpoint `CP-018` от `2026-09-27`: исправлена V2 inbox-схема, чтобы один
Kafka факт мог попасть в несколько логических consumer groups. Новый атомарный
PostgreSQL reconciliation boundary проверяет тип/duplicate/hash-chain и одним
commit создаёт inbox, confirmed source fact, audit и result outbox; live test
подтвердил fan-out без второго side effect. Kafka consumer всё ещё намеренно
не включён до device/snapshot/lease validation, controlled reject/DLQ и
финансовых projections по фактам.

Checkpoint `CP-019` от `2026-09-27`: reconciliation теперь требует
server-owned активный неистёкший V2 lease, совпадающий по client/device/session;
без него нельзя записать inbox или outbox side effect. Migration `0066`
применена и PostgreSQL тест проходит. Выдача/revoke lease после device auth и
подписанного snapshot, а также публичный V2 login, пока не реализованы.

Checkpoint `CP-020` от `2026-09-27`: V2 deposit также требует matching active
lease до единого финансового commit. PostgreSQL test доказал отказ без lease и
однократный credit с повтором после lease. V1 UI top-up остаётся отдельным
совместимым маршрутом, пока не появятся V2 login/snapshot и V2 operator API.

Checkpoint `CP-021` от `2026-09-27`: V2 lease может быть бессрочным для
длительного offline, issuer запрещает второй active lease client/device, а
snapshot factory собирает новый подписываемый Protobuf payload из старых
server-owned Client/Session/Entitlement/Tariff данных. Production signer,
C# verifier и V2 login endpoint ещё отсутствуют.

Checkpoint `CP-022` от `2026-09-27`: backend подписывает snapshot отдельным
Ed25519 private key из server settings, а Windows transport проверяет его
набором public keys по `key_id`. Python/C# подтвердили общий standard vector и
подпись полного deterministic protobuf payload. Также `debt_limit_cents`
исправлен на единый неотрицательный предел долга для server snapshot и client
ledger. Ключи пока не подключены к production secret storage/deployment, а
device-authenticated V2 login с atomic lease/outbox ещё отсутствует.

Checkpoint `CP-023` от `2026-09-27`: migration `0068` сохраняет exact signed
snapshot, key id и hash рядом с V2 lease. В одной PostgreSQL-транзакции
создаются lease, `LoginSnapshotIssued` в outbox и audit; повтор возвращает те
же bytes без второго side effect. Server теперь отвергает client fact, если
его `snapshot_id`/версия не совпадают с lease. Реальный gRPC V2 login и выдача
snapshot в Windows access-gate пока не подключены.

Checkpoint `CP-024` от `2026-09-27`: migration `0069` вводит явный режим
рабочего места — все существующие ПК остаются в V1, а `v2_local_ledger`
включается отдельно. Новый V2 gRPC-вход требует совпадающую device identity и
пароль клиента, создаёт только V2-сессию и возвращает signed snapshot из
server-owned данных. Повтор после потери ответа возвращает сохранённый
snapshot без второго outbox/audit; это проверено unit, gRPC и настоящей
PostgreSQL. Новый proto подключён в C# transport, но access-gate его пока не
вызывает.

Checkpoint `CP-025` от `2026-09-27`: V2 login теперь сохраняет новую Session,
signed snapshot, lease, audit и login outbox одной PostgreSQL-транзакцией.
Sessions предоставляет узкий transaction writer, поэтому V2 не обращается к
его таблице напрямую. Настоящая PostgreSQL-проверка принудительно создаёт
конфликт lease после подготовки Session и подтверждает rollback без «висячей»
активной сессии. Нужна новая сборка контейнеров и ручной V2 gRPC-сценарий;
access-gate, public-key deployment, ротация и revoke пока не реализованы.

Checkpoint `CP-026` от `2026-09-27`: режим V1/V2 проходит через API,
операторский редактор и карту ПК. Backend сам запрещает смену режима при
активной сессии, а UI отключает этот выбор заранее. TypeScript typecheck,
11 frontend-тестов и backend-проверки прошли. Нужно открыть интерфейс в
обычном браузере и вручную проверить сценарий; тесты не подтверждают
расположение и читаемость элементов на экране.

Checkpoint `CP-027` от `2026-09-27`: появился защищённый HTTP-маршрут
V2-пополнения. Он требует operator permission, ключ идемпотентности и целевую
V2 session/device, проверяет lease и возвращает `pending_delivery` без
абсолютного баланса. API и PostgreSQL-проверки прошли. Операторский экран ещё
не использует этот маршрут и не показывает доставку на ПК.

Checkpoint `CP-028` от `2026-09-28`: пополнение из панели занятого V2-ПК
передаёт его активные session/device только в защищённый V2-маршрут, фиксирует
получателя и после server commit показывает `pending_delivery`. Экран не
выдаёт это за факт получения Windows-клиентом. TypeScript typecheck, component
test и frontend production build прошли; нужно открыть интерфейс в обычном
браузере и вручную пройти сценарий с настоящим серверным lease.

Checkpoint `CP-029` от `2026-09-28`: Windows-клиент проверяет адресный
`BalanceCreditApplied` до изменения локального баланса: server producer,
payload hash и client/session/device. ClientInbox применяет дельту ровно раз,
а чужое событие отклоняется без изменения ledger. Linux `dotnet test` прошёл:
69 тестов, включая отказ при подмене payload. Реального Kafka consumer и server-side подтверждения доставки ещё
нет, поэтому операторский экран пока честно показывает только pending.

Checkpoint `CP-030` от `2026-09-28`: Compose V2 получил отдельный FastStream
worker `v2-client-facts`. Он передаёт факт в PostgreSQL reconciliation без
server minute confirmation; accepted/duplicate завершают commit до Kafka
offset, а invalid/conflict сначала переносятся в закрытый DLQ. Добавлены
Prometheus/Grafana/Loki source configuration. Focused Python + PostgreSQL
проверки: 29 passed. Worker собран и работает: реальный факт прошёл Kafka →
PostgreSQL, consumer group имеет нулевой lag. Не проверены DLQ, restart между
commit и offset, TLS/SASL/ACL и Windows Kafka transport.

Checkpoint `CP-031` от `2026-09-28`: живой контур V2 наблюдаемости запущен в
Compose. Grafana видит Prometheus/Loki/Tempo и V2-панели; Prometheus видит
`v2-client-facts` как `up`. Реальный Kafka-факт дал два спана в Collector,
одну трассу в Tempo и записи worker в Loki. Исправлены runtime-настройки
Tempo, Collector, Loki и Alloy. Не доказаны redaction на реальном секрете,
alerting, RBAC/backup, metric→trace→log→audit drill-down и Windows telemetry.

Checkpoint `CP-032` от `2026-09-28`: confirmed серверное событие V2
пополнения получило суммы по методам оплаты для будущей аналитики. В Windows
сообщение эти суммы и платёжные ссылки не передаются. Переводчик создаёт по
одному идемпотентному analytics outbox факту на метод оплаты и отвергает raw
client event. Есть отдельный логический inbox `confirmed_analytics` с
безопасным повтором. 6 проверок, Ruff и diff-check прошли; FastStream consumer
и PostgreSQL-граница ещё впереди.

Checkpoint `CP-033` от `2026-09-28`: запущен отдельный worker
`v2-confirmed-analytics`. Он принимает только server-confirmed факты из
`v2.confirmed-domain-events`, одной PostgreSQL-транзакцией пишет logical inbox
и analytics outbox и не меняет деньги, сессии либо пакетные права. Повтор
безопасен, а conflict и повреждённый/неподтверждённый факт перед offset commit
попадают в `v2.failed-events`. 6 focused-тестов, Ruff, Compose config и
diff-check прошли; живой Kafka → worker → PostgreSQL контур и Prometheus
`up = 1` подтверждены. Backfill/projection, расходование депозита и следующие
типы confirmed фактов остаются отдельной работой.

Checkpoint `CP-034` от `2026-09-28`: `scheduler` ставит read-only
`analytics-projection`, а новый `analytics-worker` обслуживает только
analytics queues. Он переносит immutable analytics outbox в projection и не
возвращает неиспользуемый результат Dramatiq. Живой Compose-путь Kafka →
confirmed analytics inbox/outbox → Dramatiq projection подтвердил появление
`analytics_projection_events`; 6 integration и 11 unit-проверок прошли.
Backfill, метрики расходования депозита и новые типы confirmed фактов ещё не
реализованы.

Checkpoint `CP-035` от `2026-09-28`: подтверждённый сервером
`PER_MINUTE_DEBIT` стал отдельным V2 analytics fact. В client payload теперь
обязательны `amount_cents` и `tariff_id`; старый `debit_delta_cents` сервер
отклоняет. После проверки lease/snapshot/цепочки сервер пишет public confirmed
event без локального остатка баланса. Analytics считает его как
`wallet_debit_cents`, не увеличивая доход или пополнение второй раз. Unit,
настоящая PostgreSQL и Compose Kafka → outbox → analytics → Dramatiq projection
проверки прошли. Не реализованы backfill и события package/session/refund/
correction; также требуется отдельная проверка Kafka-транспорта на реальном
Windows-ПК.

Checkpoint `CP-036` от `2026-09-28`: backfill V2-поминутных списаний стал
возобновляемым. PostgreSQL хранит историческую границу, cursor и durable skip;
одна транзакция восстанавливает только server-owned факт, пишет analytics
outbox и продвигает cursor. Legacy `debit_delta_cents` не угадывается и не
считается. Настоящая PostgreSQL-проверка подтвердила skip, resume и повтор без
второй метрики. Пересборка Docker-контейнеров с этим кодом пока не прошла из-за
недоступного Docker Hub; действующие контейнеры ещё не выполняют новый actor.

Checkpoint `CP-037` от `2026-09-28`: продуктовое решение заменило постепенную
миграцию атомарным V2 cutover. Поставляемый релиз не поддерживает V1 runtime,
feature flag, per-PC mode или fallback; PostgreSQL с бизнес-данными остаётся.
До удаления V1 нужен полный V2-сценарий. В тестовом cutover server flow
принудительно завершает active V1 sessions; автоматически переносить их в V2
запрещено.

Checkpoint `CP-038` от `2026-09-29`: Linux V2-клиент после входа получает
отдельный V2-снимок кабинета через `OfflineSessionService`, поэтому тарифы,
история, баланс и операции покупки больше не зависят от V1 portal RPC. Старый
компактный размер Linux developer host восстановлен: после входа используется
виджет 390×700, а содержимое кабинета прокручивается внутри него; Windows host
продолжает применять собственный native window adapter. Сценарий сброса пароля
теперь показывает ошибку прямо в форме, не очищает поля при неудаче и повторно
входит после успешного сохранения нового пароля.
Добавлена проверка gRPC-сценария входа, тарифного каталога и истории: backend
5 focused-тестов, C# client 91 тест, сборка Avalonia без предупреждений.
Контейнеры backend пересобраны, `/health/ready` подтверждает PostgreSQL/Redis.
Остаётся ручная проверка в новом Linux-клиенте: купить тариф с достаточным
балансом и открыть «История аккаунта»; автоматические тесты не подтверждают
раскладку элементов native-окна.

Checkpoint `CP-039` от `2026-09-30`: Linux Avalonia-клиент получил ранний
локальный журнал запуска с ротацией 2 МБ и переменной
`GAMECLUB_CLIENT_LOG_PATH`. В журнал попадают выбранные адреса V2, enrollment,
состояние подключения, вход, сброс пароля и gRPC-код/причина ошибки; пароли,
токены и содержимое авторизации не записываются. Проверены Linux-сборка без
предупреждений, 91 C# тест и реальный старт с созданием `/tmp/hubshell-client.log`.

Checkpoint `CP-040` от `2026-09-30`: по журналу Linux-входа найден зависший
активный V2 lease, связанный уже с завершённой серверной сессией. В тестовой
базе этот lease точечно отозван. Backend теперь переводит конфликт lease в
понятный gRPC-код `ALREADY_EXISTS`, а consumer факта `SESSION_STOPPED` в одной
транзакции завершает server session и отзывает lease. Backend gRPC и worker
пересобраны, `/health/ready` подтверждает PostgreSQL/Redis; ручной повтор входа
после обновления клиента ещё требуется.

Checkpoint `CP-041` от `2026-09-30`: устранена причина отклонения всех Linux
client facts. C# Protobuf-сериализатор больше не передаёт пустой
`optional previous_hash` у первого события: в proto3 это считалось бы
присутствующим значением и backend отклонял envelope как `invalid_envelope`,
после чего следующие sequence получали `reconciliation_gap`. Worker теперь
пишет в журнал точную причину invalid envelope и reconciliation rejection.
Добавлен регрессионный C# assertion для отсутствия `previous_hash` у первого
факта; 91 C# тест, 6 backend focused-тестов, Ruff и `git diff --check` прошли.
Реальные Kafka/worker контейнеры пересобраны и запущены; повторный ручной вход
и принятие первого факта новым session id ещё нужно подтвердить.

Checkpoint `CP-042` от `2026-09-30`: добавлен отдельный поведенческий набор из
33 тестов для расчёта времени, поминутного списания, пакетов, тарифных
ограничений и гостевых продаж. 22 C# теста проверяют V2 runner/ledger: пять
бесплатных минут, переход на поминутку, списание каждой due-minute, задержку и
повторный tick, откат часов, лимит долга, exhaustion, приоритет пакета,
покупку/идемпотентность и early exit. 11 Python-тестов проверяют гостевые
наличные/безналичные и смешанные платежи, идемпотентность, аудит границ
количества, аудиторию, канал продажи, зону, занятую станцию и кассовую смену.
Полный C# набор прошёл `113` тестов, backend-срез поминутки/каталога — `53`,
новый гостевой файл — `11`. В ручной Linux-сессии
`582467e4-6726-4d5a-8c09-0b69e00b90f0` сервер принял sequence 1–9: пять
`login_grant_consumed`, три `per_minute_debit` по 100 копеек и
`session_stopped` после нулевого баланса; lease отозвана после завершения.

## 2. Назначение и границы продукта

GameClub / HUBSHELL — операторская система игрового клуба: карта мест и состояние ПК,
клиенты и гости, бронирования, игровые сессии, тарифы, продажи, касса,
аналитика и Windows-клиент рабочего места.

Сейчас это **модульный асинхронный монолит backend**, а не набор отдельных
микросервисов. Границы модулей и публичные application-порты оставлены так,
чтобы выделение сервиса позже было возможным, но преждевременное дробление не
делается.

Основные внешние поверхности:

| Потребитель | Транспорт | Назначение |
| --- | --- | --- |
| Browser/operator UI | HTTP JSON через FastAPI BFF | dashboard, карта, CRM, каталог, продажи, касса, настройки, аналитика |
| Windows client | gRPC + Protobuf | MAC enrollment, device auth, heartbeat, команды, user portal, подтверждённый выход и session gateway |
| Background workers | Dramatiq/Redis | billing reconciliation, reservation no-show, кассовое расписание |
| PostgreSQL/Redis | infrastructure adapters | долговременные факты/настройки и технический кэш/брокер |

Сравнение с обязательными продуктовыми контрактами выполнено и оформлено в
[`plans/29-contract-alignment/PLAN.md`](29-contract-alignment/PLAN.md). Текущий
срез добавляет durable entitlement queue и consumption с окнами/auto-next,
device login-grant, payment parts, guest paid-start prerequisite, entry
decision, one-active-client guard, session snapshot, transfer, offline replay,
durable settlement retry/audit и portal/Avalonia queue activation. В качестве
следующего архитектурного решения зафиксирован Avalonia как единственный
Windows UI production path: Linux становится development-host для
build/run/test, тогда как Windows остаётся производственной платформой и
финальной platform-smoke границей. Историческая миграция описана в
[`plans/38-avalonia-linux-first`](38-avalonia-linux-first/PLAN.md). Полное
контрактное закрытие ещё не достигнуто: открыты production cross-owner UoW/
provider policy, полная browser/accessibility matrix и native Windows evidence.
Остаток нарезан на планы
[`30–34`](30-entitlements-meter/PLAN.md), [`35`](35-frontend-contract-consumers/PLAN.md),
[`36`](36-windows-client-contract-consumers/PLAN.md), [`37`](37-platform-integration-evidence/PLAN.md)
и [`38`](38-avalonia-linux-first/PLAN.md). Локальный development-only инструмент
для Figma authoring описан отдельно в
[`39-figma-local-bridge`](39-figma-local-bridge/PLAN.md): он не входит в
runtime Windows-клиента и не служит доказательством Figma cloud-access.

## 3. Карта репозитория

| Путь | Что находится внутри | Роль |
| --- | --- | --- |
| [`backend/`](../backend/) | Python-приложение, модули, миграции, proto, тесты | API, бизнес-правила и инфраструктура |
| [`backend/src/gameclub_backend/`](../backend/src/gameclub_backend/) | composition root, application, modules, jobs, HTTP/gRPC | реализация backend |
| [`backend/src/gameclub_backend/modules/`](../backend/src/gameclub_backend/modules/) | bounded contexts | домен, use cases, repositories, handlers |
| [`backend/proto/gameclub/v1/`](../backend/proto/gameclub/v1/) | source-of-truth `.proto` | native gRPC-контракты |
| [`backend/alembic/versions/`](../backend/alembic/versions/) | миграции `0001`…`0061` | схема PostgreSQL; локальная команда `uv run --directory ./backend alembic heads` на 2026-09-20 показывает `20260918_0061` |
| [`backend/tests/`](../backend/tests/) | unit, API, contract, jobs, PostgreSQL checks | автоматические проверки backend |
| [`frontend/`](../frontend/) | React/Vite-приложение и nginx image | операторская web-оболочка |
| [`frontend/src/app/`](../frontend/src/app/) | композиция App, shell, PanelHost, Redux store/hooks и API facade | UI orchestration и серверный state boundary |
| [`frontend/src/features/`](../frontend/src/features/) | feature-экраны и контекстные панели operator UI | локальный UI-flow по bounded feature-модулям |
| [`frontend/src/api/`](../frontend/src/api/) | DTO, HTTP API client и нормализаторы | typed API boundary; вызовы экранов проходят через Redux facade |
| [`frontend/src/styles/`](../frontend/src/styles/) | каскад operator UI, разложенный по тематическим блокам | сохранённый порядок CSS-правил |
| [`win-client/`](../win-client/) | Linux-first Core/Avalonia solution, Windows production adapters, scripts, tests | клиент игрового ПК |
| [`win-client/src/GameClub.Client/`](../win-client/src/GameClub.Client/) | Domain/Application/Infrastructure/Presentation | Windows implementation |
| [`win-client/src/GameClub.Client.Core/`](../win-client/src/GameClub.Client.Core/) | portable Domain/Application/ports, safe infrastructure helpers and shared `MainViewModel` | `net8.0` migration core |
| [`win-client/src/GameClub.Client.Avalonia/`](../win-client/src/GameClub.Client.Avalonia/) | shared Avalonia App/MainWindow, resources and Linux developer host | Avalonia `11.3.2` UI host |
| [`win-client/src/GameClub.Client.Windows/`](../win-client/src/GameClub.Client.Windows/) | Windows production composition for the shared Avalonia window | DPAPI/restart/command plus fullscreen/widget/tray adapters; native smoke remains open |
| [`plans/README.md`](README.md) | общий индекс и зависимости | навигация по планам |
| [`plans/`](./) | детальные планы backend-модулей, Windows-lockdown и связанные контракты | единое хранилище implementation-планов |

Ранее в корне существовали пустые каталоги `plans/00-foundation`…
`plans/06-win-client`, а фактические backend-планы находились в `backend/plans/`.
Теперь детальные планы перенесены в корневой `plans/`; старые пустые каталоги
удалены. `backend/PLAN.md`, `frontend/PLAN.md` и `win-client/PLAN.md` остаются
короткими owner-level входами без копирования детальных implementation-планов.

## 4. Технологический стек

### Backend

- Python `>=3.12,<3.13` и `uv`;
- FastAPI + Uvicorn — HTTP/BFF и health endpoints;
- gRPC `grpcio` + Protocol Buffers — native/internal transport;
- SQLAlchemy async + `asyncpg` — PostgreSQL access;
- Alembic — migrations;
- PostgreSQL `16-alpine` — источник истины бизнес-фактов;
- Redis `7-alpine` — Dramatiq broker, refresh-token storage и технический cache;
- Dramatiq — фоновые/retry-задачи;
- FastStream поверх Kafka — V2 publisher/consumer для событий автономной
  сессии; процесс и Kafka-инфраструктура пока не развернуты;
- PyJWT — JWT access/refresh/device tokens;
- Pydantic Settings — конфигурация через `GAMECLUB_*`;
- pytest/pytest-asyncio/httpx — тесты; Ruff — lint и форматирование.

Основные ограничения зависимостей и версии находятся в
[`backend/pyproject.toml`](../backend/pyproject.toml). В domain нельзя импортировать
FastAPI, PostgreSQL, Redis, gRPC или Dramatiq; application работает через
`typing.Protocol`, SQL остаётся в infrastructure.

### Frontend

- React `19.1.x` + ReactDOM;
- TypeScript `5.9.x`;
- Vite `7.1.x`;
- Tailwind CSS `4.1.x` через `@tailwindcss/vite`;
- Lucide React `0.468.x`;
- Node `22-alpine` для build image;
- nginx `1.27-alpine` для раздачи и proxy `/api`.

### Windows client

- C# / .NET `8`;
- текущая production реализация: Avalonia `11.3.2`, shared Core/Tests и Windows
  production composition на
  `net8.0` собираются с SDK `8.0.425` в Linux; Windows-only adapters
  изолированы в `GameClub.Client.Windows` и публикуются только для `win-*`;
- минимальная Windows deployment ОС сохраняется Windows 10 build `17763`;
- `Grpc.Net.Client 2.66.0`, `Google.Protobuf 3.28.2`, `Grpc.Tools 2.66.0`;
- x86, x64 и ARM64; тестовый проект сейчас рассчитан на x64;
- xUnit и Microsoft.NET.Test.Sdk для unit-тестов.

### Локальная инфраструктура

Корневой [`docker-compose.yml`](../docker-compose.yml) поднимает:

`postgres:5432` → `redis:6379` → `backend-migrate` → `backend-http:8100`,
`backend-grpc:51051`, `worker`, `scheduler` и `frontend:80`. По умолчанию на
host опубликованы frontend `3100`, HTTP `8100`, gRPC `51051`, PostgreSQL `55432`
и Redis `56379`; значения можно переопределить через `.env`.

Frontend image проксирует `/api` в `backend-http`. Windows-клиент подключается к
опубликованному host-порту gRPC, а не к Docker-имени `backend-grpc`.

## 5. Архитектура и потоки

```text
Browser
  -> host :3100 -> frontend/nginx :80
  -> /api -> backend-http/FastAPI :8100
  -> application use case / public module port
  -> PostgreSQL (facts, ledgers, settings) + Redis (technical state/cache)

Windows client
  -> configured host gRPC endpoint :51051
  -> auth metadata / device identity
  -> Workstation, Session, Catalog, Reservation, Billing, Analytics services

scheduler -> Dramatiq/Redis broker -> worker -> reservation/billing/cash jobs
```

Слои backend: `presentation` переводит HTTP/gRPC в команды, `application`
оркестрирует use case и транзакционные границы, `domain` содержит правила,
`infrastructure` содержит PostgreSQL/Redis/JWT/broker adapters.

Ключевые правила:

- frontend не подключается к PostgreSQL, Redis или внутренним gRPC-портам;
- backend-модули не читают сырые таблицы друг друга;
- Redis не является источником истины денег, продаж, сессий или настроек;
- деньги — integer cents, без `float`, с ledger/snapshot и автором операции;
- изменяющие и финансовые операции защищаются idempotency key, audit и явным
  подтверждением;
- на одном ПК допускается только одна active session;
- reservation владеет бронью, Sessions — фактом игры, Catalog — тарифом,
  Billing — charge, Clients — профилем и balance ledger, Cash Shifts — наличным
  ledger, Sales — фактом продажи, Analytics — read-only агрегациями;
- Windows получает только allowlisted команды и темы; произвольные shell/system
  commands запрещены.

## 6. Backend: фактические модули

Код всех модулей находится в
[`backend/src/gameclub_backend/modules/`](../backend/src/gameclub_backend/modules/).
HTTP handlers находятся рядом с модулем в `presentation/http.py`, а сборка
зависимостей выполняется в
[`presentation/http/app.py`](../backend/src/gameclub_backend/presentation/http/app.py).

| Модуль | Что уже есть | Контракт / следующий шаг |
| --- | --- | --- |
| Foundation | async app, config, health, resources, error contract, audit, migrations, generated proto | план помечен `in_progress`; закрыть интеграционные и deployment-вопросы |
| Auth/Security | JWT access/refresh/logout, hash refresh storage, permissions, audit, gRPC auth/TLS policy, dev device bootstrap | production enrollment hardening, token/key rotation, secret storage и внешняя TLS-конфигурация |
| Workstations | registration по device/MAC, heartbeat, stale/offline state, groups/zones, themes, commands, ACK, expiry, lockdown policy, manager verifier, management CRUD, installation binding | rebind policy/rate limit и native kiosk checks |
| Clients/Guests | client CRUD/search, canonical phone, balance ledger/top-up, discount category/password flow, server portal registration/login, password reset with one-time passwordless login and forced change, client-scoped JWT и истории; guest profile без balance и guest links | production credential rotation |
| Client groups | contract boundary для группы клиента, default group, settings CRUD и allow-negative/negative-limit policy | implementation есть; DSN migration/live сценарий и production audit evidence остаются по плану 44 |
| Catalog/Time/Tariffs | categories, products, stock/purchase cost, tariff lifecycle, `block`/`per_minute`, discounts, quote, snapshot, publish/archive, daily sale/usage windows, `time_restricted`, audience/channel filtering and entitlement snapshot | next-compatible auto-start и broader production/browser/native evidence; F-10 operator-only guest sale implementation есть в [`plans/44-fixes-features`](44-fixes-features/PLAN.md) |
| Reservations | availability preflight, conflict protection, lifecycle, multi-resource create, client/guest, async no-show sweep, HTTP/gRPC/timeline support, server `CheckEntry` with 30-minute lock | Avalonia/operator decision consumer and PostgreSQL concurrency matrix |
| Sessions | active/completed lifecycle, start/get/list/stop/interrupt, workstation lock, idempotency, device gateway, tariff quantity, meter integration with package fallback, остановкой по окончании бесплатных минут без денег или ставки и insufficient-balance stop, entitlement consumption/auto-next, one active client guard, guest payment link, login grant и server-backed session snapshot с time notifications; фоновое списание загружает правила клиентской группы для лимита долга | stop acknowledgement/access-gate/restart sequence, PostgreSQL package/debit UoW, transfer concurrency и heartbeat/native evidence остаются отдельной границей |
| Billing | completed-session charge, quote/financial snapshot, atomic balance debit, bounded group debt policy, reconciliation record/retry, metered billing with login-grant subtraction, entitlement mixed payment parts and durable settlement review/retry | automatic mixed-payment rollback, DSN concurrency и provider settlement остаются; bonus/refund/reserve/external finance — отдельный backlog |
| Reports/Dashboard | read-only current revenue/dashboard data and audit-backed activity | расширенные reports/read models по нагрузке |
| Cash Shifts | open/close, cash ledger, movements, references, approvals, schedules, provider-neutral producer boundary | реальные provider/webhook producers и отдельные finance integrations |
| Product Sales | client/guest sale, stock reservation, price/cost/category snapshots, balance/cash settlement boundary, mixed payment parts, idempotency, HTTP API | atomic cross-part reconciliation, basket/order, returns, bonuses, external acquirer |
| Notifications | notification rules CRUD, thresholds, stable event id, session snapshot/HTTP/gRPC transport, frontend settings editor, Win Core deduplication and Windows sound/balloon adapter | native Windows audio/toast smoke and folder-package permission checks остаются |
| Analytics | read-only overview/client analytics, daily/hourly dynamics, occupancy, zones/PC/tariffs/payment methods, margin, segments, CSV и gRPC read contract; модернизация по `stats.md` спроектирована в [`plans/11-analytics/PLAN.md`](11-analytics/PLAN.md) и [`METRICS-DICTIONARY.md`](11-analytics/METRICS-DICTIONARY.md) | финансовые факты Payment/Wallet/Revenue, retention/cohorts, deposit aging, profitability, period comparison, drill-down, фоновые отчёты и heavy projections |
| Payment Methods | CRUD `/api/v1/payment-methods`, validation, PostgreSQL repository, migration seeds `balance`/`cash`/`transfer`, settings UI | provider activation/settlement integrations добавляются отдельно |

### HTTP BFF surface

Основные prefixes: `/api/v1/auth`, `/workstations`, `/workstation-groups`,
`/clients`, `/guests`, `/catalog`, `/reservations`, `/sessions`, `/billing`,
`/cash-shifts`, `/sales`, `/analytics`, `/payment-methods`, `/client-groups`,
`/notification-rules`, `/audit`.

Для browser это единственная бизнес-точка входа. Защищённые use case повторно
проверяют permissions независимо от видимости кнопок во frontend. В частности,
`settings.manage` нужен для payment methods и настроек групп, `analytics.read` —
для аналитики, а финансовые действия имеют отдельные права/approval boundary.

### gRPC source of truth

В [`backend/proto/gameclub/v1/`](../backend/proto/gameclub/v1/) определены:

`SystemService`, `WorkstationService`, `ClientService`, `ClientPortalService`, `CatalogService`,
`ReservationService`, `SessionService`, `BillingService`, `CashShiftService` и
`AnalyticsService`. На runtime endpoint публично регистрируются только
`SystemService`, `WorkstationService`, `ClientPortalService`, `ReservationService`
и `SessionService`; операторские CRUD/read-сервисы остаются HTTP BFF-контуром.

Generated Python находится в `backend/src/gameclub/v1/`, а C# project напрямую
подключает исходные `.proto`. Payment Methods и Product Sales в текущем срезе
имеют HTTP BFF-контракт; отдельного protobuf service для них нет.

### Background jobs

- `jobs/reservations.py` — no-show/sweep;
- `jobs/billing.py` — reconciliation и связанные billing retries;
- `jobs/cash_shifts.py` — расписания кассовых смен;
- `jobs/scheduler.py` — периодическая постановка задач.

Для каждой фоновой операции важны retry, идемпотентность, timeout и понятное
поведение после окончательной ошибки.

## 7. Frontend: операторская оболочка

Frontend разделён на композиционный слой `frontend/src/app/`, feature-модули
экранов и панелей в `frontend/src/features/`, typed API boundary в
`frontend/src/api/`, адаптеры/mock data и переиспользуемые shared-компоненты.
`frontend/src/App.tsx` оставлен тонким re-export для совместимости, а
`frontend/src/app/App.tsx` содержит только auth-gate и композицию shell.
Redux Toolkit агрегирует auth, workspace и UI-контекст; API facade отправляет
асинхронные операции через thunk, поэтому screen components не создают API-клиент.
CSS сохранён в исходном каскадном порядке, но разбит на файлы в `frontend/src/styles/`.

Реализованные области:

- тёмный shell с постоянной навигацией, topbar, статусом соединения и доступными
  keyboard/focus/error states;
- dashboard и spatial map как главный workspace;
- карта с фиксированной карточкой места `112x84px`, восемью колонками,
  внутренним scroll-frame и отдельной легендой/панелью; grid не зависит от
  ширины окна так, как прежняя fluid-сетка;
- polling карты и операционных данных с целевой задержкой до 5 секунд; backend snapshot cache
  в Redis — ключ `gameclub:workstations:snapshot:v2`, bounded TTL 20 секунд;
  кэш сохраняет `session_mode`, а новая версия ключа отбрасывает снимки старого формата;
- карта/панель ПК с V2-командами блокировки и перезапуска; исторические V1-сессии
  доступны только для чтения. Панель фиксирует режим активной сессии, не
  переключает набор команд при polling и содержит одну точку входа в продажу;
- причина чередования V1/V2 в панели была в Redis snapshot cache без `session_mode`;
  новый формат сохраняет поле и использует новый ключ. Migration `20261002_0071`
  переводит оставшиеся строки PostgreSQL в V2, но откажется идти дальше при
  активной V1-сессии до подтверждённого cutover;
- сохранение session/product idempotency keys в рамках одной попытки checkout,
  чтобы повторный запрос не создавал вторую сессию или второе списание;
- один retry через refresh token для BFF `401/403`; stale operator permissions
  восстанавливаются dev-refresh до выпуска нового access token;
- CRM, debounce-поиск от 3 символов ника или 4 цифр телефона, canonical phone,
  top-up и просмотр balance ledger;
- каталог: категории, товары, остатки, закупочная цена, draft/publish/archive
  тарифы и discount rules;
- reservations timeline, availability preflight и conflict states;
- кассовые смены, движения, approvals для correction/close discrepancy;
- настройки зон/ПК/тем Windows и CRUD способов оплаты: добавить, изменить,
  деактивировать или удалить;
- аналитика с отдельными отчётами «Обзор», «Посещаемость», «Занятость» и
  «Продажи»; выбор периода, фильтры, сравнение и экспорт CSV. Графики показывают
  выручку по дням, посещаемость по дням и игровое время по часам; таблицы — места,
  залы, товары, оплаты и клиентов. Признанный доход и пополнения депозита берутся
  из v2 финансового отчёта; сервис передаёт выбранный период в хранилище, а
  списания с баланса не добавляются к выручке повторно.

Бизнес-расчёты и финансовая истина не дублируются в React. Frontend отображает
ответы BFF и управляет operator flow; окончательные проверки конфликтов,
permissions, баланса, stock и идемпотентности выполняются backend.

Отложено на стороне frontend: полноценный realtime transport, расширенная
browser/device matrix, order checkout для смешанных тарифов сверх базовой
entitlement queue, production-scale UI для тяжёлых отчётов и native Windows
flows.

## 8. Windows client

Основной проект: [`win-client/src/GameClub.Client/`](../win-client/src/GameClub.Client/).

| Слой | Содержимое |
| --- | --- |
| `Domain` | connection state, heartbeat, command/session snapshots, lockdown policy |
| `Application` | access-gate и session coordinators, ports для backend/token/executor |
| `Infrastructure` | gRPC adapter, bearer metadata, health, enrollment, token storage, Windows command/power adapters, endpoint policy |
| `Presentation` | portable `MainViewModel` and Avalonia bindings; Avalonia `MainWindow` contains access-gate, manager, portal/session, tariffs, transfer, history and booking surfaces |
| `tests` | Linux: access-gate, session coordinator, password verifier, endpoint policy и Avalonia headless smoke; Windows adapters проверяются отдельным native smoke |

Уже реализовано в source-level срезе:

- borderless fullscreen locked gate; после авторизации compact borderless
  widget, always-on-top и hide/show tray button;
- MAC enrollment, installation identity в AppData, device JWT и bearer metadata;
- server-streaming command receiver с `expires_at`, ACK/NACK, reconnect backoff
  и ограниченным in-memory duplicate guard;
- allowlist `display.lock`, `theme.apply`, `session.start/stop` и структурный
  payload; произвольные shell-команды не принимаются;
- группы передают theme key через heartbeat; неизвестная тема возвращается к
  `standard`;
- locked startup/access-gate, manager maintenance через отдельный credential и
  локальный `Ctrl+Alt+P` route на сфокусированном access-gate, idle relock,
  relock при auth 401/403;
- manager shortcut открывает только password form, а успешная проверка переводит
  в maintenance без пользовательской сессии; session locked/zero-balance handling
  и controlled restart после подтверждённого stop;
- план [`43-manager-maintenance-hotkey`](43-manager-maintenance-hotkey/PLAN.md)
  добавляет локальный `Ctrl+Alt+P` route: shortcut открывает только manager
  password form на сфокусированном Locked gate; OS shell disable остаётся
  отдельным native Windows/policy этапом.
- deployment/publish/kiosk preview scripts с backup/restore и явным `-Apply`;
  `build-portable-exe.ps1` собирает single-file self-contained EXE с заранее
  зашитыми non-secret HTTP/HTTPS endpoint metadata для передачи на клиентский ПК;
  закрытая private LAN допускает HTTP без белого IP.
- server-backed register/login/profile/history screen показывает баланс,
  операции, списания времени, товары, тарифы/сессии и доступное время; portal
  snapshot теперь передаёт ordered package queue, explicit activation RPC/UI,
  каталог тарифов для подтверждённой покупки и будущие подтверждённые брони
  клиента для текущего места;
- операторский сброс пароля очищает старый hash без генерации временного
  секрета; сброшенный аккаунт входит без пароля только до обязательной смены
  пароля в Avalonia-клиенте с повтором и серверным подтверждением.

Windows-клиент не хранит баланс и не выполняет финансовые операции. Сервер
остаётся источником истины сессии и billing.

Не закрыто: cross-owner settlement/reconciliation UoW и fault-injection matrix,
production hardening enrollment/rebind/token rotation, native
`dotnet restore/build/test`, запуск под обычным пользователем, реальный
reconnect/theme/restart smoke и Assigned Access/Shell Launcher с ограничением
Explorer/Alt+Tab/других приложений. App-level lock не считается заменой Windows
security boundary. Каноническая матрица профилей и rollback — в
[`plans/22-windows-lockdown/POLICY.md`](22-windows-lockdown/POLICY.md); детали
evidence — в
[`win-client/docs/SUPPORT-MATRIX.md`](../win-client/docs/SUPPORT-MATRIX.md) и
[`plans/29-contract-alignment/PLAN.md`](29-contract-alignment/PLAN.md).

## 9. История сделанных срезов

Последовательность работы, зафиксированная планами и кодом:

1. Foundation: async backend, config, health, error/status conventions,
   repositories, migrations, generated protobuf и Compose.
2. Auth/Security: JWT access/refresh/logout, permissions, audit, gRPC auth/TLS
   policy и dev bootstrap для device.
3. Workstations: регистрация/heartbeat, состояние ПК, команды, группы, темы,
   management и lockdown policy.
4. Clients/Catalog/Reservations: профили, guests, canonical phone, ledger,
   товары/категории/остатки, тарифы/discounts, quote, бронирования и timeline.
5. Sessions/Billing: фактический lifecycle `active -> completed`, locks,
   idempotency, interrupt, charge snapshot, debit и reconciliation.
6. Cash Shifts: отдельный наличный ledger, approvals, schedules и producer
   boundary без смешивания с клиентским balance.
7. Operator redesign: единый dark shell, spatial map, sliding panels, checkout,
   CRM, catalog, cash desk и live BFF flows.
8. Product Sales/Analytics: товарные продажи со stock/settlement snapshots и
   read-only analytics по завершённым sessions, charges и sales.
9. Live metered billing: per-minute delta, grace minutes, insufficient-balance
   stop и sequential block quantity.
   - Исправлен общий Dramatiq broker для job actors; live metering вынесен в
     отдельную очередь и worker, чтобы billing retry backlog не блокировал
     списание активных сессий.
   - Исправлена проверка промежуточного списания: метр проверяет только новую
     дельту, сохраняет дробные секунды между тиками и не закрывает длинную
     сессию при достаточном балансе; добавлены подробные данные в журнал отказа
     списания и регрессии для длинных/последовательных сессий.
10. Последний прикладной срез по запросам пользователя:
    - исправлены fixed-size map cards, отдельный scroll-frame и короткий polling карты;
    - добавлен Redis snapshot cache с TTL 20 s;
    - checkout защищён от повторного session/product submit;
    - stale permissions при BFF `403` обновляются через refresh;
    - в Settings добавлен CRUD payment methods;
    - analytics BFF/live flow проверен после исправления authorization path.
11. Deployment-подготовка Windows-клиента:
    - внешние host-порты Compose разделены с системными default-портами;
    - добавлен unpackaged single-file self-contained publish для одного EXE;
    - endpoint defaults клиента синхронизированы с новым HTTP/gRPC-профилем.
12. Автоматическое подключение и user portal:
    - MAC enrollment с installation binding, `pending/approved/disabled` и
      миграциями `0032/0033`;
    - `ClientPortalService` в gRPC с device-scoped registration/login и
      client-scoped JWT, histories и available time;
    - Avalonia pre-auth fullscreen gate и server-backed login/register/profile/history;
    - portable publish получил baked HTTP/HTTPS endpoint parameters и не требует
      env/bootstrap/token setup на игровом ПК.
    - enrollment получает понятный rejected-state при конфликте installation id;
      уже привязанное место нельзя случайно изменить на другой MAC без отдельной
      rebind-операции.
    - добавлен in-process gRPC smoke для portal registration/snapshot с проверкой
      client/device scope.
    - portal login/register теперь создаёт server-backed active session на текущем
      ПК; Avalonia-клиент и карта администратора получают snapshot через короткие циклы
      gRPC/HTTP polling, WebSocket для MVP не вводился.
    - password reset flow не возвращает временный пароль и переводит Avalonia-клиент в
      обязательную форму установки нового пароля.
13. Восстановление после restart/reconnect и зональные тарифы:
    - heartbeat возвращает active session snapshot, а device-authenticated
      `ClientPortalService.Resume` восстанавливает именованный portal session
      без хранения клиентского пароля или portal token на диске;
    - global tariffs и tariffs текущей workstation zone выдаются в Win portal
      и operator sale checkout; backend дополнительно блокирует несовместимые
      session start и guest payment;
    - source/unit/API/gRPC/frontend проверки прошли, native Windows
      restart/reconnect smoke остаётся отдельной границей плана 41.

Детальные задачи и решения: [`plans/README.md`](README.md) и таблица
проверок ниже. В README есть небольшое расхождение: Product Sales уже имеет
`plans/10-product-sales/PLAN.md` со статусом `done`; индекс обновлён и больше
не использует старый путь `backend/plans/`. Для фактического доказательства
приоритет у кода, детального плана и `VERIFICATION.md`.

## 10. Чекапы и границы доказательства

### Уже выполнено на текущем checkout

| Чекап | Результат | Что именно доказывает |
| --- | --- | --- |
| `uv run --directory ./backend pytest -q` | `174 passed, 19 skipped` без `GAMECLUB_TEST_POSTGRES_DSN` на срезе 2026-09-17; PostgreSQL suites пропускаются без DSN | unit/API/contract/jobs, включая groups/debt, sale channel, mixed entitlement payment, durable entitlement reconciliation, notification snapshot transport, sale/usage windows and protobuf/gRPC contracts |
| `uv run --directory ./backend pytest -q -m "not integration and not slow"` | `153 passed, 18 deselected` на срезе 2026-09-16 | явный offline/release-safe прогон без инфраструктурных suites |
| `uv run --directory ./backend pytest -q -m "api or contract"` | `41 passed, 138 deselected` на срезе 2026-09-17 | отдельная проверка HTTP/gRPC/protobuf boundaries, включая tariff audience/window contracts |
| `uv run --directory ./backend ruff check .` | успешно (повторено 2026-09-02) | lint backend |
| `uv run --directory ./backend ruff format --check <затронутые Python-файлы>` | успешно | форматирование текущего среза; полный checkout дополнительно содержит 2 старых неформатированных файла |
| `npm --prefix ./frontend run typecheck` | успешно (повторено 2026-09-15) | TypeScript compile/type boundary; Redux workspace snapshot и stale-response guards |
| `npm --prefix ./frontend run lint` | успешно (2026-09-15) | noUnusedLocals/noUnusedParameters TypeScript boundary |
| `npm --prefix ./frontend run build` | успешно на срезе 2026-09-15 | TypeScript build и production Vite build, включая zone-scoped tariff requests |
| `npm --prefix ./frontend run test` | `25 passed` на срезе 2026-09-17 | Vitest API boundary плюс component/accessibility slice для login, map/tooltip, sale/payment parts, deposit recipient confirmation, booking, offline-routing, confirmation и settings resources; browser visual/realtime matrix ещё не закрыта |
| `npm --prefix ./frontend run test:coverage` | `19 passed`; line coverage `17.18%`, guardrail `17%` | первый измеренный frontend baseline; coverage не заменяет behavior/accessibility tests |
| `uv run --directory ./backend pytest --cov=src/gameclub_backend --cov-report=term-missing` | `154 passed, 18 skipped`; line coverage `70.10%`, guardrail `70%` | первый измеренный backend baseline без DSN; integration coverage не доказана |
| `docker compose config --quiet` | успешно | Compose syntax/config |
| `docker compose up -d --build` | исторически успешно в прогоне 2026-09-02 | backend stack тогда был пересобран/restarted; PostgreSQL/Redis/HTTP/gRPC/frontend healthy, migration head `20260902_0048`, HTTP и gRPC smoke прошли; после новых миграций этот Compose-чек нужно повторить; native Windows client в compose не входит |
| Изолированный PostgreSQL test stack | `docker-compose.postgres-test.yml`, `scripts/prepare-postgres-test.sh`, `scripts/run-postgres-tests.sh`; контейнер `hubshell-test-postgres` на `127.0.0.1:55434`, Alembic head `20260918_0061`, repeatable seed | проверено 2026-09-21: полный backend с `GAMECLUB_TEST_POSTGRES_DSN` — `234 passed`; PostgreSQL marker run — `21 passed, 213 deselected`; повторный seed не создаёт дубли | это отдельная локальная test-база; Redis-тесты требуют отдельного `GAMECLUB_TEST_REDIS_URL`, production backup policy не доказывается |
| Backend static quality | `uv run --directory ./backend ruff check .`, `ruff format --check src tests alembic/versions`, `mypy src tests` | проверено 2026-09-21: все проверки успешны; mypy без ошибок в `253` файлах, форматирование `314` файлов | статические проверки не заменяют browser, Redis, Compose и native Windows evidence |
| live `POST /api/v1/auth/device-enrollment` без назначенного MAC | `202 pending` | опубликованный BFF enrollment route и безопасный ответ без device/operator token |
| Linux enrollment после Compose restart | успешно | клиент ограничил список MAC до 16 адресов, получил `200 approved`, а операторская карта получила свежий heartbeat `Avalonia Linux smoke`; native Windows-ПК этой проверкой не покрыт |
| Live HTTP smoke | успешно | fresh operator token, `/auth/me`, payment methods, analytics 200, sales 200, auth-aware error path |
| Redis cache smoke | TTL около `16 s` сразу после чтения | cache key created with bounded 20 s TTL; Redis не заменяет DB |
| Playwright headed smoke | частично успешно | login, dashboard/map/PC context, bookings, clients, catalog sale confirmation, analytics, cash, settings, offline heartbeat lock и disabled sale/booking actions; полная contract/browser matrix ещё не закрыта |
| Product/catalog smoke | `PUT` существующего товара → `200` | regression after backend rebuild |

### Чеки, которые ещё нужны

| Направление | Почему не закрыто |
| --- | --- |
| PostgreSQL integration/concurrency | без DSN 18 тестов пропускаются; при dev DSN все 157 backend-тестов проходят, включая package/transfer/offline/settlement mixed-fault evidence; production cross-owner UoW/provider policy остаётся открытой |
| Avalonia migration | Core/Avalonia/tests Linux solution собрана SDK `8.0.425`: Debug build без warnings, `34 passed`; `win-x64` framework-dependent artifact собран cross-publish. `MainViewModel` emitted only из portable Core; access-gate и portal перенесены |
| Windows native | `GameClub.Client.Windows.sln` ведёт на Avalonia production host; Linux source build без warnings и self-contained `win-x64` folder-publish создаёт PE GUI artifact с `hostfxr.dll`. DPAPI, restart/power, command stream, fullscreen/скруглённый compact widget и native tray изолированы в Windows adapter; Windows runtime и kiosk evidence остаются обязательны |
| Kiosk security | `NoRun=1` provisioning доступен только как optional full-kiosk profile; базовый `app_gate` возвращает `Win+R` после входа. Assigned Access/Shell Launcher, обычный пользователь, edition, Explorer/Alt+Tab, recovery и restore требуют целевой Windows-машины |
| Browser matrix/realtime | подтверждён локальный headed smoke основных routes и offline/confirmation guards; полноценный набор браузеров, queue/entry/transfer/guest/error/accessibility matrix и realtime transport не выполнялись |
| Production security | нужны real secret storage, enrollment rate-limit/rebind, backups и deployment policy; TLS/mTLS certificates обязательны только при внешнем доступе |
| Heavy analytics | текущий overview/client/CSV синхронный read model; финансовое разделение Payment/Wallet/Revenue и расширенные показатели из `stats.md` требуют отдельных вертикальных срезов; фоновые отчёты с retry/status/file ещё не сделаны |

## 11. Следующие задачи

### P0 — тестовый контур

Выполняется план [`42-test-overhaul`](42-test-overhaul/PLAN.md): backend сохраняет
рабочий unit/API/contract слой, устаревшие source-level assertions обновлены,
крупные test modules разделены по bounded context, а русские behavior-docstring
закреплены convention guard-тестом. Для backend добавлены явные unit/API/contract
и PostgreSQL/Redis/concurrency markers с offline-командами. Frontend получил
Vitest foundation; C# Linux-runnable solution восстановила компиляцию после
Avalonia-миграции. Открыты browser visual/realtime, DSN и native Windows gates;
coverage guardrail установлен на измеренном старте.

### P0 — доказать текущий MVP

0. Завершить [`план 40`](40-avalonia-product-flows/PLAN.md): interaction-level
   UI tests и native Windows publish/run tray/window/kiosk smoke.
   Linux Core/Avalonia build/test/run и `win-x64` cross-compile artifact уже
   получены; это не Windows runtime proof.

1. Repo-side задачи планов [`30`](30-entitlements-meter/PLAN.md)–[`36`](36-windows-client-contract-consumers/PLAN.md)
   закрыты доступными source/unit/API/visual checks; native/runtime границы
   остаются явно отмеченными в [`37`](37-platform-integration-evidence/PLAN.md)
   и его evidence report.

2. На целевой Windows-машине выполнить native verification и kiosk rehearsal;
   локальный backend suite с dev PostgreSQL/Redis уже прошёл: `157 passed`.
2. На Windows выполнить:

   ```powershell
   Set-Location "C:\Git\HubShell"
   .\win-client\scripts\verify-windows.ps1 -Architecture x64 -Configuration Debug
   ```

   После этого вручную проверить access-gate, обычного пользователя,
   reconnect, theme, session stop/restart и отсутствие секретов в файлах/логах.
   Для передачи на клиентский ПК собрать portable-файл:

   ```powershell
   Set-Location "C:\Git\HubShell"
   $authAddress = Read-Host "Production AuthAddress (http://private-LAN или https://external)"
   $grpcAddress = Read-Host "Production GrpcAddress (http://private-LAN или https://external)"
   .\win-client\scripts\build-portable-exe.ps1 `
     -Architecture x64 `
     -Configuration Release `
     -EnvironmentName production `
     -AuthAddress $authAddress `
     -GrpcAddress $grpcAddress
   ```
3. Проверить основной browser flow в поддерживаемых браузерах и определить
   порог нагрузки/частоту polling; при необходимости перейти от polling к
   согласованному realtime transport.
4. Реализовать плановую задачу Analytics по background reports через Dramatiq:
   status, retry, хранение результата и безопасная выдача файла.
5. Выполнить ручной Figma Desktop setup плана
   [`39`](39-figma-local-bridge/PLAN.md) и проверить ограниченный local bridge
   на двух новых artboards; до этого его status остаётся `source-level`.

### P1 — production readiness

- hardening per-device enrollment: rebind policy, rate limit, pairing, rotation;
- access/refresh key rotation, revocation policy и полноценный secret storage;
- external production HTTPS/gRPC TLS, при необходимости mTLS, certificate issuance/rotation;
  для закрытой private LAN допустим insecure HTTP/gRPC без белого IP;
- Windows Credential Manager hardening и kiosk provisioning Assigned Access/
  Shell Launcher с обратимой политикой;
- backup/restore, deployment/observability policy и load checks.

### Product backlog

- [`plans/45-steam-guest-launcher/PLAN.md`](45-steam-guest-launcher/PLAN.md) —
  отдельный контур разрешённых гостевых Steam-аккаунтов: собственный
  PostgreSQL-контейнер, HTTP-сервис на порту `8200`, Windows-агент
  `HubShellSteam.exe` и самостоятельное подтверждение работы раз в 30 секунд.
  При отсутствии подтверждений пять минут сервис освобождает аккаунт.
  Контур не использует таблицы, деньги или команды HubShell. Есть исходный код
  и unit-тесты аренды/освобождения; ещё нужно вручную проверить запуск
  контейнеров с настоящими секретами и работу Steam на реальном Windows-ПК.
- Сводный backlog из [`fixes.md`](../fixes.md) вынесен в
  [`plans/44-fixes-features/PLAN.md`](44-fixes-features/PLAN.md): P0 — переход
  package→per-minute, локальный таймер без перезапуска от одинакового heartbeat
  и stop/access-gate/restart; P1 — платежи,
  группы, отрицательный баланс и guest policy; P2 — Windows UI, уведомления и
  tooltip карты. Для отрицательного баланса формула credit-времени не нужна:
  UI показывает `0 минут`, а backend применяет политику группы.
- внешние payment provider/webhook integrations;
- basket/returns и order-семантика сверх entitlement queue из P0-плана;
- bonus spending, reservations of funds, refunds и guest cashier flow;
- retention/cohort/LTV и тяжёлые read projections, XLSX/PDF reports;
- notifications, employees/roles, расширенный audit;
- только после подтверждённой нагрузки — выделение модулей в deployment units.

## 12. Повторяемые команды

Из корня:

```bash
cd /home/daniel/HubShell
cp .env.example .env
docker compose up -d --build
docker compose ps
docker compose logs -f backend-http
```

Backend:

```bash
cd /home/daniel/HubShell
uv sync --project ./backend
uv run --directory ./backend python scripts/generate_proto.py
uv run --directory ./backend alembic upgrade head
uv run --directory ./backend pytest -q
uv run --directory ./backend ruff check .
uv run --directory ./backend ruff format --check src tests alembic/versions/20260830_0031_payment_methods.py
```

Интеграционные проверки требуют DSN:

```bash
cd /home/daniel/HubShell
GAMECLUB_TEST_POSTGRES_DSN=... GAMECLUB_TEST_REDIS_URL=... uv run --directory ./backend pytest -q
```

Для отдельной локальной PostgreSQL-проверки:

```bash
cd /home/daniel/HubShell
./scripts/prepare-postgres-test.sh
./scripts/run-postgres-tests.sh
```

Скрипты поднимают только контейнер `hubshell-test-postgres`, применяют Alembic,
добавляют повторяемые тестовые факты и передают приложению
`GAMECLUB_TEST_POSTGRES_DSN`. Остальные контейнеры Compose при этом не запускаются.

Frontend:

```bash
cd /home/daniel/HubShell
npm --prefix ./frontend install
npm --prefix ./frontend run typecheck
npm --prefix ./frontend run build
```

Windows — только PowerShell на Windows:

```powershell
Set-Location "C:\Git\HubShell"
.\win-client\scripts\verify-windows.ps1 -Architecture x64 -Configuration Debug
dotnet test win-client\GameClub.Client.sln --configuration Debug -p:Platform=x64
```

Для solution используется `-p:Platform=x64`; `--arch` для solution не является
эквивалентом и приводит к ошибке SDK `NETSDK1134`.

## 13. Правила обновления Summary

После каждого substantive-среза обновлять минимум:

1. фактический статус нужного детального плана;
2. соответствующую строку/раздел `VERIFICATION.md` с границей доказательства;
3. этот файл: историю, изменённые контракты, новые пути и открытые задачи;
4. migration head/protobuf/API surface, если они изменились;
5. список чекапов — отдельно для unit, PostgreSQL/Redis integration, Compose,
   browser visual/live и Windows native.

Не считать задачу закрытой только потому, что она есть в плане или UI-кнопка
видна: нужен проверяемый backend use case и подходящий чек уровня требования.

### 2026-10-11 — стартовые бесплатные минуты

`GAMECLUB_LOGIN_GRANT_MINUTES=1` вынесен в .env и общий backend environment Compose. Целое число от 0; применяется к новым сессиям через сохранённый серверный grant и V2 snapshot. Подробности: [30-entitlements-meter/PLAN.md](30-entitlements-meter/PLAN.md).

### 2026-10-11 — V2 grant → per-minute и ошибка локального ledger

Исправлен состав нового signed snapshot: пакетные тарифы имеют
`per_minute_price_cents=0`; единственную поминутную ставку выбирает существующий
`CatalogService.find_per_minute_tariff`. Клиент после ошибки minute commit
сохраняет ссылку на ledger, приостанавливает новые списания, журналирует исходное
исключение и разрешает явное завершение даже при закрытом access-gate.
Защита от замены активного ledger и pending outbox сохранена.

Linux воспроизводит ошибку старого snapshot с двумя положительными ставками:
grant списывается, следующий debit бросает исключение, ledger остаётся Active.
Это подтверждает дефект данных, но не устанавливает причину конкретного
Windows-инцидента без исходного snapshot/исключения. Старый сохранённый snapshot
не переписывается: завершить прежнюю сессию и получить новый signed snapshot.

2026-10-11: отдельная категория `v2.minute` для диагностики
`ConsumeV2DueMinutesAsync`: этап ошибки, ledger/snapshot контекст и stack trace;
успешные minute commits без логирования пустых ticks. Проверено на Linux:
39 V2 access-gate/billing тестов, сборка и `git diff --check`.
Windows-запись client.log на реальном стенде ещё не проверена.

<<<<<<< HEAD
2026-10-12: гостевой operator interrupt теперь закрывает клиент при следующем успешном guest poll; запись server stop и сжигание всей очереди используют общий ledger-путь. Проверено на Linux (76 .NET / 2 backend); production smoke остаётся.
=======
2026-10-12: Windows User-виджет постоянно показан под обычными окнами
(HWND_BOTTOM), вместо Hide/Show при переключении приложений. Проверка каждые
250 мс восстанавливает окно после Win+D без фокуса, Topmost или смены HUD.
Maintenance сохраняет ручное скрытие. Native Windows проверка остаётся обязательной.
>>>>>>> 6eff53637abdbff36cfb5824892a9a82fb64b00b

### 2026-10-13 — согласован первый этап Xbox

[План 48](48-xbox-places/PLAN.md), первый этап `implemented`: Xbox на общей карте без
клиента; только гостевая операторская оплата блочных Xbox-тарифов. Продажа
запускает сессию, допродажа продлевает её; без депозитов, поминуток, пауз,
переносов и бронирования. Backend хранит срок и закрывает просроченную сессию
после рестарта. Продажи входят в общий финансовый и кассовый учёт с фильтрами
Xbox/место/тариф. Три продуктовых контракта уточнены: V2-only применяется к ПК,
серверный таймер Xbox не возвращает PC V1 runtime. Sonoff — второй этап.
Код backend/frontend и миграция 0075 реализованы; protobuf и код win-client не менялись.
PostgreSQL/API, frontend build, Chrome и 167 тестов клиента проверены.
Миграция с существующими PC-данными проверена на отдельной базе;
промышленный выпуск, Kafka/Redis worker, native Windows и Sonoff не проверены.
Подробности и известные общие ошибки проверок — в плане 48.

2026-10-13: временно скрыта кнопка «Заблокировать клиент» в панели ПК из-за активного V2 ledger после display.lock; «Прервать сессию» сохранено. Проверено: 8 frontend-тестов (PcPanel/Xbox), production build. Развёртывание и браузер не проверены; существующий зависший ledger этим изменением не исправляется.

Проверка полного frontend набора после бонусной аналитики: 111 passed,
1 прежнее падение AnalyticsView.test.tsx:215 (статус товарного блока).
Изменение ожидания на асинхронное не устраняет ошибку; пробное изменение
откачено. Новые бонусные UI-тесты проходят. Graphify обновлён (прежние
предупреждения парсинга/метаданных сохраняются).

2026-10-25: добавлены backend/client тесты ночного окна 21:00–07:00
со стартом 19:37, балансом 240 ₽ и ставкой 2,33 ₽. Проверены автоматический
переход в пакет и stop в 07:00; воспроизведён неизменный серверный баланс
при отсутствии V2-фактов. Linux: 66 backend / 59 .NET tests.
Подробности и границы доказательства — в плане 46 и VERIFICATION.md.

2026-10-25: подготовлен [план актуальности серверных V2-данных](46-v2-offline-event-platform/BACKEND-FRESHNESS-PLAN.md).
Включены доставка/сверка, безопасный replay, финансовая свежесть snapshot и
проверки Kafka/PostgreSQL/операторской карточки. Реализация не начата.

### 2026-11-06 — независимое обновление ПК, первый этап (50)

Согласована замена ожидания всего парка обновлением каждого ПК отдельно.
Контракты обновлены; [новый план](50-cicd-client-updates/INDEPENDENT-UPDATES.md).
Реализованы отдельные задания, миграция 0087, независимые Sessions barriers
и автоматическое продвижение задания при опросе службы. 46 PostgreSQL/domain/HTTP
тестов прошли. Назначение версий, совместимость при входе, автодоставка и UI
ещё не завершены. NAS/Windows недоступны; подключения не выполнялись.

2026-11-06 — план 50: постоянное назначение release policy, миграция 0088,
проверка подписи/архива на backend и автоматические задания при опросе службы.
59 scoped backend tests + 2 .NET/TCP HTTP/PostgreSQL E2E прошли. Независимый
E2E проверяет выключенный/занятый второй ПК, rollback, изоляцию ошибки и retry.
0088 downgrade/re-upgrade и scoped Ruff/format/diff-check прошли.
Допуск по списку совместимых версий, CD-публикация назначения и UI ещё не готовы.
NAS/Windows недоступны; GUI/process/IPC E2E моделируются на Linux.

2026-11-06 — план 50: допуск по свежей GUI-версии/installation JWT подключён
к созданию/реактивации сессии, восстановлению доступа и целевому ПК переноса.
Policy/наблюдения атомарны с новым входом; активная игра и Kafka-подтверждение
ранее подписанных фактов сохраняют прежний контур. Новый snapshot проверяет
конкретный workstation_id вместо барьеров всех ПК. HTTP и V2 gRPC enrollment
выдают installation_id; JWT предыдущей установки не подтверждает новую.
Проверки: 77 release/auth/admission tests, затем 45 admission/V2 login/guest
после исправления неизвестной новой сессии; 38 enrollment/V2 login/guest/transfer,
11 HTTP/gRPC enrollment, 13 PostgreSQL reconciliation (1 Kafka/Redis skipped),
2 .NET TCP E2E с repair старого EXE, 62 .NET gate/visibility/update tests.
Наборы пересекаются, их числа не складываются. Windows host собран на Linux
без warnings/errors; 0089 downgrade/re-upgrade, scoped Ruff и diff-check прошли.
Полный CD, UI всех независимых заданий, поставка и native NAS/Windows не доказаны.

2026-11-06 — план 50: sync-client-release.py связывает подписанное зеркало
и backend policy с версией реально запущенного сервера, без ожидания всех ПК.
CI добавляет release labels, server release env и публикацию main/v-tag Release;
Compose задаёт read-only доступ к закреплённому ключу. 9 sync, 8 mirror,
14 backend/package/.NET E2E, 9 legacy CD и 4 server-order tests прошли; Compose
validator и actionlint 1.7.7 прошли. Docker boundary sync в unit моделируется;
настоящий JsonApi publisher проверен TCP/HTTP/PostgreSQL E2E. GitHub CI/новые
образы/NAS cron ещё не запускались. Инструкция: план 50 CLIENT-UPDATE-RUNBOOK.md.

2026-11-07 — план 50: /current и карточка настроек показывают весь независимый
парк, версии и статусы без ложного общего закрытия. 18 scoped backend/E2E tests,
17 frontend tests, production build и scoped Ruff прошли. Frontend lint: прежние
unused imports ChevronDown (AppShell.tsx), MoreHorizontal (MapScreen.tsx). Браузерная
fixture карточки проверена при 1100/390 px: 5 строк, нет overflow страницы;
скриншоты в output/client-update-ui. Живой NAS/backend в браузере не использовался.

2026-11-07 — план 50: локальная win-x64 поставка d0b82e6e602d (dirty snapshot),
PE/RSA/ZIP/hash проверены; старый release сохранён. 103 backend workflow tests,
241 .NET tests, 47 standalone tests прошли. Аудит исправил guest polling при
блоке версии и исключение старых migration/oneoff контейнеров. Остаток: operator
retry на исправленный policy release после failed старого выпуска.
Матрица и границы доказательства: 50-cicd-client-updates/INDEPENDENT-AUDIT.md.

2026-11-07 — план 50: recovery на исправленный release завершён локально,
105 backend workflow tests, 21 frontend tests, production build/actionlint/Ruff
прошли. E2E: настоящий JsonApi/backend restart/PG/два .NET agents/два signed EXE;
failed v1 → explicit retry-current → confirmed v2 без снятия барьера до успеха.
История и идемпотентность сохранены; UI key привязан к failed round.
Кандидат 2302d734f484: Setup ZIP 76 325 733 bytes, подпись/PE/ZIP/hash проверены.
241 .NET и 47 standalone — предыдущий актуальный срез того же runtime-кода.
Новые CI/NAS/Windows gates не выполнены; итоговая граница — INDEPENDENT-AUDIT.md.

### Упрощение установки Windows (50)

[План](50-cicd-client-updates/STARTUP-UPDATE-PROPOSAL.md): реализован путь чистой установки из EXE и ZIP из трёх файлов. На Linux проверены сборка Windows host и упаковка. Переход старой службы и сетевое обновление при старте в работе.

План 50: добавлены общий указатель на подписанный выпуск, загрузка без учётных данных updater и встроенный ключ Watchdog. На Linux проверены HTTP, отказ при неверном ключе и наличие ресурса в сборке. Подключение к старту клиента в работе.

План 50: новый server.ini с ServerAddress, вычисление gRPC endpoint и получение публичного ключа V2 через bootstrap. Формат прежней установки поддерживается. Стартовое обновление ещё не подключено.

План 50: разовая замена EXE и откат реализованы в переносимом сценарии. Windows-подключение к проверке журнала и запуску GUI ещё в работе.

План 50: Watchdog подключён к стартовой проверке при новом ServerAddress. Чтение пользовательского журнала и сверка подтверждения предшествуют замене. Ручная проверка, переход старой установки и проверка на Windows впереди.

План 50: ручная проверка из режима обслуживания подключена к общему запуску обновления. Проверка безопасного отказа при смене готовности прошла на Linux.

План 50: добавлен переход со штатной старой службы через новый трёхфайловый комплект. Проверены перенос INI и сборка. Смена пути службы и восстановление игры после перезагрузки требуют пилота.

План 50: карточка ПК показывает итог локальной проверки рядом с фактической версией. Новый GUI пропускает чтение старых заданий, сохраняя наблюдение версии.

План 50: при публикации сохраняется предыдущий проверенный совместимый выпуск. Два ПК с соседними выпусками одновременно начали сессии через локальную PostgreSQL.

План 50: собран локальный пилот из двух подписанных Windows x64 выпусков. Прямой запуск из штатного каталога передан Watchdog. Проверка перехода и отката на Windows остаётся открытой.

План 50: отдельное окно HubUpdater показывает фактический прогресс обновления GUI и итог отката. Release-сборка встраивает его в Watchdog. Автоматическая замена самой службы ещё открыта.
