# Verification matrix

### 2026-12-29 — TASK-105: настраиваемые уведомления слева от виджета

Проверено на Linux. Backend: `ruff check .` — чисто; `alembic heads` — одна голова `20261229_0107`; `pytest` по 10 файлам `tests/test_widget_notifications*.py` — 79 passed, 12 skipped (PostgreSQL-ветки без `GAMECLUB_TEST_POSTGRES_DSN`). Покрыты CRUD `/api/v1/widget-notifications` с правом `settings.manage` (401/403/400/404/201/200/204), strict-валидация всех полей, Unicode-длины, http/https и числовой порт QR, аудит действий с `X-Request-ID` и отказом аудита, `revision`, неизменённый PUT, конкурентные обновления, бюджет heartbeat 1 000 000 байт (граница, отказ без записи/аудита, гонка создания, неизменённый PUT до проверки), рендер PNG из кэша сохранённых ревизий и вне цикла событий, heartbeat поле 18 только для включённых в порядке `created_at, id`, отсутствие поля 17 и старого API, QR PNG/пустой PNG/кэш, невалидный legacy QR, миграция 0107 upgrade/перенос/downgrade/upgrade и все состояния `enabled` при downgrade. Frontend: 4 файла виджет-уведомлений — 39 тестов, typecheck и production build; CRUD админки, обрезка полей, 403, ошибка загрузки с повтором, клиентская и серверная валидация, блокировка всех действий и формы во время запросов, локальное обновление списка из ответа POST/PUT/DELETE без обязательного refetch, Unicode-длина текста 512/513, подтверждение удаления. Полный frontend-прогон под параллельной нагрузкой дал 3 таймаута в несвязанных `Xbox.test.tsx` и `workspacePolling.test.tsx`; изолированно они проходят. Win-client: обе сборки (`GameClub.Client.sln` Debug и `GameClub.Client.Windows.sln` Debug x64) — 0 ошибок/предупреждений; целевые `WidgetNotification*` — 26/26; ранее полный `dotnet test` — 672/673 с предсуществующим флейком `V2AccessGateTests.OfflineMinuteUpdatesDisplayedNegativeBalanceFromLocalLedger` (изолированно проходит). Покрыты выбор по аудитории, несколько уведомлений и порядок, отдельные таймеры, крестик/«Не интересно» только своего, «Интересно» отменяет автоскрытие и защищено от уже поставленного в очередь таймера, повторный вход с тем же id, восстановление сессии не показывает, lock/logout/maintenance/dispose очищают, heartbeat меняет только снимок, legacy/пустой список, маппинг поля 18, окно `ShowActivated=false`/`ShowInTaskbar=false`, QR/битый PNG, освобождение Bitmap, позиция слева без перекрытия, компактная вёрстка 80–279 DIP с читаемыми подписями. Linux-визуальный рендер (headless Skia): `output/widget-notifications-client-linux.png`, `output/widget-notifications-guest-linux.png` (акцент VIP-зоны), `output/widget-notifications-compact-linux.png` (160 DIP). Bughunter: четыре раунда (9 → 4 → 2 → 0 находок) → `APPROVED`. Не проверены: реальная PostgreSQL без DSN (миграция, advisory lock, транзакционный бюджет), нативное окно Windows, позиция/фокус/DPI/шрифты и тема зоны на Windows-ПК; Linux-тесты и headless-рендер поведение Windows не доказывают.

### 2026-12-29 — TASK-103: уведомление после входа с QR-кодом

Проверено на Linux. Backend: `ruff check .` и `ruff format --check` изменённых файлов чистые; `pytest` по `test_post_login_notification*.py` — 27 passed, 1 skipped (PostgreSQL-тест без `GAMECLUB_TEST_POSTGRES_DSN`); `alembic heads` — `20261229_0106`. Покрыты права 401/403, 400 `invalid_argument` на тело и валидацию, границы текстов 511/512/513, перевод строки и управляющие символы, URL http/https, непустой хост, лимит 1024 байт UTF-8 для новых записей, legacy-строки с длинной или невалидной ссылкой читаются и не роняют heartbeat, неизменённый PUT, конкурентные PUT, отказ аудита, `request_id` из `X-Request-ID`, heartbeat поле 17 с провайдером/без строки/без провайдера, PNG через Pillow и пустой PNG при ошибке кодирования. Frontend: targeted Vitest 25 passed, typecheck и production build; вкладка `login-notification`, загрузка/сохранение, обрезка полей, подстановка гостевого текста по умолчанию при включённой настройке, 403, ошибка валидации, блокировка формы. Win-client: сборка `GameClub.Client.sln` Debug 0 ошибок/предупреждений и `GameClub.Client.Windows.sln` Debug x64 0 ошибок/предупреждений; полный `dotnet test` — 684 + 2 passed до финальных правок; после правок целевые `PostLoginNotification*` и `AvaloniaHostSmokeTests` — 45/45. Покрыты выбор текста аккаунта/гостя, QR только аккаунту, автоскрытие 20 секунд, повторный вход, восстановление сессии не показывает, блокировка/выход/обслуживание скрывают, новый heartbeat не меняет активное уведомление, битый PNG сохраняет текст, прокрутка 100 строк, восстановленные QR/bitmap сценарии и закрытие окна с очисткой. Bughunter: три раунда (5 → 2 → 1 находка) → `APPROVED`. Скриншоты Linux-рендера: `output/post-login-notification-account-linux.png`, `output/post-login-notification-guest-linux.png`. Не проверены: реальная PostgreSQL без DSN, нативное окно Windows, позиция панели поверх виджета, читаемость QR и отсутствие перехвата фокуса на Windows; Linux-тесты и headless-рендер поведение Windows не доказывают.

### 2026-12-28 — TASK-104: перенос игровых сохранений через SMB

Проверено на Linux. Backend: `uv run --directory ./backend ruff check .` — чисто; `pytest tests/test_game_saves*.py` — 80 passed + 3 unit-теста аудита первого INSERT, 1 PostgreSQL-тест пропущен (нет `GAMECLUB_TEST_POSTGRES_DSN`); `ruff format --check .` падает только на 4 прежних посторонних файлах. Frontend: `npm --prefix ./frontend test -- src/features/settings/GameSavesSettings.test.tsx src/api/gameSaves.test.ts` — 13 passed; `npm --prefix ./frontend run build` — успешно. Win-client: `dotnet build win-client/GameClub.Client.sln --configuration Debug` — 0 ошибок/предупреждений; полный `dotnet test` — 673 + 2 passed, GameSaves-фильтр 69 passed. Покрыты: валидация настроек и путей (включая нормализацию и `\\?\`/`\\.\`), права 401/403, аудит, revision, гонка одинаковых PUT, 400 `invalid_argument` на ошибку тела, heartbeat; очистка/копирование при входе, ошибки SMB и частичного копирования, гонка входа с незавершённой выгрузкой, завершение процессов, пустая папка поверх SMB, повторы 5 с, медленное копирование с отсчётом, отмена после дедлайна, перезагрузка после успеха, pending и активный снимок после перезапуска, отмена переноса, `RestartAfterSession=false`. Bughunter: 5 раундов (11 → 9 → 4 → 2 замечания) → `APPROVED`. Не проверены: реальные Windows/SMB-шара, процессы и перезагрузка на двух ПК, путь VODKA, живой PostgreSQL и ручной пилот; Linux-тесты и сборка поведение Windows не доказывают.

### 2026-12-28 — TASK-89: ACL Desktop — самовосстановление при применении

Проверено на Linux: `dotnet test win-client/tests/GameClub.Client.Tests.csproj
-p:Platform=x64` — 604/604 (в первом прогоне один раз упал несвязанный
флак `V2AccessGateTests.OfflineMinuteUpdatesDisplayedNegativeBalanceFromLocalLedger`;
в изоляции и при повторном прогоне прошёл), фильтр `WindowsDesktopAcl` —
33/33; `dotnet build win-client/GameClub.Client.Windows.sln -c Release
--no-restore -p:Platform=x64` — 0 ошибок/предупреждений (GUI + Watchdog);
`git diff --check` чисто. Покрыто чистыми тестами: apply/restore-матрица
(Original/Restricted/чужой writable → перезахват/чужой read-only → отказ),
идемпотентность и сохранение чужих ACE/Deny при перезахвате, capture
(общий read-only пропускается, личный/совпадающий путь → `acl_changed`),
условные ACE со скобками в строковом литерале, человекочитаемый текст
`acl_changed` при безопасном коде в логах. Tester добавил регрессии,
Bughunter — 5 раундов замечаний (неполное состояние, гонка повторного чтения
ACL, неполное перечисление, ленивый токен, дублирование записей, смена
пользователя/junction, публикация файла состояния, условные ACE) → `APPROVED`.

Не проверены: нативная Windows-проверка нового ПК VIP-зоны (реальные NTFS ACL,
WTS-токен, impersonation, junction/смена пользователя, внешняя смена ACL во
время сохранения, повторный apply через Watchdog, Event Log `HubShell.Watchdog`
без `reason=acl_changed` и показ подсказки в GUI). Linux-тесты и сборка
поведение ACL и службы на Windows не доказывают.

### 2026-12-28 — TASK-101: восстановление V2 ledger после завершённой сессии

Проверено на Linux: `uv run --directory ./backend pytest
tests/test_v2_offline_login.py -q` — 26 passed, Ruff check изменённого файла;
`dotnet build win-client/GameClub.Client.sln --configuration Debug --no-restore`
— 0 ошибок/предупреждений; targeted `V2RecoveryConflictTests` — 11/11; полный
`dotnet test` — 597 + 2 passed; `git diff --check`. Тесты покрывают operator
`interrupt` и отсутствующий `session_id` → точный конфликт, `ACTIVE` без lease →
reconciliation detail без токена, старый/иной detail → ledger остаётся Active и
`StopSession` не вызывается, холодный рестарт без портального JWT → Stopped →
успешный Login без удаления файла. Bughunter: 3 раунда замечаний → `APPROVED`.
Не проверены: native Windows и живой рестарт, смешанные версии backend/клиента;
в одном промежуточном полном прогоне интермиттентно падал существующий
`V2AccessGateTests.OfflineMinuteUpdatesDisplayedNegativeBalanceFromLocalLedger`
(гонка dispose/countdown в `MainViewModel.cs:1117`, вне изменений задачи).

### 2026-12-27 — TASK-100: live-развёртывание при активных сессиях

Подготовлен и реализован выключенный по умолчанию live-путь: подписанная
совместимость пары бандлов (`ciVerified`, `steamGuestSchema`, schema 1/старый
schema 2 читаются обычной доставкой), `compose.live.yml` с HAProxy,
двумя слотами и отдельными Steam Guest init/worker, `prepare_live`/
`finalize_prepared_live`/`update_live` с фазами, drain, откатом, проверкой
маршрутов/образов/эффективной конфигурации/сессий/Kafka consumer groups и
повтором после сбоя runner/Dockhand; CLI `--prepare-live`/`--live`,
`sync-client-release --live-state`, ротация gRPC-каналов
(`GAMECLUB_GRPC_MAX_CONNECTION_AGE_MS`). Обновлены `DOCKER.md`,
`plans/50-cicd-client-updates/LIVE-DEPLOY.md` и три `PRODUCT-CONTRACT.md`.

Проверено на Linux: `test-server-deployment.py` — 93 OK,
`test-deploy-release.py` — 59 OK, `test-sync-client-release.py` — 20 OK,
`test-server-compatibility.py` — 11 OK, `test-client-release.py` — 15 OK,
`test-requested-deployment.py` — 4 OK, `test_grpc_channel_rotation.py` — 8 OK,
`python3 scripts/check-compose.py` и `git diff --check` прошли. Tester добавил
независимые регрессии; Bughunter — 26 итераций, финальный `APPROVED` для
выключенного live (остаточные P2/P3 условия включения перечислены в
`LIVE-DEPLOY.md`). Не проверены: реальные HAProxy/PostgreSQL/Kafka, включённый
`HUBSHELL_LIVE_DEPLOY`, контрольное V2-событие end-to-end, сборка Steam Guest
(`dotnet` отсутствует), Windows-канал N−1, наблюдаемость live-слотов; live до
стендовой приёмки не включать.

### 2026-12-27 — TASK-95: свои процессы в заданиях

Проверено на Linux: backend targeted pytest — 177 passed/1 skipped (PostgreSQL
без `GAMECLUB_TEST_POSTGRES_DSN`), Tester-регрессии — 51/51; frontend Vitest —
34/34, typecheck и production build; win-client scoped dotnet test — 40/40,
`GameClub.Client.sln` Debug и `GameClub.Client.Windows.csproj` Debug x64 — 0
warnings/errors; Ruff check/format изменённых файлов, `alembic heads` — одна голова
`20261227_0104`; `git diff --check` чисто. BugHunter: два раунда замечаний
(5 + 3), все исправлены и покрыты регрессиями. Не проверены: реальный
PostgreSQL и применение миграций `0103`/`0104`, живой браузер/backend, native
Windows host, живой Kafka; финальный повторный вердикт BugHunter после второго
раунда не запрашивался по решению пользователя.

### 2026-12-26/27 — Bot API через edge-nginx и webhook MAX (TASK-93/BUN-8)

`backend-http` доверяет `X-Forwarded-Proto` от встроенного frontend-nginx и
адреса хоста `HUBSHELL_BIND_HOST`, на котором работает `edge-nginx`:
`--forwarded-allow-ips 172.30.251.2,${HUBSHELL_BIND_HOST:-127.0.0.1}`; `'*'`
не используется, LAN-клиенты с других адресов не доверяются. Обновлены
`compose.deploy.yml`, `scripts/check-compose.py`, `DOCKER.md`, `API.md`.
Проверки на Linux: `python3 scripts/check-compose.py` — passed,
`git diff --check` — passed.

Постоянный конфиг `edge-nginx` (`/mnt/POOL/edge-nginx/conf.d/bunkerarena.conf`)
получил `location = /webhook` → `http://127.0.0.1:8200` с `client_max_body_size
128k` и пробросом `Host`/`X-Real-IP`/`X-Forwarded-For`/`X-Forwarded-Proto`;
`nginx -t` и reload/restart прошли. Снаружи без секрета и с неверным секретом
`POST https://api.bunkerarena.ru/webhook` → 401, с верным секретом и тестовым
`{"update_type":"noop_probe"}` → 200; `/health/live` → 200, `/api/bot/v1/occupancy`
без Bearer → 401. Подписка MAX одна: `https://api.bunkerarena.ru/webhook`,
события `bot_started`, `message_created`, `message_callback`. Секрет
вебхука синхронизирован с подпиской MAX; тестовый апдейт с текущим секретом
→ 200, без/с неверным секретом → 401.

Выложен релиз `commit-582d15a7f14a73196f373302d105bb1c369b3c3b` (CD deployment
`8876531981`, `success`, `Server ready; client release assigned`). При первом
деплое выявилось, что CD берёт env только из `/mnt/POOL/hubshell/cd-private/stack.env`
(там не было `GAMECLUB_BOT_*`, а occupancy-токен должен иметь формат
`hsbot_<43>`); ключи восстановлены, валидный occupancy-токен синхронизирован с
ботом, правило отражено в `CLIENT-UPDATE-RUNBOOK.md` (commit `582d15a`).
Повторная заявка на тот же `commit-<SHA>` пропускает server stage — для
env-only изменения нужен новый релиз. После выкладки проверено: `GET
https://api.bunkerarena.ru/api/bot/v1/events` с реальным `X-Bot-Token` → 200;
прямой `http://192.168.0.21:8100/api/bot/v1/events` с тем же токеном без
`X-Forwarded-Proto` → 403 (`HTTPS required`); dummy `X-Bot-Token` → 401;
`POST https://api.bunkerarena.ru/webhook` без секрета → 401; `/api/bot/v1/occupancy`
с токеном бота → 200; `backend-http`/`frontend` healthy с
`--forwarded-allow-ips 172.30.251.2,192.168.0.21`, все шесть `GAMECLUB_BOT_*`
непустые; в логах `bunker_bots-max-1` нет новых 401/403/502.
`bot.bunkerarena.ru/bot-login` → 502, потому что профиль `login` не запущен
(не затрагивалось).

### 2026-12-27 — TASK-97: виджет Win+D и компактный HUD

Win-client: в `WindowsClientWindowAdapter` собственный window proc блокирует
`SC_MINIMIZE` и offscreen/нулевую геометрию `WM_WINDOWPOSCHANGING` только в
User; 250-мс проверка восстанавливает видимость неактивирующе
(`SW_SHOWNOACTIVATE`, `SWP_NOACTIVATE`, `HWND_BOTTOM`) без `Show()/Activate()`
и сброса `WindowState`, сохраняя компактный HUD (`68×280`) и полный виджет
(`390×1000`). Offscreen определяется пересечением прямоугольника окна со всеми
экранами (`Screens.All`); при нулевой геометрии текущий логический размер с
учётом масштаба важнее сохранённого, при недоступном экране (`NaN`) берётся
сохранённый физический размер. `MainWindow.OnClosing` отменяет закрытие без
сворачивания (Alt+F4 не меняет состояние). Меню трея использует скрытое
owner-окно без активации виджета; при ошибке создания owner-окна
`TrackPopupMenu` не вызывается. Locked/Maintenance и keyboard hook не
изменены. Обновлены `win-client/PRODUCT-CONTRACT.md`, `win-client/PLAN.md` и
`win-client/README.md`.

Проверки на Linux: `dotnet build win-client/GameClub.Client.sln --configuration
Debug` — exit 0, 0 warnings/errors; `dotnet build
win-client/src/GameClub.Client.Windows/GameClub.Client.Windows.csproj -c Debug
-p:Platform=x64` — exit 0, 0 warnings/errors; `dotnet test ... --no-build
--filter "FullyQualifiedName~WindowsWidgetVisibility|FullyQualifiedName~AvaloniaHostSmoke"`
— 65 passed; BugHunter независимо на актуальной x64 Debug DLL — 66/66 (включая
`WindowsWidgetClosingTesterTests`); `git diff --check` чист; `graphify update .`
выполнен. Tester добавил независимые регрессии (`WindowsWidgetVisibilityTesterTests.cs`)
на флаги WINDOWPOS, offscreen-геометрию, восстановление нулевого размера,
приоритет текущего логического размера и недоступный масштаб. BugHunter: 5
раундов замечаний (3+2+2+1+1) → `APPROVED`. Не проверены native Windows:
Win+D/Win+M/Show Desktop в обоих размерах, z-order и отсутствие активации,
меню трея/фокус, «Развернуть» и DPI/мультимониторы.

### 2026-12-23 — live-прогресс заданий и наград (доработка TASK-80/81/84)

Согласовано с пользователем: прогресс в `GET /api/v1/clients/{id}/loyalty` и
`OfflinePortalSnapshot.tasks` включает подтверждённые live-факты активной
сессии по всем условиям (включая `spend`); награды, `awarded_count` и
подтверждённые суммы выдаются только по `COMPLETED`-фактам; повторяемый
pending показывает `threshold`, после выдачи — остаток; UI обновляется без
перелогина/переоткрытия. Обновлены планы 52/52-loyalty-tasks и продуктовые
контракты backend/frontend/win-client.

Backend: отображаемый прогресс и `games` учитывают активную сессию
(`game_time` — подтверждённые интервалы, `total_time` — `[started_at, now]` с
обрезкой сроком, `visits`/`streak` — дата старта `Europe/Moscow`, `spend` —
все оплаченные списания); цель выдачи наград остаётся только по
`COMPLETED`-сессиям; `v2_offline_snapshot_for_device` по-прежнему без заданий.
`total_time`/`visits`/`streak` читают активные и завершённые сессии одним
снимком, поэтому переход `ACTIVE → COMPLETED` не теряет вклад сессии.
Проверки: `uv run --directory ./backend pytest tests/test_loyalty_live_progress_tester.py
tests/test_loyalty.py tests/test_loyalty_acceptance.py tests/test_loyalty_task85.py
tests/test_loyalty_portal_tasks.py tests/test_v2_portal_tasks.py -q` — 92
passed, 1 skipped (PostgreSQL без `GAMECLUB_TEST_POSTGRES_DSN`); `ruff check .` —
чисто; `ruff format` изменённых файлов; `git diff --check` чисто.

Frontend: `ClientLoyalty` опрашивает карточку раз в 5 с от старта запроса при
видимой вкладке, останавливается на скрытой и обновляется по
`visibilitychange` (при активном запросе откладывает один немедленный запрос
после завершения), игнорирует устаревшие ответы/смену `clientId`, сериализует
запросы через общий `pendingRef`, при фоновой ошибке сохраняет данные и
показывает ошибку/повтор, при успехе вызывает `onLoaded`. Проверки:
`ClientLoyaltyLivePolling.test.tsx`, `ClientLoyalty.test.tsx`,
`ClientsScreen.test.tsx` — 3 файла, 27 passed; typecheck, production build,
`git diff --check`; `graphify update .` выполнен.

Win-client: production-код не менялся — `RunHeartbeatLoopAsync` обновляет
portal snapshot каждые 5 с, `SetPortalSnapshot` публикует `PortalTaskRows`.
Добавлен регрессионный тест `RefreshPortalAsyncUpdatesLiveProgressAndAwardWithoutLocalAccrual`
в `win-client/tests/PortalTaskDisplayTests.cs`; `dotnet test ... --filter
PortalTaskDisplayTests` — 16/16; `dotnet build win-client/GameClub.Client.sln
-p:Platform=x64` — 0 предупреждений/ошибок; `git diff --check` чисто. Награды за
завершённую сессию появляются при следующем чтении (новый вход/возобновление),
т.к. после `COMPLETED` access-gate блокируется и опрос останавливается.

Tester: независимые backend-сценарии в `backend/tests/test_loyalty_live_progress_tester.py`
(включая переход `ACTIVE → COMPLETED` в карточке и портале) и frontend-регрессии
в `frontend/src/features/clients/ClientLoyaltyLivePolling.test.tsx`; повторные
проверки подтвердили 92 passed / 1 skipped и 27 frontend тестов. BugHunter:
3 раунда (`CHANGES_REQUIRED`: гонка перехода `ACTIVE → COMPLETED`, параллельные
запросы при смене клиента, пропуск обновления при возврате видимости; затем
`CHANGES_REQUIRED`: дрейф частоты опроса; все исправлены и покрыты
регрессиями) → `APPROVED`. Не проверены: PostgreSQL-адаптеры с
`GAMECLUB_TEST_POSTGRES_DSN` и миграции, живой браузер, живой портал/деплой,
native Windows-приёмка (процессы, сворачивание, DPAPI).

### 2026-12-22 — проверка polling карты и гонки обновлений (TASK-86)

Frontend: развёрнутая сборка `3cac854` содержит исправление TASK-69
(`7a2ad0a`: `setInterval(...,5e3)` для карты, `setInterval(...,3e4)` для полного
обновления, `visibilitychange`); причиной 60 запросов/5 мин на справочники
оказалась старая открытая вкладка `192.168.0.47` со старым бандлом
(`index-BPkBWqLV.js` с 20.12 19:57; после выкладки 21.12 09:15 от IP нет
запросов `/` и новых ассетов по Loki). В `workspaceSlice.ts` введены ревизии
map-запросов: ранний map/full ответ применяет `workstations`/`reservations`,
если более новый снимок ещё не применён; ранний full при перекрытии двух полных
refresh обновляет карту/брони, но не справочники/`loading`/`error`/
`lastUpdatedAt`; rejected позднего запроса не стирает применённую карту;
`clearWorkspace` сбрасывает ревизии и идентификаторы. В
`workspacePolling.test.tsx` добавлены регрессии: повторные hide/show не
размножают таймеры, ≤10 плановых полных обновлений за 5 минут, map/full,
full/map, full/full, rejected и `clearWorkspace`.

Проверки: `npm --prefix ./frontend test -- src/features/workspace/workspacePolling.test.tsx src/features/workspace/workspaceSlice.test.ts` — 2 файла, 16 tests passed; `npm --prefix ./frontend run typecheck` — passed; `npm --prefix ./frontend run build` — passed; `git diff --check` — чисто. `Tester` подтвердил покрытие приёмки; `Bughunter` — `APPROVED` после трёх раундов (гонка map/full, гонка full/full, усиление тестов). На момент исходной проверки не проверялись: замер Prometheus/Network после выкладки новой сборки и жёсткой перезагрузки вкладки на `192.168.0.47`; `graphify update .` не выполнен — бинарник недоступен в PATH.

Проверка на production (23.12.2026): развёрнут frontend revision `4e7abdf`
(сборка 08:26 UTC, включает `f09b0e5` и `7a2ad0a`); вкладка `192.168.0.47`
перезагружена в 09:20 UTC, в бандле `index-EG5yAYId.js` есть
`mapRequestSequence`/`refreshRequestId`. 23.12 18:51–19:01 UTC по access-логам
nginx полный `refreshWorkspace` идёт ровно раз в 30 с (20 событий за 10 минут,
10 плановых за 5 минут), карта и брони — раз в 5 с. Prometheus 5/15 минут:
полные справочники — 0,0386 запроса/с (11,6 за 5 минут; до — 0,20/с, 60 за
5 минут), `list_workstations`/`list_reservations` — 0,242/с.

### 2026-12-22 — нагрузка polling пересадки и гостевого доступа (TASK-87)

Backend: добавлен `DeviceWorkstation` и `WorkstationService.get_device_workstation`
без загрузки группы/темы; `V2TransferPreparationService` и
`V2GuestAccessService.redeem/stop` переведены на узкое чтение. Пустые
`GetPendingTransfer`/`RedeemGuestAccess` больше не читают `workstation_groups`
(остаются необходимые `workstations` и reservations/grants), проверка устройства,
архива и прав сохранена; частоты опросов и Heartbeat не менялись, клиент не
менялся. Tester добавил проверки суммарных чтений места (in-memory и PostgreSQL),
архивного устройства в гостевом `redeem`, необходимых чтений гранта и повторного
`stop`. `uv run --directory ./backend pytest tests/test_v2_guest_access.py
tests/test_v2_transfer_targets.py tests/test_session_admission_postgres.py -q` без
DSN — 6 passed, 26 skipped; с реальным PostgreSQL 16 (временная БД
`gameclub_task87`, `alembic upgrade head`) — 32 passed. Ruff check . и
`git diff --check` чистые; изменённые тесты отформатированы (`ruff format --check`
по ним чист), полный `ruff format --check .` указывает 5 предсуществующих файлов
(включая несвязанный с TASK-87 хунк `ports.py`). `Bughunter` — `APPROVED`
(повторный независимый обзор после доработок Tester). На момент исходной проверки не проверялись: 15-минутный
замер SQL/p95 после деплоя (до — из замера TASK-87 за 3 минуты), native Windows
(объёмом не требуется). `graphify update` не выполнялся: бинарник недоступен в
PATH.

Проверка на production (23.12.2026): backend revision `4e7abdf` (образ 08:26 UTC)
содержит `get_device_workstation` во всех методах пересадки и гостевого доступа.
Prometheus за 15 минут (18:52 UTC, 8 ПК онлайн): `GetPendingTransfer` — 7,00/с,
p95 9,78 мс (до 8/с, 17,8 мс); `RedeemGuestAccess` — 1,40/с, p95 17,12 мс
(до 1,6/с, 21,9 мс); `GetHealth` — 1,60/с, `Heartbeat` — 0,801/с (частоты не
менялись). PostgreSQL `pg_stat_user_tables` за 15 с: `workstation_groups`
seq_scan ~1,6/с против ~10,4/с до; `pg_stat_statements` в production не включён
(`shared_preload_libraries` пуст), per-method SQL-замер без рестарта PostgreSQL
невозможен.

### 2026-12-22 — правила акций и источники прогресса (TASK-85)

Согласованы и внесены в `plans/52-loyalty-tasks/PLAN.md` и
`backend/PRODUCT-CONTRACT.md`: срок `[starts_at, ends_at)` UTC с обрезкой
пересекающих сессий/интервалов; локальные даты `Europe/Moscow` для
визитов/серий; повторяемые серии по непрерывным сериям; источники и
доступность по плану 49 (`game_time` только по интервалам `COMPLETED`-сессий,
списания во время активной сессии ждут её завершения, долг — по `paid_cents`
ретроспективно, возвраты описаны для будущего механизма); поздние события и
выдача при `active=true`; изменение/остановка с сохранением истории и
монотонных номеров; совместимость акций; суммарный лимит 100 новых наград за
оценку; права (`settings.manage`/`clients.manage`) и бессрочное хранение без
автоочистки. Атомарная выдача (`issue_reward_if_active`, проверка активности
под блокировкой акции, бонусная операция и строка награды со снимком названия
в одной транзакции; в памяти — под `_mutation_lock`).

Backend: `uv run --directory ./backend pytest tests/test_loyalty.py
tests/test_loyalty_acceptance.py tests/test_loyalty_portal_tasks.py
tests/test_loyalty_task85.py -q` — 76 passed, 1 skipped (PostgreSQL без
`GAMECLUB_TEST_POSTGRES_DSN`); `test_loyalty_task85.py` — 22 passed; Ruff
check/format по изменённым файлам — чисто; `git diff --check` чисто;
`graphify update .` выполнен.

Bughunter: `CHANGES_REQUIRED` (3 находки: начисление после остановки акции
из-за гонки снимка, подмена названия при восстановлении после сбоя, визит при
нулевой завершённой сессии на нижней границе срока) → исправления
`issue_reward_if_active`/атомарной записи награды/выборки сессий и регрессии
Tester → все 3 подтверждены Tester (22 теста); свежий прогон Bughunter после
исправлений не запрашивался пользователем. Не проверены: PostgreSQL-адаптеры
и транзакционный rollback без `GAMECLUB_TEST_POSTGRES_DSN`/живой БД; механизм
возвратов продаж отсутствует (правило зафиксировано на будущее).

### 2026-12-22 — прогресс и выдача наград лояльности (TASK-82)

Backend: `uv run --directory ./backend pytest tests/test_loyalty.py
tests/test_loyalty_acceptance.py tests/test_v2_portal_tasks.py
tests/test_loyalty_portal_tasks.py -q` — 54 passed, 1 skipped (PostgreSQL-тест
без `GAMECLUB_TEST_POSTGRES_DSN`); `ruff check .` — чисто (форматирование —
только 5 чужих предсуществующих файлов); `alembic heads` — одна голова
`20261223_0101`; `git diff --check` чисто; `graphify update .` выполнен.

Покрыто тестами: границы CS2 19:59:59/20:00:00/45:00; `total_time` без
суммирования параллельных игр при `games` по каждой игре; UTC-визиты и серия с
пропуском дня; `spend` после скидок без бонусной части/пополнений/двойного
учёта пакета и с погашением долга; уникальность награды на
`(client_id, promotion_id, achievement_number)`, журнал с ключом/причиной,
восстановление после сбоя, гонка чтений, проброс чужих конфликтов (включая
`Different storage limit constraint`), типизированное переполнение кошелька,
неизменность кешбэка; общий лимит 100 новых наград за чтение по всем акциям с
добором на следующих чтениях; заполнение `ClientPortalSnapshot.tasks`
(active+current, порядок, шаблоны, остаток/кап, выданные суммы, актуальные
профиль/кошелёк первого снимка) и пустые задачи в `v2_offline_snapshot_for_device`.

Bughunter: `CHANGES_REQUIRED` (3 находки: старый баланс/кошелёк в первом снимке
портала, подавление конфликта по подстроке `storage limit`, неограниченное число
выдач за чтение) → исправления и регрессии Tester → повторный `CHANGES_REQUIRED`
(лимит на акцию вместо общего лимита чтения) → исправление и регрессии Tester →
`APPROVED`. Не проверены: PostgreSQL-адаптер и применение миграции `20261223_0101`
на реальной БД, живой портал/браузер, нативная Windows-приёмка; правила
`TASK-85` (часовой пояс визитов остаётся UTC) открыты.

### 2026-12-22 — акции и прогресс клиента (TASK-81)

Backend: `uv run --directory ./backend pytest tests/test_loyalty.py
tests/test_loyalty_acceptance.py tests/test_bonus_http.py -q` — 46 passed,
1 skipped (PostgreSQL-тест без `GAMECLUB_TEST_POSTGRES_DSN`); Ruff check/format
по затронутым файлам; `alembic heads` — одна голова `20261222_0101`.

Frontend: целевые vitest (`LoyaltyPromotionsSettings.test.tsx`,
`ClientLoyalty.test.tsx`, `ClientsScreen.test.tsx`) — 19 passed; typecheck и
production build; `git diff --check` чисто.

Tester: проверил приёмку CS2-примера (45 ч/20 ч → 2×100, остаток 5 ч,
повторное чтение идемпотентно), условия `total_time`/`visits`/`streak`/`spend`,
границы порога и срока, неактивные акции, права 401/403, 404, 400/422, аудит,
пустые состояния; затем независимо перепроверил исправления всех раундов
Bughunter (включая гонку правки суммы и выдачи). BugHunter: три раунда
`CHANGES_REQUIRED` (7, 3 и 1 находка), все исправлены; свежий вердикт после
последнего исправления не запрашивался по решению пользователя. Не проверены:
PostgreSQL-адаптер и миграция на реальной БД, ручной браузер и Windows;
сквозная приёмка с фактами TASK-83 не подключена (TASK-83 хранит свои
интервалы, `record_game_interval` лояльности пока без потребителя).

### 2026-12-22 — интервалы запуска игр и отчёт клуба/клиента (TASK-83/84/79)

Backend: `uv run --directory ./backend pytest tests/test_game_launch_intervals.py
tests/test_game_launch_intervals_api.py tests/test_game_launch_intervals_postgres.py
tests/test_v2_event_contract.py tests/test_v2_generated_imports.py
tests/test_analytics_v2_api.py tests/test_sales_analytics.py -q` — 68 passed,
2 skipped (PostgreSQL без `GAMECLUB_TEST_POSTGRES_DSN`); Ruff check/format по
изменённым файлам; `alembic heads` — `20261222_0101 (head)`.

Frontend: `typecheck`, 27 тестов (`GamesAnalytics.test.tsx`,
`ClientsScreen.test.tsx`, `analytics.test.ts`), production build.

Win-client: `dotnet test win-client/tests/GameClub.Client.Tests.csproj -c Release
-p:Platform=x64` с внешним исключением чужого `PortalTaskDisplayTests.cs`
(`CustomBeforeMicrosoftCommonTargets=.../exclude-portal.targets`) — 497 passed;
scoped `V2GameLaunchTracker` — 17 passed; сборка
`GameClub.Client.Windows.csproj` Release x64 без предупреждений/ошибок.

BugHunter: `CHANGES_REQUIRED` три раза (8, 4 и 2 находки), все исправлены и
проверены Tester; по решению пользователя финальный свежий прогон после
последних двух исправлений не запускался. Не проверены PostgreSQL с реальным
DSN/миграциями, живой Kafka/Compose, ручной браузер, нативный Windows.

### 2026-12-22 — задания и награды в Windows-клиенте (TASK-80)

Добавлен read-only `OfflinePortalSnapshot.tasks = 18` (`OfflinePortalTask`):
`id`, `title`, `condition_summary`, `progress_unit`, `progress_value`,
`threshold_value`, `repeatable`, `deadline_at`, `reward_bonus_cents`,
`awarded_bonus_cents`, `award_count`. Backend `ClientPortalSnapshot.tasks` и
`to_v2_portal_snapshot_proto` переносят список (заполнение — TASK-82), ответ
старого сервера без поля читается как пустой список. C# DTO/маппер и
`MainViewModel` показывают задания, условия, срок, подтверждённый
прогресс/остаток повторяемого порога и выданные бонусы в карточке «Задания».
Блок скрыт для гостя, пустого списка и сброса пароля; без связи и до свежего
snapshot помечается устаревшим; при смене клиента прежние данные не
переносятся; локального расчёта начисления и изменений кошелька/ledger нет.
Запоздалые V2 Refresh/Resume/активация пакета и V2-выход защищены проверкой
поколения/сессии и владельца снимка. Обновлены `plans/52-loyalty-tasks/PLAN.md`,
`plans/README.md`, `win-client/PRODUCT-CONTRACT.md`, `backend/PRODUCT-CONTRACT.md`.

Проверено на Linux:
- `uv run --directory ./backend python scripts/generate_proto.py`;
  `uv run --directory ./backend pytest tests/test_v2_portal_tasks.py
  tests/test_v2_offline_login.py tests/test_v2_generated_imports.py -q` —
  34 passed, 0 skipped; Ruff check/format новых файлов — чисто.
- `dotnet build win-client/GameClub.Client.sln --configuration Debug` —
  0 предупреждений/ошибок. `dotnet test win-client/tests/GameClub.Client.Tests.csproj
  -p:Platform=x64 --filter "FullyQualifiedName~PortalTaskDisplayTests"` —
  15 passed, 0 failed. Полный `dotnet test` — 508 passed, 0 failed, 0 skipped.
- `git diff --check` — чисто.
- Bughunter: три раунда `CHANGES_REQUIRED` (гонки позднего Refresh/Resume/
  активации, stale-защёлка, ложный stale при ошибке ledger, сужение
  `award_count`, поздний Resume/выход) — все замечания исправлены и покрыты
  тестами. Финальный `APPROVED` не запрошен по решению пользователя.

Не проверено: реальное заполнение заданий сервером и выдача бонусов
(`TASK-82`), учёт запусков игр (`TASK-84`), native Windows UI/Avalonia-рендер
карточки и живой сквозной сценарий на целевом ПК. Отдельный прямой тест
C#-маппера `V2PortalSnapshotMapper` не добавлен: покрыты backend-маппинг и
поведение ViewModel/транспорта.

### 2026-12-21 — без `*_created` и панели FastStream/Kafka (TASK-76)

В `compose.local.yml` и `compose.deploy.yml` добавлено
`PROMETHEUS_DISABLE_CREATED_SERIES: "true"` в `x-backend-environment`; в
`observability.py` — вызов `disable_created_metrics()` до создания метрик. В
`deploy/observability/grafana/dashboards/v2-platform.json` исправлено перекрытие
панелей id 10/11 и добавлены панели FastStream/Kafka id 12–15 (published rate,
received/processed rate, ошибки, p95 задержки публикации) на основе
`faststream_*_total`/`_bucket` без абсолютных counter'ов и `*_created`.
`scripts/check-compose.py` проверяет переменную для `v2-server-outbox`,
`v2-client-facts`, `v2-confirmed-analytics`, `backend-http`, `backend-grpc`.

Проверено на Linux: `uv run --directory ./backend pytest tests/test_observability.py -q`
— 10 passed (включая регрессии на отсутствие `*_created`, семейства/`rate`/p95 и
сетку дашборда); Ruff check/format; `python3 scripts/check-compose.py`; валидный
JSON дашборда. BugHunter: первично `CHANGES_REQUIRED` к тестам, после ужесточения
— `APPROVED`.

Не проверено: живой scrape `/metrics` на 9108–9111, отсутствие исторических
`faststream_*_created` в Prometheus и отображение панелей в Grafana после
перезапуска — нужен стенд. Исторические серии не чистились; метрики брокера
Kafka (exporter, lag, диск) вне задачи.

### 2026-12-21 — Kafka UI в Compose (TASK-75)

В `compose.local.yml` и `compose.deploy.yml` добавлен сервис `kafka-ui`
(`ghcr.io/kafbat/kafka-ui:v1.5.1`) с кластером `kafka:9092` в read-only режиме
(`KAFKA_CLUSTERS_0_READONLY=true`, без `DYNAMIC_CONFIG_ENABLED`), healthcheck на
`/actuator/health` через `wget`, `depends_on kafka: service_healthy` и
`restart: unless-stopped`. Порт публикуется только на bind-host: локально
`127.0.0.1:${GAMECLUB_KAFKA_UI_PORT:-3301}:8080`, в deploy
`${HUBSHELL_BIND_HOST:-127.0.0.1}:3301:8080`. `scripts/check-compose.py`
проверяет образ, env, read-only, отсутствие `DYNAMIC_CONFIG_ENABLED`,
`depends_on`, точный массив healthcheck, `restart`, порты и переопределение
`GAMECLUB_KAFKA_UI_PORT`. Обновлены `.env.example`, `DOCKER.md` и
`plans/50-cicd-client-updates/DEPLOYMENT.md`; описан SSH-туннель с удалённой
целью на фактический bind-host и ограничение, что UI не заменяет метрики/алерты.
Фактические consumer groups: `client_session_facts` и `confirmed_analytics`;
`v2-server-outbox` — producer без consumer group.

Проверено на Linux: `docker compose config --quiet` для обоих файлов (с
тестовыми env), рендер `docker compose config --format json` (поля `kafka-ui`,
паритет local/deploy, переопределения портов), `python3 scripts/check-compose.py`
(включая мутационную проверку healthcheck на временной копии) и `git diff --check`.

Проверено на сервере (`Production`, TrueNAS) после синхронизации git stack
`hubshell` до `main` (`3cac854`) и полного deploy: контейнер
`hubshell-kafka-ui-1` запущен и healthy, образ `ghcr.io/kafbat/kafka-ui:v1.5.1`,
порт `192.168.0.21:3301->8080`; `/actuator/health` — `UP`, кластер `hubshell`
`ONLINE` с `readOnly=true`; видны топики `v2.client-events`,
`v2.server-events`, `v2.confirmed-domain-events`, `v2.failed-events` и группы
`client_session_facts` и `confirmed_analytics` (`STABLE`, lag 0). Read-only API
отклоняет создание топика, публикацию сообщения и удаление топика — HTTP 405,
`code=4003`, `This cluster is in read-only mode.`

Примечание: приложение было обновлено app-only CD раньше, поэтому новый сервис
не появился до полного применения стека через Dockhand; app-only CD по-прежнему
обновляет только сервисы образов релиза.

### 2026-12-21 — порог входа при применении ограничений Windows (TASK-73)

`WindowsRestrictionsCoordinator.EntryBlock` больше не держит вход на всё время
применения ACL/политик: мягкое ожидание (первичная инициализация, несовпадение
версии, ретраи ACL/реестра, восстановление раскладки, refresh) блокирует вход не
дольше 30 секунд по монотонному времени. После порога вход/регистрация/гостевой
доступ разрешаются, а координатор продолжает этапы в фоне с прежним ограниченным
backoff `1/2/4/8/30s` и без ложного успеха: `Applied` обновляется только после
успеха всех этапов. Жёсткие блокировки (`LiftActive`, `NeedsRestoreReport`,
незавершённая очистка Chrome-профиля предыдущего игрока/обслуживания) сохраняются
независимо от 30-секундного порога. Независимые этапы выполняются в фиксированном
порядке (ACL → политики реестра → Chrome cleanup/layout → refresh), и ошибка
одного этапа не отменяет остальные; ошибка `Save`/защищённого состояния прерывает
проход. Уникальность логов `windows-restrictions` учитывает `setting`; новых полей
и исходов нет, Alloy не менялся. Логика вынесена в pure-файл
`WindowsRestrictionsEntryPolicy.cs`; обновлены `win-client/PRODUCT-CONTRACT.md`,
`plans/22-windows-lockdown/CLIENT-RESTRICTIONS.md` и `ACL-RECOVERY-DIAGNOSTICS.md`.

Проверено на Linux: полный `dotnet test win-client/tests/GameClub.Client.Tests.csproj
-p:Platform=x64` — 480 passed, 0 failed, 0 skipped; сборка
`win-client/GameClub.Client.Windows.sln --configuration Release -p:Platform=x64` —
0 предупреждений/0 ошибок; `git diff --check` чистый. Из-за переполненного `/tmp`
прогоны выполнены с `TMPDIR/TMP/TEMP` в отдельном каталоге, `DOTNET_CLI_HOME` и
`-m:1 -nodeReuse:false -p:UseSharedCompilation=false`.

Не проверено: связка `WindowsRestrictionsCoordinator`/`WindowsClientHost` с
реальным Windows-циклом ACL/реестра/Chrome и ручной сценарий на целевом ПК;
Linux-тесты подтверждают только pure-политику порога, `MainViewModel` и трекер
отказов. Реальные логи PC9/VIP3 и поведение службы Watchdog остаются открытыми.

### 2026-12-21 — временные окна Xbox-тарифов и сессий (TASK-72)

Xbox-тариф с `time_restricted` использует ежедневные `sale_window`/`usage_window`
и `window_timezone` с той же валидацией, что у ПК; правила Xbox (гость,
оператор, block, положительная цена) сохранены. Продажа проверяет `sale_window`
и `usage_window`; вне окна возвращается 409. Если оплаченный срок выходит за
ближайшее закрытие `usage_window`, `expires_at` сессии ограничивается закрытием,
сессия завершается в момент закрытия, остаток сгорает (как у пакетов ПК).
`available-tariffs` получил опциональные `equipment_type`/`sale_channel` для
серверной фильтрации Xbox-тарифов по окну продажи; прежнее default-поведение ПК
сохранено. Frontend показывает окна в форме Xbox-тарифа, отправляет их в API и
получает Xbox-тарифы для продажи с сервера с учётом окна. Обновлены
`backend/PRODUCT-CONTRACT.md`, `frontend/PRODUCT-CONTRACT.md`, планы 48 и 03.

Проверено на Linux:
- backend targeted: `test_xbox_places.py`, `test_modules_catalog_billing.py`,
  `test_api_catalog.py` — 24 passed, 16 skipped (PostgreSQL-кейсы без
  `GAMECLUB_TEST_POSTGRES_DSN`, плюс memory skip финансового журнала); полный
  ранее прогнанный набор разработчика — 66 passed, 16 skipped.
- Ruff check/format изменённых backend-файлов и тестов — чисто;
  `git diff --check` — чисто.
- frontend targeted: `Xbox.test.tsx`, `SaleWorkspace.test.tsx`,
  `api/client.test.ts` — 49 passed; typecheck и production build успешны;
  `git diff --check` — чисто.

Не проверено: PostgreSQL-ветка (`GAMECLUB_TEST_POSTGRES_DSN` не задан),
реальный браузер и живой backend с новыми query-параметрами; Windows-клиент не
менялся.

### 2026-12-21 — ACL Desktop: самовосстановление при выключенном ограничении (TASK-71)

`WindowsDesktopAclSddl.ClassifyRestore` и `WindowsDesktopAclPlatform.RestoreDesktopAcl`
разрешают в restore-запросе (`read_only_desktop=false`) принять чужой текущий
ACL Desktop как новую исходную точку, если консольный пользователь может писать
в Desktop (проверка `DesktopIsReadOnly` под impersonation пользователя). В этом
случае ACL не меняется, состояние службы очищается, возвращается `Ok=true` и
`Active=false`, а штатный reconcile GUI снимает старые политики и `EntryBlock`.
Если Desktop остаётся read-only/writable-ограниченным, сохраняется отказ
`acl_changed`. Обычные `apply`/`lift` и нормальное включение/снятие ACL не
менялись; повторный reconcile идемпотентен. Обновлён
`win-client/PRODUCT-CONTRACT.md`.

Проверено на Linux: целевые `WindowsDesktopAclSddlTests` — 8/8; полный
`dotnet test win-client/tests/GameClub.Client.Tests.csproj -p:Platform=x64` —
464 passed, 1 несвязанное падение
`V2AccessGateTests.OfflineMinuteUpdatesDisplayedNegativeBalanceFromLocalLedger`
(`ObjectDisposedException` вместо `OperationCanceledException`); первый прогон
упирался в переполненный `/tmp` (`No space left on device`), повтор выполнен с
`TMPDIR` на `/var/tmp`. Сборка
`win-client/GameClub.Client.Windows.sln --configuration Release -p:Platform=x64`
— 0 предупреждений/ошибок; `git diff --check` чистый. `graphify` недоступен в
PATH, обновление графа не выполнялось.

Не проверено: нативный Windows-сценарий `acl_changed` и служба на PC2/VIP2,
реальный ACL Desktop, Event Log и разблокировка входа/регистрации/гостевого
тарифа на Windows. Linux-тесты и сборка не доказывают поведение ACL и службы
на Windows.

### 2026-12-20 — единый модуль Alloy и раздача через import.http (TASK-66)

`win-client/deploy/alloy/hubshell.alloy` собран из финального `pc9.alloy` в
`declare "hubshell"` с аргументами `host`, `client_log_path`,
`startup_log_path`, экспортом `events_input` для opt-in MDM и вложенным
`update_allowlist`. Локальная обёртка `config.alloy.example` импортирует модуль
по HTTP с `poll_frequency = "5m"`, берёт `host` из `COMPUTERNAME` и передаёт
пути из env-переменных TASK-63. Все 9 per-PC копий удалены, включая ошибочный
дубль `vip3.alloy` для PC3. Nginx `client-loki-push` отдаёт только
`/alloy/hubshell.alloy` из read-only volume каталога: `allow 192.168.0.0/24`,
`deny all`, только `GET`/`HEAD`, `access_log off`; остальные файлы каталога
дают 404. `check_pipeline.py` проверяет модуль, обёртку, MDM-пример,
отсутствие per-PC файлов, `alloy validate` модуля и обёртки с `import.http`
через локальный HTTP-сервер и прежние тесты конвейера.

Проверено на Linux: `check_pipeline.py` с Alloy v1.23.0 — OK; `alloy validate
hubshell.alloy` — exit 0; `py_compile` check_pipeline.py, `yaml.safe_load`
compose.deploy.yml, `nginx -t` с временной обёрткой и `git diff --check` —
OK. `graphify update .` не запускался: команды нет в PATH.

Не проверено: живая отдача через nginx/Docker, `curl` из LAN и вне LAN,
обновление файла на NAS без пересоздания контейнера, пилот на PC9/VIP3,
`COMPUTERNAME`, сброс позиций/закладок `windowsevent`, недоступный и битый
модуль, живой Loki. Linux-проверки не доказывают работу службы Alloy и
реальных событий Windows.

### 2026-12-20 — ACL Desktop: классификация сбоев, повтор и восстановление (TASK-62)

Добавлен общий чистый классификатор/трекер `WindowsDesktopAclDiagnostics`:
причины `pipe_not_ready`/`service_starting` (ожидаемая гонка старта) отделены
от `access_denied`, `acl_changed`, `desktop_writable`, `redirected_path`,
`timeout`, `io_error`, `protected_state_error`, `invalid_state`, `windows_error`
и `operation_failed`; сохраняются `stage`, `hresult`, `win32`; wrapper-ошибки
канала разворачиваются, внешняя отмена не классифицируется как отказ. Трекер
ведёт серию до 5 быстрых попыток с backoff `1/2/4/8/30s`, логирует уникальную
причину один раз, фиксирует `retry`/`recovered`/`failed` с `attempts` и
`elapsed_ms`, не подавляет новый отказ после успеха. `WindowsDesktopAclService`
использует трекер для `startup`/`restore`/`apply`/`lift`/`stop`/`Handle`, при
отказе `Handle` выставляет `_restrictionDirty` и продолжает защиту; проверки
`VerifyReadOnly`/`TrustedClient` не ослаблены. GUI-клиент
`WindowsDesktopAclClient` возвращает классифицированный `DesktopAclResult`
вместо `IOException`, координатор соблюдает backoff, не показывает ожидаемую
гонку старта как ошибку оператору (вход при этом остаётся заблокирован),
пишет структурированные `windows-restrictions` строки, а реальный отказ
передаёт безопасным кодом в GUI-статус и heartbeat
`WindowsRestrictionsReport.failed_reason`; backend валидирует allowlist и
отдаёт HTTP `windows_restrictions_failed_reason`, frontend показывает код
причины. Обновлены контракты, `windows-restrictions`-фильтр и drop-allowlist
во всех 8 `pc*.alloy`, `check_pipeline.py` и README Alloy.

Проверено на Linux: целевые .NET-тесты ACL/transport — 26/26; полный
`dotnet test win-client/tests/GameClub.Client.Tests.csproj -p:Platform=x64
--no-restore` — 462/462; сборка `win-client/GameClub.Client.Windows.sln
--configuration Release -p:Platform=x64` — 0 предупреждений/ошибок; backend
`pytest tests/test_zone_wallpaper.py -q` — 7 passed, 3 skipped (PostgreSQL
без DSN), Ruff check/format изменённых файлов чистые; frontend targeted
`GroupSettingsPanel` — 6 passed, typecheck и production build прошли;
`py_compile` и `test_club_bundle_matches_pc9` — ok; `git diff --check` чистый.
`graphify update .` не выполнен: команда отсутствует в PATH (`exit 127`).

Не проверено: бинарник `alloy` отсутствует — `alloy validate` и реальный
прогон пайплайна не запускались; живой Loki, PC9/VIP3 и разбор их локальных
логов/`desktop-acl.json`, нативная гонка старта pipe, рестарт Watchdog,
реальные отказы ACL/Event Log и приёмка на Windows-ПК остаются открытыми.
Linux-сборка и unit-тесты не доказывают поведение службы и ACL на Windows.

### 2026-12-20 — точные причины deferred и логирование обновления (TASK-50)

Обновление различает конечный `result` и стабильный `reason` + безопасный `detail`:
счётчики pending-фактов по типам, `ledger_status`, тип/HRESULT/Win32 ошибки чтения,
`http_status`/`grpc_status`/`timeout`, `confirmed=false`, `gui_not_ready` с
active/pending/ledger_status, state fault, привязка/токен/enrollment, незавершённый
service journal, отсутствие слепого `reason=deferred` (неизвестный exit code →
`preflight_failed` + `detail=exit_code=...`, GUI без кода → `gui_not_ready`).
Причины проходят через exit code и `.update-preflight.json`, IPC `ErrorCode`/`ErrorDetail`,
`.startup-update-detail.json` (совместимый coarse `.startup-update-result` сохранён),
`UpdateProgress`/HubUpdater, heartbeat `startup-update.reason=` и `client.log`/Event Log.
Watchdog/Worker/Updater пишут lifecycle `update_stage` и ровно один `update_result`
на попытку с `attempt_id/watchdog/old/target/source/stage/result/reason[/detail]/elapsed_ms`;
успех `result=current/updated` с `current`/`client_ready`/`service_ready`, worker-owned
не дублируется. UI карточки ПК и настроек показывает текст причины, код и действие.
Контракты `win-client`/`frontend` и `CLIENT-UPDATE-RUNBOOK.md` обновлены; allowlist
Alloy в 8 конфигах и `check_pipeline.py` принимает новые stage/result/reason/detail,
`reason=deferred` и неизвестные поля отбрасываются.

Проверено на Linux: `dotnet test win-client/tests/GameClub.Client.Tests.csproj
-c Release -p:Platform=x64` — 462/462 (первый прогон дал 4 посторонних flaky
`V2AccessGateTests`/`AccessGateWallpaperTests`, повторный полный — 462/462,
целевые — 128/128); сборки `GameClub.Client.Windows`, `Watchdog`, `UpdateWorker`,
`Updater` Release x64 — 0 предупреждений/ошибок; targeted Vitest
`PcPanel.test.tsx`+`ClientUpdateStatus.test.tsx` — 32/32; frontend typecheck и
production build прошли; `python3 -m py_compile check_pipeline.py` и
`git diff --check` чистые. Полный frontend-набор ранее дал 185/187 с двумя
посторонними падениями (`SaleWorkspace.test.tsx`, `AnalyticsView.test.tsx`).

Не проверено: бинарник `alloy` отсутствует — `alloy validate` и
`check_pipeline.py` с реальным Alloy не запускались; живой Loki, браузер,
PC9/VIP3, нативные Windows DPAPI/ACL/SCM/WTS/named pipe/Event Log 3801 и
реальный запуск/откат обновления на Windows остаются открытыми. Linux-тесты
не доказывают поведение Windows-службы и реальных ПК.

### 2026-12-20 — диагностика Windows и проверка Alloy (TASK-63)

Bootstrap Watchdog пишет структурированное событие 3802, критичный
`startup.log` содержит тип и доступные системные коды без текста и стека
исключения. Linux: `WindowsDiagnosticFieldsTests` — 3/3, Windows-клиент
и Watchdog Release x64 — без предупреждений и ошибок, `git diff --check`
по четырём файлам прошёл. После передачи файлов от TASK-50/TASK-62 в
Watchdog добавлены безопасные события восстановления GUI, ошибок runtime и
сбоя `worker_retry`. На Linux 462/462 .NET-тестов (после повтора с временным
каталогом на диске с местом), обе сборки Release x64 без предупреждений и
ошибок. Alloy v1.23.0 принял 9/9 конфигов, включая VIP3; реальный
`check_pipeline.py` на loopback подтвердил безопасные поля обновления,
preflight, ACL, bootstrap и восстановления, видимое отбрасывание и чтение
после активной ротации и обычного перезапуска без дублей. `git diff --check`
по затронутым файлам чист, `graphify update .` — код 0.
[Windows-приёмка](50-cicd-client-updates/TASK-63-DIAGNOSTICS.md#3-приёмка-на-windows-после-локальных-проверок)
открыта: EventData, фактические пути, права службы, её позиции и живой Loki
на PC9/VIP3 и остальном парке. Выкладки на ПК не было.

### 2026-12-20 — сброс цветовых настроек NVIDIA при старте клиента (TASK-61)

Windows-клиент при обычном старте (после `ClientLog.Initialize`, до запуска
Avalonia/первого кадра access-gate) вызывает `NvidiaColorReset.Reset()`:
нейтральная линейная gamma ramp (3×256 `ushort`) применяется на все активные
дисплеи через GDI `SetDeviceGammaRamp`, результат проверяется `GetDeviceGammaRamp`
(допуск 256) с повторами до 3 раз. При наличии `nvapi64.dll` через
`NvAPI_QueryInterface` перечисляются NVIDIA-дисплеи и для каждого:
сбрасывается `NvAPI_DISP_SetTargetGammaCorrection` (нейтральная
`NV_GAMMA_CORRECTION_EX` 3×1024 float, version `0x13008`), выставляются
Digital Vibrance 50% (`NvAPI_SetDVCLevelEx`, fallback `NvAPI_SetDVCLevel`) и
Hue 0 (`NvAPI_SetHUEAngle`) с активным outputId из
`NvAPI_GetAssociatedDisplayOutputId`. Все шаги GDI/NVAPI, статусы,
`NvAPI_GetErrorMessage`, `LastError` и ошибки пишутся в `client.log` с префиксом
`color_reset`; ошибки изолированы по дисплеям и этапам, отсутствие NVIDIA —
no-op. Реестр NVIDIA и профили DRS не затрагиваются.

Проверено на Linux: `dotnet test win-client/tests/GameClub.Client.Tests.csproj
-p:Platform=x64` — 414/414 passed (запуск с `TMPDIR` на диске с местом);
сборка `GameClub.Client.Windows --configuration Release -p:Platform=x64` —
0 warnings/errors; `git diff --check` чист. Нативная работа GDI retry/readback,
NVAPI target gamma/DVC/Hue, отсутствие мелькания экрана и поведение без NVIDIA
на Windows не проверялись — пункты добавлены в
`win-client/docs/REAL-PC-VERIFICATION.md`.

### 2026-12-20 — раскладка клавиатуры Windows в access-gate (TASK-59)

В правом верхнем углу access-gate рядом с хешем сборки добавлена подпись текущей
раскладки клавиатуры Windows (`RU`, `EN` и т.п.). Windows-адаптер опрашивает
`GetKeyboardLayout(0)` на UI-потоке в режимах `Locked` и `Maintenance` с
интервалом ~250 мс, публикует изменения в окно и очищает подпись в `User`;
Linux developer host подпись не показывает. Чистый маппинг HKL в двухбуквенный
код и видимость подписи покрыты тестами.

Проверено на Linux: `dotnet test win-client/tests/GameClub.Client.Tests.csproj
-p:Platform=x64` — 409 passed (первый запуск упал на постороннем
`V2WallpaperTransportTests` из-за заполненного `/tmp`; повтор с `TMPDIR` на
диске с местом — 409/409); сборка
`GameClub.Client.Windows --configuration Release -p:Platform=x64` —
0 warnings/errors; `git diff --check` чист; `graphify update .` выполнен.
Нативная проверка переключения раскладки в реальном access-gate на Windows не
выполнялась — пункт добавлен в `win-client/docs/REAL-PC-VERIFICATION.md`.

### 2026-12-20 — успешные запреты и обновления в логах

В успешных строках `windows-restrictions` (`applied`/`restored`) добавлено поле `settings=...` со списком фактически включённых запретов (`desktop_acl`, `shortcut_layout`, политики обоев/темы, Chrome download/profile), `none` при отсутствии; при `inLift`/`lifted` список не выводится. Для GUI-only успешного обновления Watchdog теперь пишет `update_result` с `stage=completed result=updated reason=client_ready`; успех service-update по-прежнему пишет воркер (`reason=service_ready`). Regex фильтра Alloy в 8 конфигах ПК и `check_pipeline.py` обновлены под оба поля и успешный `updated`. Проверено на Linux: 403/403 .NET-тестов (повторный прогон после единичного флейка `V2AccessGateTests` с `ObjectDisposedException`), сборки `GameClub.Client.Windows` и `GameClub.Client.Watchdog` Release win-x64 без предупреждений, `py_compile` и `test_club_bundle_matches_pc9`, `git diff --check` чист; бинарник `alloy` отсутствовал, `check_pipeline.py` с ним не запускался. Живой вывод Watchdog и Alloy-пайплайн на Windows не проверены.

### 2026-12-20 — политики ограничений через Watchdog и setting в логах

На PC9 после ACL-фикса ограничения падали на `stage=chrome_profile_policy` и `stage=wallpaper_policy` с `reason=access_denied` (`0x80070005`) в `WindowsRestrictionsPlatform.SetPolicy`: Windows не разрешает обычному пользователю писать в `HKCU\Software\Policies*` и `HKCU\Software\Microsoft\Windows\CurrentVersion\Policies*`. Запись и удаление разрешённых значений политик перенесены в службу `HubShell.Watchdog` (LocalSystem) через отдельный локальный канал `HubShell.RestrictionPolicies` с проверкой установленного `HubShell.exe` консольной сессии и allowlist ключей/значений (обои, тема, Chrome; `UserDataDir` только под профилем пользователя); служба пишет в `HKEY_USERS\<SID>` консольного пользователя, GUI читает текущие значения и хранит исходные. В диагностику `windows-restrictions` добавлено поле `setting=<конкретная политика>` для каждой политики обоев/темы/Chrome, фильтр Alloy в 8 конфигах ПК и `check_pipeline.py` обновлены. Проверено на Linux: 403/403 .NET-тестов (11 новых), сборки `GameClub.Client.Windows` и `GameClub.Client.Watchdog` Release win-x64 без предупреждений, `py_compile` и `test_club_bundle_matches_pc9`, `git diff --check` чист; бинарник `alloy` отсутствовал, `check_pipeline.py` с ним не запускался. Реальные pipe, запись в `HKEY_USERS` и Alloy-пайплайн на Windows не проверены.

### 2026-12-20 — ACL Desktop: канонический SDDL и проверка корня (PRI-41)

На PC9 Windows читает применённый Deny ACE как `(D;OICI;DCLCRPDTCRSD;;;SID)` (та же маска `0x10156`), из-за строкового сравнения возникает `acl_changed`; проверка корня Desktop правом `DELETE` давала `desktop_writable`, потому что Windows разрешает удаление через `FILE_DELETE_CHILD` родительского каталога. Сравнение SDDL переведено на семантическое (префикс, ACE, маски прав, SID), Deny ACE распознаётся и в буквенной записи; у корня Desktop больше не проверяется `DELETE`, у детей проверка сохранена. Проверено на Linux: 392/392 .NET-тестов, сборки `GameClub.Client.Windows` и `GameClub.Client.Watchdog` Release win-x64 без предупреждений, `git diff --check` чист. Реальное применение и снятие ACL на Windows не проверены.

### 2026-12-20 — аудит операторской панели (PRI-55)

Регрессии покрывают смену поискового запроса и подтверждение получателя
пополнения, продажу без выбранного клиента, сохранение имени гостя, смену даты
расписания во время изменения брони, выбор зоны, клавиатуру карты и бронирований,
очистку контекста при выходе и сохранение ошибки повтора обновления.
На Linux прошли lint, production build и 180 тестов Vitest.
В Chromium с тестовыми данными проверены текущая дата на главной, переход
на карту и фокус меню: вход в меню, стрелка вниз, возврат по Escape.
Денежные операции и команды ПК с реальным сервером не запускались.

### 2026-12-19 — удаление runtime raw SQL (PRI-36 / #42)

Runtime `backend/src/gameclub_backend` очищен от `text()`/`sa.text()`/
`exec_driver_sql` (исключение — `modules/analytics/benchmark.py`). Advisory-локи
переведены на helper `infrastructure/postgres_locks.py` (`lock.advisory_xact`,
`lock.advisory_xact_shared`), аналитический `heavy_postgres.py` — на SQLAlchemy
Core; `rebuild_projection` возвращён к атомарному `TRUNCATE` через `sa.DDL`
(`analytics.rebuild_projection`) после найденной тестировщиком гонки двух
`DELETE`. Остальные точечные запросы и DDL-выражения моделей переведены на
SQLAlchemy без изменения схемы.

Проверено на Linux: быстрый набор `pytest -m "not integration and not slow"` —
591 passed, 2 failed (прежние: `test_workstation_snapshot_cache.py` ожидает
`:v5` при фактическом `:v6`; `test_test_conventions.py` — 35 чужих тестов без
русских docstring), 28 skipped, 225 deselected. Целевые лок/аналитика — 8 passed,
2 skipped; оставшиеся запросы/DDL + `test_no_runtime_raw_sql.py` — 13 passed;
связанные тесты — 18 passed, 14 skipped (skip из-за отсутствия
`GAMECLUB_TEST_POSTGRES_DSN`/Redis/Kafka). Ruff check, Ruff format check и
`git diff --check` прошли.

Не проверено: исполнение PostgreSQL 17-тестов на реальной БД —
`GAMECLUB_TEST_POSTGRES_DSN` не задан, а запуск временного контейнера
заблокирован `permission denied` на `/var/run/docker.sock`; имена запросов и
панель «Медленные запросы» в живой Grafana после релиза не проверялись.

По итогам трёх багхантеров runtime-регрессий не найдено; исправлены только
тестовые проверки: аналитический PostgreSQL-тест изолирован уникальным
измерением от чужих строк проекции, а AST-запрет raw SQL теперь отслеживает
алиасы импорта `text`/`sqlalchemy` и `exec_driver_sql`.

### 2026-12-19 — сборка Watchdog с SDDL ACL

CI `6c5c7d9` падал на `dotnet publish` `GameClub.Client.Watchdog` с `CS0103: WindowsDesktopAclSddl does not exist`: новый файл `WindowsDesktopAclSddl.cs` не был подключён в `GameClub.Client.Watchdog.csproj`, который линкует файлы `GameClub.Client.Windows` явно. Файл добавлен в csproj; сборка `GameClub.Client.Watchdog` Release win-x64 x64 прошла без ошибок и предупреждений, `git diff --check` чист. Повторный CI-релиз и Windows-проверка ACL не выполнены.

### 2026-12-19 — CD: совместимость с schema 1 и сохранение accepted release_id

На TrueNAS деплой `commit-39821ef` сначала не прошёл из-за старого checkout `e924073` (schema 1); после разового обновления checkout на `39821ef` сервер развёрнут и назначен выпуск `commit-39821ef...`. Новые `scripts/client_release.py` и `scripts/sync-client-release.py` теперь принимают зеркальный релиз schema 1 при проверке предыдущего выпуска и сохраняют уже принятые `accepted_release_ids` текущей policy при следующем назначении; при превышении лимита 32 — прежняя ошибка. Проверено на Linux: `test-build-client-release.py` — 7 OK, `test-client-release.py` — 15 OK, `test-sync-client-release.py` — 16 OK, `test-deploy-release.py` — 11 OK, `git diff --check` чист. Реальная повторная публикация policy и проверка подписанного schema-1 релиза `e924073` на TrueNAS не выполнялись.

### 2026-12-19 — ACL Desktop: Deny ACE перед явным Allow (PRI-41)

На PC9 при включении `ReadOnlyDesktop` личный Desktop не стал read-only (`desktop_writable`), потому что в DACL был явный `BUILTIN\Пользователи:(OI)(CI)(M)`, а Deny ACE клиента добавлялся после него. Сборка ограниченного SDDL перенесена в чистый helper: Deny ACE клиента с маской `0x10156` и флагами `OI|CI` ставится первым перед всеми исходными ACE, исходные ACE и control flags сохраняются, повторное применение идемпотентно и удаляет прежний явный Deny того же SID/маски. При отказе проверки в Event Log пишутся только `target=root|child right=<n> win32=...` без имён файлов. Проверено на Linux: 389 из 389 .NET-тестов (включая 2 новых SDDL-теста), сборка `GameClub.Client.Windows` Release x64 без предупреждений, `git diff --check` чист. Реальное применение ACL на Windows, чтение обратно `Restricted` и новая диагностика на PC9 не проверены.

### 2026-12-19 — автообновление Watchdog (PRI-43)

Подписанный манифест схемы 2 перечисляет компоненты `gui`/`watchdog`, SHA-256/размеры файлов и диапазоны совместимости протоколов; `HubShell.zip` содержит только выбранные компоненты. Backend/CD-скрипты проверяют схему 2 и берут GUI-хеш из компонента, а при его отсутствии явно отказывают. C#-слой проверяет подпись, компоненты, совместимость и извлекает выбранные файлы. Новый системный воркер из защищённого `%ProgramData%\HubShell\Updater` ведёт durable журнал и резервные копии, останавливает/запускает службу через SCM, ждёт `service-ready.json`, откатывает файлы и умеет `--recover` при старте ОС; Watchdog извлекает воркер из ресурса, регистрирует задачу `HubShell.UpdateRecovery` и передаёт ему замену компонентов. Окно HubUpdater показывает этапы остановки/запуска службы.

Проверено на Linux: скриптовые тесты упаковки/проверки релиза/синхронизации/CD — 7, 12, 13, 11, 7, 4, 8, 4 OK; backend `test_client_release_store` — 32 passed и 81 passed без PostgreSQL по CI-списку (60 PostgreSQL-тестов пропущены без DSN); Ruff/format изменённых backend-файлов; .NET — 387 из 387; сборки Watchdog, Windows, Updater и UpdateWorker без предупреждений; publish `HubShell.UpdateWorker.exe` (win-x64 self-contained, ~66 МиБ) и `HubShell.Watchdog.exe` с переданным и встроенным воркером (~132 МиБ) прошли; `git diff --check` чист.

Не проверено: реальные ACL защищённого каталога, задача планировщика, остановка/запуск службы через SCM, старт воркера от LocalSystem, `service-ready.json`, откат и восстановление после отключения питания при неисправном новом Watchdog, окно HubUpdater.exe и CI-релиз с новыми архивами; 60 PostgreSQL-тестов и живой E2E независимого агента локально не запускались. Старый Watchdog схемы 1 требует разового ручного перехода на Watchdog с воркером; выпуски только GUI/Watchdog проверены логикой/тестами, но не end-to-end на Windows.

### 2026-12-19 — ACL-канал: проверка клиента после чтения запроса

После `e85e304` новый GUI проходил `VerifyServer`, но снова получал `IOException`
в `WindowsDesktopAclClient.SyncAsync` на PC1, PC2, PC3, PC6, PC8 и PC9, а на
PC7 обновление снова завершалось `readiness_timeout`. Причина: служба вызывала
`TrustedClient` с `RunAsClient` до первой записи клиента; Windows не выдаёт токен
клиента до записи данных в pipe, служба закрывала канал без ответа.
`WindowsDesktopAclService` теперь читает ограниченный запрос, затем проверяет
клиента `TrustedClient` и обрабатывает запрос; протокол, таймауты и проверки
прав не менялись. Сборка `win-client/GameClub.Client.Windows.sln` Release x64
прошла, 334 из 334 тестов .NET прошли, `git diff --check` чист. Реальная
impersonation после чтения pipe и ACL под обычным пользователем на Windows не
проверены.

### 2026-12-19 — автоимена SQL-запросов в наблюдаемости

`observability.py` теперь присваивает скомпилированным SQLAlchemy-запросам без
ручного `gameclub_query_name` безопасное имя по таблицам из метаданных
(уникальные, сортированные, через `+`, не более 4 таблиц и 80 символов); ручные
имена из `DB_QUERY_NAMES` сохраняют приоритет, raw SQL и `text()` остаются
`unnamed`. Проверено: 6 focused backend-тестов `tests/test_observability.py`
прошли; Ruff check и Ruff format check по изменённым файлам прошли. Покрыты
SELECT/INSERT/UPDATE/DELETE, JOIN, лимиты, приоритет/валидация ручного имени и
отсутствие SQL/параметров в спанах. Выкладка на сервер и живая проверка панели
Grafana не выполнялись: Production работает на образе `2faa92bb`.

### 2026-12-19 — исправление проверки ACL-канала после деплоя 2faa92bb

В релизе `2faa92bb` GUI под обычным пользователем получал `IOException` с
`Win32Exception` в `WindowsDesktopAclClient.VerifyServer` при чтении `MainModule`
процесса Watchdog под LocalSystem; по Loki это повторялось на PC1, PC2, PC3, PC6,
PC8 и PC9, а на PC7 привело к `readiness_timeout` и откату. Проверка сервера
канала переведена на `GetNamedPipeServerProcessId` и
`GetNamedPipeServerSessionId` (сессия 0) без открытия системного процесса.
Сборка `win-client/GameClub.Client.Windows.sln` Release x64 прошла, 334 из 334
тестов .NET прошли, `git diff --check` чист. Работа канала под обычным
пользователем и новый выпуск на Windows не проверены.

### 2026-12-19 — ACL Desktop в Watchdog и повтор обновления

Сборка `win-client/GameClub.Client.Windows.sln` Release x64 прошла без ошибок и
предупреждений. Клиентский набор .NET — 334 из 334, включая повтор выпуска после
`rolled_back` и проверки протокола ACL. `git diff --check` чист. Реальные ACL
общего и личного Desktop под LocalSystem, проверка и возврат через службу,
истечение 30-минутного срока, перезапуск и перезагрузка на Windows не проверены.

### 2026-12-18 — клиентское применение ограничений (#11)

На PostgreSQL 17.4 прошли 14 тестов игровых мест и V2 Device Control.
Миграция `0100` прошла применение, откат и повторное применение. Проверены
право зоны, отказ при активной сессии, отчёт о возврате и сброс действующей
версии пустым heartbeat-отчётом. В админке прошли 6 тестов настроек и TypeScript.
Проверка фактических политик, очистки Chrome, прав Desktop, раскладки и
автономного восстановления остаётся за [Windows-пилотом](22-windows-lockdown/CLIENT-RESTRICTIONS.md#windows-пилот-перед-подключением-службы).

### 2026-12-18 — обновление после V2-переноса (#35, #36)

37 тестов backend на отдельной PostgreSQL после применения всех миграций;
ещё 33 теста без PostgreSQL. После передачи на факте №2 исходный ПК
проходит сверку по точному номеру и хешу даже после продвижения новой цепочки.
Чужой ПК, номер отменённого переноса и неверный хеш не проходят. На Linux
прошли 70 .NET-тестов обновления и access gate, клиент Windows собран.
Ручная и стартовая замена на Windows с реальным DPAPI-журналом не проверены.

По #36 на Linux прошли 82 целевых .NET-теста: ограниченные повторы временной
сверки, отсутствие повтора постоянного отказа, сохранение двух версий файла
и восстановление только проверенного одиночного `.tmp`. В файловом тесте
DPAPI подставлен; Windows-пилот с настоящими DPAPI, ACL и службой не выполнен.

### 2026-12-17 — доставка ограничений Windows-клиента (#11)

14 тестов backend с PostgreSQL 17.4, включая V2 heartbeat текущей установки,
независимое сохранение настроек и сброс отчёта при смене установки. Миграция
`0099` прошла применение, откат и повторное применение. 9 тестов настроек
админки, TypeScript и production build прошли. В клиентском наборе .NET
315 из 316 прошли; один тест упал при завершении Avalonia Headless и прошёл
при повторном выборочном прогоне (9 тестов, включая V2 heartbeat).
Применение политик, очистка Chrome, временное снятие и восстановление под
обычным Windows-пользователем остаются открыты.

### 2026-12-17 — финансовый журнал клуба (#16)

- Тестовая PostgreSQL 17: продажа Xbox за московский день находится по месту.
  Повтор оплаты и завершение сессии не создают новую строку. Повтор пополнения
  не удваивает доход, расход депозита виден отдельно. Итог одинаков на обеих
  страницах. Отчёт без источника возвратов отдаёт `null`.
- Chrome на Linux с реальными API и тестовой PostgreSQL: из выручки открыт
  журнал, фильтр Xbox и игрового места оставил одну продажу на 100 ₽.
- Уменьшение дохода подтверждённым возвратом проверено на финансовых фактах
  в памяти. Сквозная PostgreSQL-проверка возвратов заблокирована задачей #28.

### 2026-12-18 — общая проверка эпика #13

Chrome на Linux и чистая тестовая PostgreSQL 17: «Выручка сегодня» и журнал
за один московский день показали 300 ₽ (Xbox наличными 100 ₽ и пополнение
переводом 200 ₽). Касса показала один приход 100 ₽. Повторы и закрытие Xbox
не увеличили доход. В истории клиента видны пополнение 200 ₽ и группа из 25
списаний на 25 ₽; все 25 строк раскрываются. Контрольные 70 ₽ за секунду до
московской полуночи остались в предыдущем дне. Прошли 134 серверных теста
(6 пропусков вариантов в памяти), 164 фронтенд-теста, сборка и Ruff.
Интеграция возвратов отложена в #28.

### 2026-12-17 — интеграция `bunker_bots` с HubShell (51)

На PostgreSQL 17.4 и Redis 7.0.15: 87 тестов Bot API и 17 тестов ботов прошли.
Сквозной прогон общего клиента через тестовый HTTPS и миграцию `0098` прошёл:
гостевые операции, вход и ротация, баланс и визиты, именная ночная заявка,
решение MAX, отмена с причиной, доставка уведомлений, выход. SDK MAX в
сквозном прогоне подставлен; форма открыта в Chromium, POST и одноразовый
код проверены отдельным тестом. `docker compose config` подтвердил передачу
настроек в `backend-http` в обоих вариантах и профиль формы входа в Compose
ботов. Боевой прокси, три реальные платформы и авария Redis на целевом
стенде не проверены. Выкладки не было.

### 2026-12-16 — гостевая бронь без аккаунта (51)

Tester: 176 passed, из них 87 Bot API, PostgreSQL 17.11 и Redis 7.4.12
без сети. Миграция `20261216_0098` применена. Проверены доступ к поиску
без JWT по учётке бота, владение и лимит при гонке, гостевое решение MAX,
изоляция причины отмены, откат и операторская активация без запуска сессии.
Независимой приёмки, проверки боевого TLS, реального MAX, продажи тарифа
по гостевой брони и выкладки не было.

### 2026-12-16 — кабинет, бронирование и события API ботов (51)

Tester: 77 passed для всего Bot API, из них 36 в профильном наборе
бронирования, ночных заявок и событий. Одноразовые PostgreSQL 17.10 и
Redis 7.4.12 через Unix-сокеты, миграция `20261216_0097`; покрытие выбранных
модулей 86,55%. Проверены служебная отмена, откат, гонки, изоляция причины
и порядок выдачи событий. Это тестирование, не итоговая независимая
приёмка. Реальный MAX и доставка, TLS-вход и политика хранения событий
не проверены. Выкладки не было.

### 2026-12-16 — клиентский вход для API ботов (51)

Код `/api/bot/v1/auth/{login,refresh,logout}` — `APPROVED`. Tester:
68 passed на PostgreSQL 17.10 и Redis 7.4.12, включая вход, занятость,
операторский вход и серверный Windows V2. Подтверждены отдельная учётка
бота, привязка access, одноразовая ротация refresh между двумя инстансами
и отзыв после штатного перезапуска Redis со строгим AOF.
Независимый прогон: 64 passed, 9 skipped без этих сервисов.
Боевой запуск `BLOCKED`: не подтверждены реальный TLS ingress и сохранность
отзыва при аварии Redis с настройками выкладки. Выкладки не было.

### 2026-12-16 — API занятости ПК и Xbox (51)

`GET /api/bot/v1/occupancy`: `APPROVED` после устранения двух замечаний.
Tester: 16 passed на одноразовых PostgreSQL 17.11 и Redis 7.4.12.
Проверены доступ без клиентского входа по учётке бота, ответы без личных
данных, статусы и счётчики ПК/Xbox, общая квота между приложениями,
`503` при зависшем лимитере и отсутствие секрета в диагностике запуска.
Независимый прогон: 92 passed, 2 skipped, 3 исключены на PostgreSQL 17.10.
Не проверены внешний шлюз/TLS, реальные боты, перенос и реле через этот
маршрут и атомарность снимка при параллельных изменениях. Полного прогона
backend и публикации не было. Остальные части API не приняты.

### 2026-11-17 — сбои и перезапуск на Linux-стенде (33)

Четыре операции подтверждены на изолированном стенде с PostgreSQL 17,
Kafka и Redis. Для клиента и гостя ответ успешного gRPC commit отброшен
перед передачей в модель. Оба процесса завершены через SIGKILL. Цель
восстановила тот же ledger с диска. Источник запустился со своим журналом
при недоступном TCP-порту, сохранил блокировку и один раз запросил
перезапуск после восстановления маршрута к gRPC.
До commit оба процесса также завершались после подтверждения контрольной
точки. Цель ждала связи источника с сервером и открыла ту же сессию после
commit. Этот сценарий проверен для клиента и для гостя с дополнительным
перезапуском gRPC-сервера. Во всех четырёх операциях PostgreSQL показывает
единственного владельца активной сессии на цели.
Занятый вторым клиентом ПК исключён из списка, прямой запрос условий
отклонён сервером. Прогоны использовали отдельные .NET-процессы с файловым
ledger, тестовой выдачей device-токенов и контроллером запроса перезапуска.
Окна на рабочем столе, enrollment и перезагрузка Windows не проверены.

### 2026-11-16 — гонка записи брони и подтверждения переноса (33)

34 профильных теста на PostgreSQL 17, 20 тестов модулей Reservations/Sessions
и API в памяти. Проверено, что commit ждёт записи брони цели, затем отклоняет
перенос и сохраняет исходные сессию и пакет. После отмены брони перенос проходит.
В обратном порядке запись брони ждёт окончания транзакции даже после
завершения проверки допуска. В широком прогоне шесть сценариев с legacy
`server_owned` для ПК упёрлись в ограничение V2-схемы PostgreSQL.
Обрыв связи и рестарт процессов на живом стенде требуют отдельной проверки.

### 2026-11-16 — восстановление клиента при переносе (33)

254 .NET-теста прошли на Linux x64, Windows-проект собрался из Linux.
Для клиента и гостя тест завершает исходную модель после потери ответа
commit, заново открывает файловый журнал и сверяет результат с подменённым
сервером. Источник остаётся закрыт и один раз запрашивает перезапуск.
Восстановление цели проверено при нулевом остатке, пропущенных минутах и
доступной последней минуте. Avalonia Headless проверяет обе кнопки переноса
и индикатор ожидания. Реальный обрыв связи, завершение процессов на живом
стенде и перезагрузка Windows этим прогоном не проверены.

### 2026-11-16 — перенос на изолированном V2-стенде (33)

63 теста прошли с PostgreSQL 17, Kafka 4.3.1 и Redis. Тесту Kafka
добавлена активная V2-сессия, которую сервер проверяет вместе с lease.
249 клиентских и 2 транспортных .NET-теста прошли на Linux x64.
Транспортный проект запущен отдельно с restore: при общем запуске
без restore его testhost использовал manifest с зависимостью Avalonia.
Два экземпляра .NET-модели с разными идентификаторами ПК и файловыми
ledger прошли перенос через рабочие gRPC и HTTP. Источник закрыл доступ
и один раз запросил перезапуск, цель открыла тот же ID сессии. Kafka
подтвердила последовательные события расхода на источнике и цели с тем
же ID сессии и непрерывной цепочкой хешей. В платном сценарии списалось
ровно 100 копеек на источнике и 200 копеек на цели, остаток из 1000
копеек составил 700 копеек. Гость перенёс 29 из 30 минут
после одной сыгранной минуты. Когда цель не подтвердила готовность, по
истечении резерва источник открыл прежнюю сессию без запроса перезапуска.
Проверка использовала подставленные тестовые device-токены и контроллер,
фиксирующий запрос перезапуска. Окна Avalonia, enrollment, обрыв сети и
рестарт процессов во время переноса этим прогоном не проверены.

### 2026-11-16 — истечение переноса и миграция гостевых оплат (33)

32 теста с PostgreSQL 17. Проверены сохранение статуса истечения до запроса
от ПК, повтор очистки и постановка задачи планировщиком. Обновление с
`0089` проверено на семи старых оплатах: защита установилась для покупки
без выданного доступа и неприменённого продления активной гостевой сессии.
Рабочий процесс Dramatiq получил задачу через Redis и записал истечение
в PostgreSQL. Сквозной сценарий на двух Linux-клиентах с Kafka ещё не проверен.

### 2026-11-16 — гостевая продажа и резерв цели (33)

29 профильных backend-тестов с PostgreSQL 17. Проверены оба порядка гонки
между сохранением продажи и закреплением цели, сохранение приоритета продажи
при подтверждении платежа, переход от продажи к гостевому доступу и истечение
доступа. Тесты карты и карточки проверяют индикацию переноса и блокировку
продажи в интерфейсе. Реальный контур двух ПК пока не запускался.

### 2026-11-16 — завершение гостевого переноса (33)

27 профильных backend-тестов на PostgreSQL 17, 249 .NET-тестов на Linux и
сборка Windows-проекта. Проверены гостевой commit, повтор запроса, обратный
перенос без восстановления сгоревшего пакета, очередь и перенос незабранной
допродажи. Клиентский тест с подменённым транспортом проходит для гостя и
клиента. Реальный контур двух ПК и фактический Windows restart не проверены.

### 2026-11-16 — расчёт гостевого времени при переносе (33)

4 профильных backend-теста прошли, PostgreSQL-тест очереди пропущен без DSN.
Проверены расход оплаченных минут и сохранение очереди, предупреждение о
сгорании активного пакета и стартовое время 0. Прошли 248 .NET-тестов.
Считыватель проверяет подписанный гостевой перенос и сохраняет несовместимый
отложенный пакет без списания или повторного начисления. Гостевой commit и
проверка на двух ПК ещё открыты.

### 2026-11-16 — клиентский цикл и перенос бонусной поминутки (33)

247 .NET-тестов и сборка Windows-проекта на Linux. Тест двух ViewModel со
стендовым транспортом проверяет, что потерянный ответ commit восстанавливается
одним результатом, цель открывается, исходный ПК остаётся закрытым и запрашивает
перезапуск один раз. 58 backend-тестов на PostgreSQL 17 проверяют gRPC,
восстановление результата на цели и перенос остатка действующего бонусного
резерва с сохранением уже потраченного. Kafka-тест пропущен. Реальный контур
двух ПК, Windows runtime и гостевой перенос ещё открыты.

### 2026-11-16 — журнал исходного ПК для V2-переноса (33)

246 .NET-тестов на Linux и сборка Windows-проекта. Проверены запись операции до
фиксации контрольной точки, ожидание outbox, остановка новых списаний при
заморозке, закрытый экран после перезапуска приложения, отмена, истечение и
локальное завершение после commit без отправки `session_stopped`. gRPC-адаптер
скомпилирован. Сквозного запуска из виджета и проверки на Windows пока нет.

### 2026-11-16 — завершение серверного V2-переноса клиента (33)

58 backend-тестов на PostgreSQL 17. Реальный gRPC проходит от расчёта и
закрепления до получения подписанного доступа целевым ПК. Проверены повтор
commit, сгорание пакета только при успехе, отказ при изменении условий,
отсутствие доступа до commit, изоляция исходного ПК и сохранение остатка
стартовых минут. Kafka-тест пропущен. Активный бюджет бонусной поминутки,
гостевой сценарий и запуск из виджета ещё открыты.

### 2026-11-16 — расчёт и начало V2-переноса (33)

49 backend-тестов с gRPC и PostgreSQL 17. Проверены предупреждение о сгорании
активного пакета, различие нулевой ставки и отсутствующей ставки, 0 минут
стартового времени, изменение условий до подтверждения и конкурентный повтор
`BeginTransfer`. Тест использует подготовленный тарифный ответ портала и
не подтверждает переход между ПК или фактическое сгорание пакета при commit.

### 2026-11-16 — подписанное право целевого ПК (33)

58 backend-тестов на PostgreSQL 17 и 56 .NET-тестов V2LocalLedger на Linux.
Проверены замена клиентского права вместе с сессией и контрольной точкой,
его откат, отказ источнику в выдаче целевого снимка и продолжение цепочки
только с проверенной подписью, операцией и идентификатором цели. Один
Kafka-тест пропущен без настроек Kafka/Redis. Для гостя и работы через
виджет эти проверки доказательством не являются.

### 2026-11-16 — атомарный перенос Sessions и цепочки V2 (33)

41 тест прошёл на PostgreSQL 17. Проверены откат после ошибки записи,
повторная сверка изменившейся цепочки, конкурентный повтор commit и отказ
запоздалой остановке со старой копией сессии. Один тест Kafka пропущен
без настроек Kafka/Redis. Выдача нового подписанного доступа и сквозной
запуск переноса со стороны клиента ещё открыты.

### 2026-11-16 — протокол подготовки V2-переноса (33)

50 backend-тестов с gRPC и PostgreSQL 17. С серверным JWT проверены получение
операции целью, подтверждение готовности, отказ для чужого устройства,
отклонение неподтверждённой позиции, её приём после появления позиции в
серверной цепочке и отмена только источником. Атомарная передача после
подготовки и сквозной тест двух клиентов ещё открыты.

### 2026-11-16 — готовность устройств к V2-переносу (33)

49 тестов с PostgreSQL 17 и gRPC. На уровне хранилища проверены отказ другой
стороне, сохранение готовности и позиции источника после пересоздания
репозитория, идемпотентный повтор и отклонение запоздалой готовности.
Сверка позиции с цепочкой событий и сквозная передача сессии пока открыты.

### 2026-11-16 — список целей V2-переноса (33)

47 backend-тестов, включая реальный gRPC и отдельную PostgreSQL 17. Проверены
доступ только исходного ПК, фильтрация занятых, недоступных и закреплённых
мест, а также повторная доступность после истечения резерва. RPC пока
не подключён к виджету. Расчёт условий и передача сессии остаются открытыми.

### 2026-11-16 — V2-перенос, закрепление цели (33)

39 backend-тестов прошли на отдельной PostgreSQL 17. Проверены повтор операции,
отмена источником, освобождение по дедлайну, конкуренция двух источников и
гонка с запуском новой сессии. Старый API отклоняет попытку переноса V2.
Миграция 0090 прошла upgrade, downgrade и повторный upgrade. Сквозной перенос
между клиентами, передача ledger и перезапуск исходного ПК пока не проверялись.

### 2026-10-19 — update HTTP/auth и GUI/file recovery (50)

55 scoped backend tests passed с GAMECLUB_TEST_POSTGRES_DSN на отдельной PostgreSQL
55439, включая 9 real HTTP-проверок JWT rotation/no secret echo, начала установки,
финального опроса, GUI/agent separation, membership race, confirmed chain.
13 admission/snapshot checks passed (test_session_admission_postgres и snapshot subset
существующего V2 integration suite). 227 .NET tests passed, включая блок входа,
сохранение активного ledger, испорченный journal, EXE replacement и rollback.
GUI/watchdog build на Linux — без предупреждений; тесты сохраняют прежний warning
xUnit1031 в AvaloniaHostSmokeTests.cs:289. Downgrade/upgrade 0085/86, scoped Ruff/format,
actionlint/diff прошли. Native Windows pipe/SCM/WTS/file locks и полный agent/CD ещё
не проверены и не выдаются за готовые; поставляемый release пока не менялся.

### 2026-10-19 — signed client package (50)

210 .NET tests passed, включая 9 новых проверок signature/archive/staging.
Standalone watchdog build — 0 warnings/errors. Python/OpenSSL packager: 4 tests
passed (хеши/подпись, x64, запрет перезаписи, детерминированный результат/пути).
Scoped Ruff и actionlint прошли. Это не Windows runtime или запущенный GitHub CI:
нет проверки SCM/WTS/IPC/замены EXE и ещё не подключён backend API.

### 2026-10-19 — client updates core, PostgreSQL (50)

41 passed: test_client_update_domain, test_client_update_postgres,
test_session_admission_postgres, test_session_transfer,
test_modules_reservations_sessions. Новые DB-тесты реально используют отдельную
PostgreSQL 16 в hubshell-cicd-postgres, loopback 55439: обе гонки вход/барьер,
атомарный откат раунда/барьера, сохранение отчётов, защита operation_id и прав.
Новые миграции 0083/0084: upgrade, downgrade до 0082 и повторный upgrade прошли.
Scoped Ruff check/format прошли. API/bootstrap/GUI/updater/TrueNAS эти проверки
не покрывают; стадии плана по ним не закрыты.

### 2026-10-19 — CI/CD, отдельная служба и Compose (50)

201 .NET tests passed; GUI/служба build без предупреждений, standalone watchdog
self-contained single-file win-x64 publish прошёл на Linux. Compose self-check
подтверждает отдельные тома, отсутствие source build и loopback ports; scoped
Ruff check/format и diff-check проходят. Dockhand MCP read-only inventory прошёл.
GitHub workflow/GHCR, запуск TrueNAS и PowerShell/SCM/WTS/Windows не проверены.
Барьер и обновление GUI пока отсутствуют; этапы плана не закрыты этим срезом.

### 2026-10-19 — план CI/CD (50)

Подготовлен [план 50](50-cicd-client-updates/PLAN.md). Проверены исходники
watchdog/Program, текущая поставка и Compose; проверена целостность diff.
Реализация, тесты runtime, TrueNAS/Dockhand и Windows pilot не выполнялись.

### 2026-10-19 — ночная активация и расход пакетов V2

- Постоянный `NightActivationMustSwitchLocalMinuteSource` до исправления
  падал: ожидался `package_consumed`, фактически `per_minute_debit`. После
  исправления проходят оба варианта: обычный ответ и потеря ответа с refresh.
- `dotnet test win-client/tests/GameClub.Client.Tests.csproj -p:Platform=x64`:
  **200 passed**. Включены signed purchase/activation, отсутствие повторной
  оплаты, сохранение pending facts/checkpoint, запрет увеличения остатка,
  midnight/timezone/start/end, закрытая очередь и stop/burn при закрытии окна.
  Restart проверен повторным чтением реального JSON-файла Linux dev-store;
  это не проверка Windows DPAPI. Есть прежнее предупреждение xUnit1031
  в AvaloniaHostSmokeTests.cs:289.
- `uv run --directory ./backend pytest tests/test_v2_snapshot_factory.py
  tests/test_v2_snapshot_ed25519.py tests/test_v2_offline_login.py
  tests/test_device_enrollment_portal.py -q`: **35 passed**. Новый gRPC-тест
  использует настоящий localhost transport и Ed25519-подпись с in-memory
  repository; проверяет срок окна и неизменный баланс при activation/refresh.
- Windows host `dotnet build win-client/src/GameClub.Client.Windows/GameClub.Client.Windows.csproj
  --configuration Release -p:Platform=x64`: **0 warnings/errors**, сборка на Linux.
- Ruff check/format для изменённых Python-файлов и `git diff --check` проходят.

Не проверены production-данные, PostgreSQL/Kafka доставка новых фактов,
ручная Avalonia-покупка на игровом ПК и native Windows/DPAPI. Рабочие сессии,
старые списания и pending facts не изменялись; автоматического возврата денег
нет. Сначала обновить backend-gRPC, затем клиент, после чего проверить на
Linux developer host реальную покупку/активацию, движение минут пакета и
неизменный баланс, затем доставку фактов серверу.


### 2026-10-18 — план V2-переноса клиента/гостя

Исследованы исходники и прежние требования; составлен
[V2-PLAN](33-session-transfer/V2-PLAN.md). V2 transport возвращает Unsupported,
гостевая кнопка отключена. Старые transfer-проверки относятся к V1 и не
подтверждают новый сценарий. Изменены только документы; runtime, БД,
Kafka, Linux developer-host и Windows не проверялись. План содержит
отдельные проверки гонок, 60-секундного expiry, ledger и восстановления.

### 2026-10-17 — отдельная бонусная аналитика

План 49: read-only owner-порт Clients, защищённый API и отчёт во вкладке
«Продажи»: потоки за период отдельно от текущих остатков; бонусы отдельно от
денежной выручки. 99 backend tests passed, 4 skips; 2 новых frontend tests и
production build проходят. Прежний AnalyticsView.test.tsx:215 падает отдельно.
Рабочая БД не менялась; ручная browser/Avalonia и Kafka проверка остаётся.


### 2026-10-17 — совместимость сессий и операторская корректировка

159 scoped backend tests passed / 5 skipped с отдельной PostgreSQL 17.
Memory/PostgreSQL: чтение старой сессии не принимает текущие ставки, повторный
begin сохраняет её disabled policy, новая сессия явно фиксирует программу.
Старый lease не получает новый grant. HTTP: активная V2-игра допускает точную
корректировку свободных бонусов, попытка затронуть резерв отклоняется, денежный
баланс не меняется. 16 frontend scenarios passed: сотые бонуса, причина,
подтверждение отрицательной суммы, сохранение payload/key при потере ответа,
история с автором/дельтой и отсутствие округления legacy целого поля.
Production build, scoped Ruff/format/diff проходят. Рабочая база не менялась;
браузерные/native Windows/live broker проверки и аналитика ещё не завершены.

### 2026-10-17 — переключатель поминутки и отмена неопределённого запроса

177 scoped backend tests passed / 6 skipped с отдельной PostgreSQL 17.
Проверены cancel до/после enable, запрет позднего enable, подтверждённый
checkpoint перед release, отсутствие повторного release нового резерва,
audit клиента/времени/ключа, сохранение прежнего offline бюджета при потере
ответа на увеличение. Quote учитывает свой резерв и fractional source carry;
пакетный quote не тратит резерв. Миграция 0082 дополнена cancelled marker до
выпуска, тестовая пустая история безопасно downgrade/upgrade; рабочая БД не менялась.
186 client tests passed на Linux: durable отмена после restart, отказ
повторного включения до cancel ack, refresh не включает отменённый запрос,
quote не резервирует и переключатель по умолчанию выключен. Headless Avalonia
проверяет наличие/начальное состояние панели. Windows-host Release build:
0 warnings / 0 errors; в тестовом проекте прежнее xUnit1031 предупреждение.
Ручные Linux developer-host/browser/native Windows и live Kafka/Redis ещё
не выполнены. Политика старых сессий, операторская точная корректировка и
бонусная аналитика остаются открытыми пунктами плана.

### 2026-10-17 — ядро бонусной поминутки V2

160 backend tests passed / 6 skipped с реальной отдельной PostgreSQL:
20/100% split, signed цена и зона, полный rollback обеих частей после wallet
write, конкурентный повтор без повторного debit, GAP до disable, ordered
release и stop, отсутствие денежной выручки при полной бонусной оплате.
Серверный quote не резервирует бонусы. 184 client tests passed на Linux:
подпись/checkpoint, durable запрос после потери ответа, непрерывность ledger,
неповторяемый расход и локальное отключение. Windows-host Release build:
0 warnings / 0 errors. Ruff/format изменённых файлов и diff проходят.
Пока не подключён видимый переключатель поминутки и отмена pending выдачи;
браузер, native Windows и live Kafka/Redis не проверены. Аналитика бонусов
остаётся незавершённой. Полная бонусная программа ещё не готова.

### 2026-10-17 — выдача бонусного V2-резерва

113 scoped backend tests passed / 5 skipped. Реальная тестовая PostgreSQL:
выдача/повтор/конкурентный повтор grant, snapshot/device/checkpoint guard,
откат резерва и замены активной версии при сбое сохранения. Миграция 0082
применена только к отдельной тестовой БД. Проверены server stop/interrupt и
повторный stop: резерв остаётся до ordered confirmed client stop. Ruff/format
и diff проходят, Windows-host Release build на Linux проходит. Local minute
split, C# применение grant/подписи и сквозной Kafka flow ещё не реализованы
или не подтверждены; этот срез не означает готовность бонусной поминутки.

### 2026-10-17 — бонусная покупка пакета и подтверждение в UI

Дополнение: точный wallet добавлен в V2 portal и основной Avalonia-виджет;
после этих изменений 31 backend portal/JWT/gRPC test и 180 client tests прошли.
Проверены отдельные суммы pending/reserve/available и сохранение копеек.

- Backend: 190 passed / 5 skipped, включая реальную отдельную PostgreSQL 17.
  Проверены 20/100% бонусной оплаты, скидка до расчёта, отсутствие денежного
  debit при нулевой части, stale quote, конкурентные ключи и полный rollback
  пакета/денег/бонусов/начисления. Миграции до `20261017_0081`, constraint суммы
  и явного выбора. Публичные HTTP и настоящий loopback gRPC/JWT: quote,
  повтор, неизменность денежной/бонусной частей и Ed25519 подпись receipt.
  Четыре memory-случая требуют PostgreSQL; live Kafka test пропущен без брокеров.
- Клиент: 179 tests passed на Linux, включая headless Avalonia, выключенный
  переключатель, блокировку подтверждения до ответа, durable pending выбор,
  запрет изменённого receipt, применение только денежной части без замены ledger.
  Windows-host Release build на Linux: 0 warnings / 0 errors. В тестовом проекте
  остаётся прежнее xUnit1031 предупреждение.
- Frontend: 29 scoped tests passed; полный прогон 103 passed / 1 failed
  (`AnalyticsView.test.tsx:215`, отсутствует ожидаемый текст состояния данных
  после переключения на продажи; отдельно повторяется, эти файлы не менялись).
  Production build проходит; предупреждение о bundle >500 KB остаётся.
- Ruff check/format проходят для 46 изменённых Python-файлов, diff check проходит.
  Общие Ruff-команды также проверяют generated protobuf и прежние исходники:
  там остаются нарушения, соседние файлы не переформатированы.
- Рабочие БД и приложение не обновлялись. Браузер, Kafka/Redis и native Windows
  не проверены; Linux build/headless не доказывают эти сценарии. Signed бюджет
  и бонусное списание поминутки, аналитика бонусов ещё не реализованы.

### 2026-10-17 — подтверждённые начисления и FIFO долга

[План 49](49-bonus-program/PLAN.md): 150 passed / 4 skipped. Реальная PostgreSQL 17 подтверждает покупку и bonus receipt в одной транзакции, откат после записи начисления и последующий review/retry, исходный actor/reason, FIFO со старыми не участвующими расходами, гонку погашения и receipt, cumulative minute fractions, подтверждённый V2 stop и release reserve. Проверены миграции до `20261017_0080`, перенос старого долга без бонусов и восстановление неиспользованных purchase snapshots. Core/API/memory, существующие sales/V2 tests проходят; Kafka smoke пропущен без Kafka/Redis, три memory-случая требуют PostgreSQL. Широкий unit/API: 422 passed / 23 skipped / 1 прежнее падение docstring-check на 8 guest/V2-тестах. Ruff/format/diff проходят. Бонусная оплата, signed/local V2, browser/UI/Avalonia и аналитика не подтверждены: реализация продолжается.

### 2026-10-17 — бонусный wallet, журнал и резерв

[План 49](49-bonus-program/PLAN.md): 95 scoped test passed, 1 skipped. PostgreSQL 17 — реальная миграция всей цепочки, nonzero legacy opening, negative/overflow rejection, безопасный downgrade и запрет потери истории; конкурентные операции и changed retry payload, общий rollback денег/бонусов/журналов, bigint/дроби, legacy top-up. Memory/API — JWT/permissions, read/history/correction и active V2 guard. Ruff/format/diff проходят. Широкий unit/API прогон: 411 passed, 23 skipped, 1 failed (`test_test_conventions`: 8 прежних guest/V2 функций без русских docstring). Полный `test_postgres_concurrency.py` дополнительно дал 4 прежних нарушения `ck_workstations_session_mode` из-за `server_owned`; отдельный client top-up проходит. Рабочая база прочитана read-only: 11 клиентов, бонусы 0, расхождения 0, migration head `20261013_0076`. Рабочая миграция, settlement, FIFO/начисления, Kafka, frontend и Avalonia runtime этим срезом не подтверждены.

### 2026-10-16 — расчётное ядро бонусов и аудит остатков

Первый срез [плана 49](49-bonus-program/PLAN.md): 46 тестов (`test_bonus_calculations.py`, `test_bonus_audit_postgres.py`, `test_modules_workstations_clients.py`). PostgreSQL 17 запущена отдельно во временном каталоге: проверены пустые остатки, расхождение ledger, orphan-записи, отрицательные суммы, переполнение, read-only транзакция и отсутствие изменений. Это тестовые временные таблицы, не фактическая инвентаризация рабочей БД. Ruff check/format и diff check проходят. Runtime, миграция, PostgreSQL финансовые гонки, Kafka, браузер и native Windows не проверялись: соответствующей интеграции ещё нет.

### 2026-10-16 — дизайн бонусной программы

[План 49](49-bonus-program/PLAN.md): согласованы продуктовые правила, обновлены контракты. Это документальный срез: автоматическое начисление, бонусная оплата и V2-резерв не реализованы. Тесты приложения, PostgreSQL/Kafka, браузер и native Windows для этого среза не выполнялись; проверки реализации перечислены в плане.

### 2026-10-15 — скидка категории для поминутной V2-игры

- Backend подписывает цену минуты через Catalog quote с категорией клиента.
  `OfflineTariffSnapshot.is_per_minute = 11` отличает бесплатную минуту от
  пакетного тарифа; старые положительные ставки поддерживаются.
- Клиент сохраняет баланс и активную сессию при нулевой цене со скидкой;
  grant и пакеты расходуются первыми. Бесплатная минута не создаёт debit,
  повтор границы идемпотентен. Виджет: «Бесплатно», компактный таймер: «∞».
- Linux: 79 backend-тестов (включая скидки 0/12,5/100% и округление),
  172 теста клиента (включая signed snapshot reader и headless виджет).
  Windows-host build: 0 ошибок/предупреждений. В тестовом проекте остаётся
  прежнее предупреждение xUnit1031. Ruff/format изменённых Python-файлов и
  `git diff --check` проходят. Graphify обновлён; прежние ошибки парсинга
  `frontend/src/api.ts` и `frontend/src/api/index.ts` ограничивают полноту графа.
- PostgreSQL/Kafka, браузер и native Windows не проверялись. Runtime frontend
  не менялся. Развёртывание и сборка поставляемого EXE не выполнялись:
  обновить клиент и backend, затем выполнить новый вход. Прежние снимки,
  активные ledger и исторические списания не исправляются этим изменением.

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


2026-10-12: `RequestedThemeVariant="Dark"` в Avalonia-клиенте устраняет зависимость
Fluent-полей от светлой темы ОС. Linux: `dotnet test win-client/tests/GameClub.Client.Tests.csproj
-p:Platform=x64 --filter FullyQualifiedName~AvaloniaHostSmokeTests --no-restore`
— 14 passed; сборка успешна, существующее предупреждение xUnit1031 остаётся.
Ручной ввод, фокус и наведение на Windows со светлой темой ОС не проверены.

2026-10-11: собрана `release/` — self-contained single-file Windows x64 EXE (~104 MiB),
server.ini и start-service.cmd/ps1 + install/uninstall. 158 .NET тестов прошли:
разбор INI, ошибка/дубликаты/небезопасный HTTP, чтение рядом с host, env priority.
PowerShell Parser 7.4.6 проверил синтаксис start/install/uninstall/publish.
`IncludeAllContentForSelfExtract=false`: отдельный .NET 8 Linux single-file probe
подтвердил BaseDirectory рядом с executable (true возвращает extraction directory).
Watchdog использует ProcessPath, не extraction directory. Права C:\GameClub защищает
installer: SYSTEM/Administrators F, Users RX, владелец Administrators, reparse запрещены.
Адрес клуба ещё не предоставлен: server.ini оставлен незаполненным, запуск installer
блокируется до заполнения GrpcAddress. Публичные snapshot keys нужны для V2-входа.
Windows EXE/SCM/WTS/ACL вручную не запускались; Linux publish этого не доказывает.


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


2026-10-11: карта мест по умолчанию 10 × 4 — 8 тестов MapScreen проходят,
`npm --prefix ./frontend run build` проходит. Ручная проверка в браузере и
пересборка Compose frontend не выполнены.

2026-10-11: `uv run --directory ./backend pytest tests/test_modules_cash.py
tests/test_jobs.py -q` — 18 passed. Проверены повторные запуски расписания,
ручное открытие после автозакрытия и закрытие на следующий день; Ruff проходит.
Это unit-проверка с memory repository, PostgreSQL adapter и обновлённый
Compose worker в этом срезе не проверены.

Дата последней проверки: `2026-10-03`.

Документ разделяет фактически проверенное поведение и то, что пока подтверждено
только исходниками или требует другой платформы.

| Срез | Что проверено | Результат | Граница доказательства |
| --- | --- | --- | --- |
| Backend foundation и модули | Ruff, unit/API/contract tests, metered billing, package windows/auto-next, locked consumption delta, snapshot/heartbeat, transfer, offline replay, settlement review/retry, manager credential, lockdown policy, analytics, payment parts, guest paid-start и entry decision; guest `active_tariff` snapshot с server-calculated remaining time; shared Dramatiq broker и dedicated metering queue | `153 passed, 18 skipped` без DSN; contract-layout assertions обновлены под текущие API/Avalonia boundaries; bounded-context split и Russian docstring guard проходят | DSN suite включает PostgreSQL mixed settlement fault/idempotency, package locked-delta, transfer two-target concurrency и offline duplicate-debit; production cross-owner UoW остаётся policy gap |
| PostgreSQL schema | Alembic migration chain through active-client, payment-parts, entitlement, guest-payment, login-grant, transfer, offline и settlement retry metadata migrations | `20260918_0061 (head)`; upgrade/rollback/upgrade rehearsal, constraints/column check и isolated backup/restore прошли | Production backup policy и cross-owner transaction boundary не утверждены |
| Isolated PostgreSQL test container | Отдельный `postgres:16-alpine` из `docker-compose.postgres-test.yml`, Alembic migration, repeatable seed и analytics adapter against `GAMECLUB_TEST_POSTGRES_DSN` | `234 passed`; отдельный PostgreSQL marker run `21 passed, 213 deselected`; seed повторно применён без дублей | Контейнер предназначен для локальных проверок; production backup/restore policy остаётся отдельной задачей |
| Backend typing and lint | Ruff check, Ruff format check и mypy по `src`/`tests` | все проверки успешно; mypy `Success: no issues found in 253 source files`; `314 files already formatted` | Типизация не заменяет runtime-проверки PostgreSQL, Redis, браузера или Windows |
| Guest persistence | Guest CRUD/search и ссылки `guest_id` в Reservation/Session | успешно | Memory/API contract checks; PostgreSQL concurrency matrix пропущена без DSN |
| Cash producer/approval boundary | provider-neutral producers, approvals, HTTP/gRPC contracts | успешно | Unit/API/contract suite; реальные provider webhook не подключены |
| gRPC | generated protobuf, client portal entitlement queue/explicit activation, analytics/workstation/business registration, auth/audit и optional TLS policy; `SessionSnapshot.active_tariff` с названием/количеством/elapsed/remaining; внешний `SystemService/GetHealth` и авторизованный `SessionService/GetSnapshot` через `:51051` | generated contract и mapping-тесты успешно; Compose rebuild/health успешно | external TLS deployment и full gRPC flow matrix не проверялись; private-LAN insecure transport допускается |
| Frontend | `76` тестов Vitest, проверка типов TypeScript, lint и production-сборка Vite; четыре вида отчёта аналитики | успешно; frontend и backend в Docker Compose готовы, оба health endpoint вернули HTTP `200`; четыре отчёта просмотрены в Chromium на Linux с данными локальной базы | Проверена ширина экрана `1600px`; нужно проверить мобильную раскладку и остальные сценарии в браузере |
| Analytics recognized revenue | Finance service передаёт период в PostgreSQL snapshot; v2 Finance API считает пополнения один раз и не прибавляет списания баланса | `21 passed, 4 skipped`; Ruff прошёл; Compose Finance API вернул HTTP `200` и данные пополнений после backend fix | Четыре теста PostgreSQL/Kafka пропущены без настроек тестовых зависимостей; Compose smoke прошёл на локальной базе |
| Device panel V2 refresh regression | Одинаковый набор команд в активной сессии, старые V1-сессии только для чтения, одна кнопка продажи | `2` целевых теста прошли; проверка типов и production-сборка прошли; все тесты фронтенда — `76 passed` | Нужно вручную проверить панель ПК в браузере |
| Workstation session-mode cache/cutover | Redis round-trip сохраняет `session_mode`; ключ кэша обновлён; migration `20261002_0071` переводит сохранённые места в V2 и блокирует запуск при активной V1-сессии | `17` целевых backend tests прошли; Ruff прошёл; full backend suite: `325 passed, 35 skipped`, один failure в общей проверке отсутствующих русских docstring | Миграция не применялась к рабочей БД; при активной V1-сессии сначала нужен подтверждённый `POST /api/v1/sessions/cutover/terminate-v1`; PostgreSQL migration не проверена на живой БД |
| Frontend test foundation | Vitest API-boundary tests: phone normalization, transfer idempotency header/JSON, bearer refresh + retry и public API error mapping; React component/accessibility slice для login, map, sale, booking, offline-routing и confirmation | `19 passed` (`npm run test`) | `fetch` контролируется только на HTTP boundary; browser visual/realtime matrix ещё не проверялась |
| HTTP/gRPC contract fixtures | authorized ASGI context, stable workstation/reservation HTTP DTO factories and shared snapshot expectation for HTTP/gRPC adapters | reservation API smoke and snapshot transport contract pass | real PostgreSQL/Redis adapters and native Windows transport remain separate evidence |
| Coverage guardrail | V8 frontend and pytest-cov backend reports with explicit thresholds | frontend `17.18%` lines / `17%` guardrail; backend `70.10%` lines / `70%` guardrail | first measured baseline; DSN/native/browser coverage remains unproven |
| Frontend live flow | operator login, persistent refresh после reload, spatial map, tariff/product checkout idempotency, catalog sale confirmation, analytics overview, settings и payment-methods CRUD | успешно; headed mock smoke прошёл dashboard/map, offline panel и booking panel; component tests покрывают базовую accessibility semantics | Полный browser matrix, duplicate/error/queue/entry/transfer/guest UI, visual regression и realtime transport ещё не проверялись |
| Windows client | структура слоёв, protobuf consumers, server EntryDecision в portal login/register и session start, snapshot/transfer gateway, DPAPI journal/sequence, package notification, server-backed guest tariff/remaining time, pre-auth gate, post-auth widget/tray и restart flow | source-level успешно; generated protobuf signature проверена временным protoc | WindowsAppSDK compile/runtime, reconnect/power-loss и native Windows пока не доказаны |
| Avalonia Linux developer host | `net8.0` Core emits shared `MainViewModel` with portable visibility states; Avalonia host contains access-gate, local `Ctrl+Alt+P` manager route, manager password/maintenance, portal/session, tariff confirmation, queue, transfer, history and booking UI | source/unit slice добавляет shortcut state tests и headless manager-surface checks; Linux build/test проверяют portable behavior | Linux does not prove physical Windows chord delivery, Windows tray, compact placement, DPAPI, restart or kiosk behaviour |
| Avalonia Windows-target artifact | `GameClub.Client.Avalonia` cross-publish `net8.0/win-x64` из Linux | создан `win-client/artifacts/avalonia-cross-publish/win-x64/Debug/GameClub.Client.Avalonia.exe` (`152064` bytes), framework-dependent | это только cross-compile artifact; Windows runtime, publish delivery и kiosk evidence не проверены |
| Avalonia Windows production host | `GameClub.Client.Windows` composes shared Avalonia UI with DPAPI journal, Windows restart/power, command stream, fullscreen/compact window mode with transparent rounded outer corners and native tray; `GameClub.Client.Windows.sln` is the Windows production entry | Linux source build succeeds with `0` warnings/errors; self-contained `win-x64` folder-publish creates `GameClub.Client.Windows.exe` (`152064` bytes, PE32+ GUI) and `hostfxr.dll` | Runtime, actual transparency/tray/window placement and kiosk policy need a native Windows machine |
| Local Figma canvas bridge | Node WebSocket parser/secret comparison tests, JavaScript syntax, `manifest.json` parse, local loopback `/health`, MCP `initialize` и `tools/list` | source-level успешно: `3` Node tests passed; bridge bound only to `127.0.0.1:3847` and exposed only `figma_status`/`figma_apply_batch` | Figma Desktop dev-plugin was not manually imported or paired in this Linux check; native layer creation, edit permission and cloud file access remain unverified |
| Windows publish | воспроизводимый self-contained publish script и single-file portable EXE через `build-portable-exe.ps1` | source-level успешно | Сам publish и запуск требуют Windows/.NET/Windows SDK; один EXE ещё не запускался на целевой машине |
| Windows native | Avalonia production host restore/build, access-gate под обычным пользователем, reconnect, темы, restart, tray и compact widget | не проверено | Native build/runtime запускать на Windows; Linux source build не заменяет этот check |
| Docker Compose | config validation, backend rebuild/restart, PostgreSQL/Redis readiness, migration `20260902_0048`, backend HTTP health/auth/entry decision, frontend startup, worker/scheduler и dedicated meter worker | успешно в текущем прогоне 2026-09-06; worker обрабатывает billing/cash actors, `/health/ready` и `/health/live` OK, backend HTTP/gRPC healthy | live meter на реальной пользовательской сессии и browser matrix требуют отдельного smoke; native Windows client остаётся отдельной проверкой |
| Catalog product edit regression | реальный PUT существующего товара через frontend proxy после пересборки backend | `200 OK` | Проверен товар `Кофе`; отдельная PostgreSQL integration matrix без test DSN по-прежнему пропускается |
| Product sales and analytics | продажа товара клиенту из баланса, уменьшение остатка, snapshots цены/себестоимости/категории, overview и client analytics через live HTTP; KPI, дни/часы, маржа, оплаты, зоны/ПК/тарифы/категории и клиентская статистика в UI | успешно | Smoke на локальном Compose; cash/guest сценарий дополнительно покрыт unit/API tests |
| Live metered sessions | per-minute tariff, tariff-configured free minutes, separate device login-grant subtraction, package consumption/auto-next, local time-window eligibility, delta debit, insufficient-balance stop и session meter persistence | backend unit slice `53 passed`; C# client full suite `113 passed`; manual Linux V2 session `582467e4-6726-4d5a-8c09-0b69e00b90f0` accepted 5 grant events, 3 per-minute debits and stop at zero balance | PostgreSQL DSN concurrency suite, fault injection and native Windows timer remain separate checks |
| V2 billing and guest tariff regression | local minute runner, balance debit after free time, debt boundary, package priority/purchase/early exit, guest cash/transfer/mixed payment and tariff restrictions | `22` new C# tests + `11` new Python tests; all pass; real Kafka worker accepted the manual session facts | full PostgreSQL cross-owner transaction proof and native Windows runtime are not covered by Linux/unit evidence |
| Operator map quick operations | карта как главный экран, PC context menu, tariff mini-cards, guest/client selection, inline product sale and top-up | успешно | Playwright headed smoke на локальном Compose; device command runtime требует Windows |
| Product contract audit | сравнение backend/frontend/win-client product contracts с кодом, CODEX и планами; implementation progress зафиксирован в плане 29 и планах 31–37 | source/unit + Compose/HTTP/gRPC/headed slice реализован; DSN suite добавила package/transfer/offline/settlement evidence; 11 subitems сведены в `EVIDENCE-20260902.md` | native Windows/kiosk, full browser/accessibility matrix и production security evidence остаются незакрыты |
| Plan 44 phases 0–5 / F-01…F-13 current slice | client groups/default assignment and bounded metered debt; tariff `sale_channel`; active-client entitlement `payment_parts`/cash-shift checkout with durable settlement review/retry; explicit deposit recipient confirmation; notification rules/stable event id with HTTP/gRPC snapshot transport; PcGrid/MapView session tooltip; fixes/plans/contracts synchronized | full backend `174 passed, 19 skipped`; API/contract `42 passed, 151 deselected`; Ruff clean; frontend typecheck and `25 passed`; production build successful; Win Client solution `42 passed`; mixed entitlement/reconciliation regression, client-group, notification, sale-channel, settings, deposit and tooltip tests pass; `git diff --check` clean | skipped PostgreSQL DSN tests, live Compose/browser smoke, native Windows sound/toast/access-gate/restart/timer, and automatic mixed-payment rollback remain outside current evidence/MVP boundary |
| Session recovery and tariff zones | heartbeat active-session snapshot, device-authenticated gRPC `Resume`, Win-client resume wiring, operator `group_id` tariff query, Win portal scoped snapshot, session/guest-payment backend guards | targeted HTTP/unit/gRPC checks и frontend production build успешно; backend suite: `153 passed, 18 skipped` | C# native Windows restart/power-loss/reconnect smoke требуют Windows/.NET окружения; operator management catalog намеренно остаётся unscoped |

Сборка и startup diagnostics: [../win-client/docs/WINDOWS-BUILD-AND-RUN.md](../win-client/docs/WINDOWS-BUILD-AND-RUN.md).
Функциональный smoke: [../win-client/docs/REAL-PC-VERIFICATION.md](../win-client/docs/REAL-PC-VERIFICATION.md).

Детальный evidence текущего среза планов 31–37 находится в
[37-platform-integration-evidence/EVIDENCE-20260902.md](37-platform-integration-evidence/EVIDENCE-20260902.md).

## Повторяемые команды

Каждый блок запускается из корня `/home/daniel/HubShell`; не переходите в
`backend`, `frontend` или `win-client`.

Backend:

```text
cd /home/daniel/HubShell
uv run --directory ./backend pytest -q -m "not integration and not slow"
uv run --directory ./backend pytest -q -m "api or contract"
GAMECLUB_TEST_POSTGRES_DSN=... GAMECLUB_TEST_REDIS_URL=... uv run --directory ./backend pytest -q -m integration
uv run --directory ./backend ruff format --check src tests
uv run --directory ./backend ruff check .
GAMECLUB_POSTGRES_DSN=... uv run --directory ./backend alembic current
```

Frontend:

```text
cd /home/daniel/HubShell
npm --prefix ./frontend run typecheck
npm --prefix ./frontend run test
npm --prefix ./frontend run build
```

Linux Avalonia developer host:

```text
cd /home/daniel/HubShell
dotnet restore win-client/GameClub.Client.sln --disable-parallel
dotnet build win-client/GameClub.Client.sln --configuration Debug --no-restore
dotnet test win-client/GameClub.Client.sln --configuration Debug --no-build
dotnet run --project win-client/src/GameClub.Client.Avalonia --configuration Debug --no-build
dotnet publish win-client/src/GameClub.Client.Avalonia/GameClub.Client.Avalonia.csproj --configuration Debug --runtime win-x64 --self-contained false
```

В текущем checkout SDK установлен локально как `8.0.425`; `global.json` задаёт
совместимую версию. Artifact `win-x64` не запускать и не считать Windows smoke
без отдельной Windows-машины.

Windows native:

```powershell
Set-Location "C:\Git\HubShell"
.\win-client\scripts\verify-windows.ps1 -Architecture x64 -Configuration Debug
```

| V2 anonymous guest launch | Backend one-time grant, signed guest payload, V2 client redemption and stop path | focused backend guest-access test, frontend SaleWorkspace 8-test slice and Linux client build/test passed | PostgreSQL migration/concurrency and native Windows runtime remain unverified |

## Правило обновления

Новый срез можно отметить проверенным только после проверки на уровне его
требования. Статическая проверка не заменяет native runtime, а unit-тест не
заменяет PostgreSQL concurrency или визуальный browser smoke.

### 2026-10-11 — гостевая очередь допродаж

- Backend: 79 тестов платежей, V2 guest access, metered billing, settlement,
  Clients/Workstations и session API прошли. Отдельный прогон с реальным
  изолированным PostgreSQL: 18 passed, включая сохранение session-bound
  платежа, snapshot тарифа, повторную выдачу grant и фильтр durable grant IDs.
- Новая миграция `20261011_0074` применена на чистом тестовом PostgreSQL
  вместе со всей цепочкой миграций; рабочая БД не изменялась.
- Linux: `dotnet test ./win-client/tests/GameClub.Client.Tests.csproj
  --configuration Debug -p:Platform=x64` — 130 passed; проверены signed
  schema-2 пакет, очередь, restart/dedupe, auto-next, сгорание и server stop.
- Frontend: SaleWorkspace — 10 passed; production build прошёл. Полный
  frontend — 82 passed, 1 failed: незатронутый AnalyticsView-тест
  `loads the additive v2 dashboard and exposes comparison and product states`
  ожидает текст `Состояние данных: Частичные данные`.
- Ruff затронутого backend и `git diff --check` прошли.
- Не выполнены запуск обновлённого Compose и ручной browser/Avalonia
  сценарий допродажи. Unit/adapter checks не доказывают живой UI/gRPC flow.

### 2026-10-11 — включение гостевой допродажи в рабочем dev-стеке

- Причина сохранявшегося POST 409: dev-frontend на 3102 проксировал запросы
  в старый HTTP backend на 8100; в его коде ещё не было payment.session_id.
- Пересобраны backend-migrate, backend-http и backend-grpc; рабочая БД
  обновлена с 0073 до `20261011_0074`. HTTP/gRPC контейнеры healthy.
- Live OpenAPI содержит session_id в GuestSessionPaymentRequest; gRPC
  protobuf содержит session_id и applied_grant_ids; frontend proxy 3102
  возвращает ожидаемый 401 на неавторизованный read-запрос guest-payments.
- Linux runtime клиент пересобран без ошибок/предупреждений. Запущенный
  ранее процесс не перезапускался и требует перезапуска для получения
  допродаж. Новую финансовую операцию для smoke не создавали.

### 2026-10-11 — hover остаток гостевой очереди

- Причина: operator SessionSnapshot содержал только исходный active_tariff,
  без оплаченных допродаж. Добавлен guest_packages через публичный порт
  GuestPaymentLookup; неподтверждённые платежи исключаются.
- Frontend учитывает всю очередь без двойного счёта active_tariff. Server
  projection расходует гостевые минуты по UTC minute boundaries, как V2
  runner; confirmed financial facts этот расчёт не создаёт.
- Backend срез: 75 passed, 1 skipped (PostgreSQL DSN не задан); после
  выравнивания minute boundaries — 73 passed в затронутом срезе. Frontend
  MapScreen/sessionTooltip: 16 passed; production build и Ruff прошли.
- HTTP/gRPC backend пересобраны и обновлены. В пользовательском Chrome
  на localhost:3102 подтверждено отображение гостевого пакета, общего
  остатка и окончания; на момент проверки ранние пакеты уже израсходованы.
- Тест 2 минуты текущего + 6 минут в очереди проверяет сумму 8 и оба тарифа.
  Ручная допродажа/финансовая операция для проверки не создавалась.

### 2026-10-11 — GAMECLUB_LOGIN_GRANT_MINUTES

- Unit: `uv run --directory ./backend pytest tests/test_modules_reservations_sessions.py tests/test_metered_billing.py tests/test_v2_offline_login.py -q` — 64 passed. Проверены grant 0/3, отказ для отрицательного/дробного/overflow значения, существующий grant 5 и списания.
- Ruff check/format изменённых Python-файлов пройдены; Compose config передаёт значение 1 всем backend-сервисам.
- Приложение не перезапускалось; PostgreSQL integration и native Windows smoke не запускались. Graphify update выполнен с предупреждениями парсера frontend и метаданных графа.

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

Проверки этого среза: .NET 161 passed; backend snapshot/login/gRPC portal
12 passed, enrollment/permissions/signature 15 passed; scoped Ruff check/format
passed. Windows runtime и сравнение одинакового snapshot на двух ОС не выполнены.

2026-10-11: отдельная категория `v2.minute` для диагностики
`ConsumeV2DueMinutesAsync`: этап ошибки, ledger/snapshot контекст и stack trace;
успешные minute commits без логирования пустых ticks. Проверено на Linux:
39 V2 access-gate/billing тестов, сборка и `git diff --check`.
Windows-запись client.log на реальном стенде ещё не проверена.

<<<<<<< HEAD
2026-10-12 — operator guest interrupt: backend guest access 2 passed / 1 PostgreSQL test skipped (DSN absent); V2AccessGate/V2LocalLedger/V2BillingLogic 76 passed on Linux. Windows host Release x64 build: 0 warnings/errors. Focused Ruff and git diff --check passed; graphify updated. Live admin→RPC→PC scenario and native Windows not checked.
=======
2026-10-12 — Windows desktop widget HWND_BOTTOM / Win+D recovery:
Windows host build на Linux: 0 warnings, 0 errors; существующие client tests:
161 passed после переноса поверх origin/V2. Native Win+D, повторный Win+D, HUD и Maintenance/tray на Windows
не проверены; Linux build/tests не проверяют user32/Explorer.
Graphify update недоступен: CLI не установлен.
>>>>>>> 6eff53637abdbff36cfb5824892a9a82fb64b00b

### 2026-10-13 — Xbox, реализация первого этапа

Доказательства, команды и ограничения — [план 48](48-xbox-places/PLAN.md).
Backend: 81 passed / 1 skipped в основном срезе, дополнительные Xbox API и
V2 PostgreSQL checks; 167 .NET tests passed. Frontend сценарии и production build
прошли. Chrome проверил создание места/тарифа, продажу и продление с реальным
backend. Миграция 0074 → 0075 на заполненной временной PostgreSQL сохранила
все прежние поля ПК, тарифов, активной сессии и продажи. Общие lint/Analytics
ошибки и старые fixtures описаны в плане, полный clean gate не заявляется.
Промышленная база, native Windows и Sonoff/TV не проверены.

2026-10-13: временно скрыта кнопка «Заблокировать клиент» в панели ПК из-за активного V2 ledger после display.lock; «Прервать сессию» сохранено. Проверено: 8 frontend-тестов (PcPanel/Xbox), production build. Развёртывание и браузер не проверены; существующий зависший ledger этим изменением не исправляется.

Проверка полного frontend набора после бонусной аналитики: 111 passed,
1 прежнее падение AnalyticsView.test.tsx:215 (статус товарного блока).
Изменение ожидания на асинхронное не устраняет ошибку; пробное изменение
откачено. Новые бонусные UI-тесты проходят. Graphify обновлён (прежние
предупреждения парсинга/метаданных сохраняются).


2026-10-17 — гонка выхода V2 и событий пакета исправлена. Серверный stop
может пометить пакет BURNED раньше доставки локальных package_consumed /
package_burned. Entitlements writer принимает такие отложенные факты только
для точного ID/подтверждённого ключа, с совпадающими тарифом, settled-статусом,
остатком и occurred_at не позже ended_at пакета. Legacy-поиск по тарифу для
BURNED не расширен. Терминальный статус/причина/время серверного сгорания
сохраняются: пакет не активируется заново. Ordered session_stopped затем
освобождает бонусный резерв обычной транзакцией Clients.
Регрессионный PostgreSQL-тест сначала воспроизвёл conflict, после исправления
проверяет stop до доставки consumed/burned/stop, повторы, отсутствие повторного
списания, запрет неверных остатков/тарифа и фактов после stop. Проверено:
26 passed, 3 broker-smoke skipped в test_v2_bonus_budget_postgres.py и
 test_v2_reconciliation_postgres.py. Клиентский текст выхода теперь поясняет,
что освобождение бонусов ждёт подтверждения списаний. Рабочие сервисы не
пересобирались; старый зависший резерв автоматически не освобождался.


2026-10-17 — восстановлен зависший резерв и проверено повторное включение.
В работающей базе резерв 7000 сотых бонуса принадлежал старой completed-сессии;
новая получила grant всего 39 сотых и закономерно оплатила минуту 39 бонусными
и 61 денежной копейкой при цене 100. Пересобран только v2-client-facts
(`docker compose up -d --no-deps --build v2-client-facts`). Из v2.failed-events
повторно доставлены исходные package_burned seq5 и session_stopped seq6 только
этой сессии, без изменения payload/ID и с проверкой связности hash-chain.
Оба факта accepted; резерв старой сессии освобождён, общий бонусный остаток
7000 сохранён, reserved=0. Прямых SQL-исправлений денег не было.
Регрессии: PostgreSQL enable → bonus minute → disable → money minute → enable
в той же сессии проходит; при 100% лимите деньги меняются только за выключенную
минуту. C# coordinator повторяет этот сценарий и сохраняет денежный баланс
при достаточном бонусном бюджете. 2 backend tests passed (новый сценарий и
гонка выхода), 1 focused C# test passed на Linux. Предупреждение xUnit1031
в прежнем AvaloniaHostSmokeTests.cs:289 остаётся. Native Windows не проверялся.

2026-10-17: автообновление бонусного резерва — 2 focused Linux C# tests passed:
пополнение резерва только при включённой оплате и доступных бонусах; отмена
потерянного включения не приводит к повторному включению при refresh. XAML
скомпилирован в составе test build. Внешний вид увеличенного переключателя
на Windows вручную не проверен. Прежнее предупреждение xUnit1031 остаётся.

2026-10-19: actionlint 1.7.7 проверил `.github/workflows/release.yml` без ошибок.

2026-10-19: план 50, watchdog loop/bootstrap — 236 .NET tests passed на Linux,
включая 9 новых agent scenarios (idle/active, разрешение до закрытия, потеря
begin/installed ответов, изменение готовности при закрытии, signature rejection,
health rollback и отказ запуска повреждённого EXE). Процессы/HTTP в этих тестах
подменены, файловая замена и криптография настоящие. GUI и standalone watchdog
собираются без предупреждений; прежний xUnit1031 остаётся только при test build.
5 packager tests с настоящими ZIP/OpenSSL, scoped Ruff/format, diff check прошли.
PowerShell отсутствует; SCM/DPAPI/ACL/WTS/file-lock на Windows не проверены.
Публикация/TrueNAS не выполнялись, финальные release binaries ещё не заменены.

2026-10-19: план 50, server manifest/mirror/CD parts — 56 scoped backend tests
на PostgreSQL (включая сохранение original/running client release), 236 .NET
tests; 6 real ZIP/RSA mirror checks, 6 CD phase/report checks, 4 server-order
checks с fake Compose subprocess. Отдельно реальный pg_dump/pg_restore в
hubshell-cicd-postgres восстановил контрольную строку 42, удалил временную restore
БД и повторно использовал проверенный dump без повторного restore. Исходная
контрольная таблица удалена; рабочие данные не затрагивались. Compose config
validator проверил read-only mirror volume. Scoped Ruff/format, actionlint и
diff check прошли. Полный server Compose stage и новый GitHub job ещё не запускались;
CLI daemon/постоянные digest в Dockhand/реальный mirror mount остаются следующими.

2026-10-19: план 50 CLI — 57 scoped backend tests passed на тестовой PostgreSQL,
4 real loopback HTTP checks (JWT refresh rotation/private persistence, redirects,
Dockhand variables merge) и 8 runner checks (fake backend/process boundary,
настоящие job/report files). Проверены resume после потери create response,
timeout без снятия barrier, server failure, unfinished-job priority и signed
checkout/dirty refusal. CLI --help, scoped Ruff/format/actionlint/diff check прошли.
Checkout/fetch в runner tests подменены: рабочий checkout агента не переключался.
Полный CLI на TrueNAS, cron, реальный Dockhand merge и весь Compose pipeline
не запускались; опубликованного нового выпуска пока нет.

2026-10-19: статус обновления в Settings — 64 scoped backend tests passed на
реальной тестовой PostgreSQL (operator-only /current, полный знаменатель,
not_ready/stale/obsolete различия и двойной успех), 18 frontend API/settings tests,
7 CD report tests, production build, scoped Ruff/format/actionlint/diff check.
Проверены loading/empty/error/rollback, потеря прежнего успеха при ошибке,
таймаут зависшего запроса, polling/unmount. Production build сохраняет прежнее
предупреждение о размере JS chunk. В CUA browsers=[]; попытка открыть iab вернула
Browser is not available. Browser layout, NAS и Windows runtime не проверены.

2026-10-19: 65 scoped backend tests passed, включая два .NET ClientUpdateAgent
через настоящий TCP HTTP/Uvicorn/PostgreSQL. Подтверждены busy/missing gate,
финальный round, restart отдельного backend process (проверен другой PID) и сохранение
barrier/reports в PostgreSQL, network failure
с durable local block, pilot order, rollback/whole-fleet failed, retry/2-из-2,
finish/local unblock, целостность server.ini/контрольного ledger-файла и JSON/text report.
Подписи/ZIP/HTTP/auth/файлы настоящие; GUI/process/IPC и локальные финансовые
показания симулируются. Финансовый V2 chain проверяется другими PG tests;
этот E2E не доказывает Kafka/native Windows поведение. 236 .NET tests passed,
UpdateAgentHost собран без warnings/errors. Повторная NAS inventory — без mutations.

2026-10-19: финальный аудит agent reports — 238 .NET tests passed и повторный
real TCP/HTTP/PostgreSQL E2E passed. После общего failed повторные ticks сохраняют
installed pilot и rolled_back второго PC; общий barrier держится до explicit retry.
Это исправляет потерю результата отката/установки при фоновых опросах.

2026-10-19: локальный publish из source 0c9d514a9d18c0cd7b36bf07e2ea8b55b3c0452a:
Windows GUI и watchdog Release win-x64 self-contained single-file, compression=false,
без warnings/errors. GUI 108204802 bytes, SHA256
5ab457346121b12ddb61bc3af7c7c9beeddebe5852fda61039bcac92cecd28a7;
EXE-only HubShell.zip 46524393 bytes, SHA256
c29e3ddc739139cf5d74192cff2e5615727efd253f8619656605297efeba1dca.
Watchdog 68688118 bytes; Setup ZIP 76279360 bytes, оба ZIP variants <100000000.
PE x64/embedded releaseId, RSA4096 signature, testzip/embedded hash, SHA256SUMS,
source/release installer parity и неизменность server.ini проверены. Бывший release
сохранён под output/cicd-release-0c9d514/previous-release. Private key вне Git;
public/signature/BUILD-INFO.json доступны в release. Native Windows/SCM не запускались.

2026-10-19: финальная PG матрица admission — 11 passed: клиентский и гостевой
вход в обоих порядках commit/barrier, transfer commit в обоих порядках с настоящим
PostgresSessionTransferRepository. При отказе target session/offer не изменяются;
при transfer-first barrier ждёт commit и замечает активный moved session.
Общий scoped backend набор — 69 passed (11.54s). Runtime C# после publish не менялся;
размеры/хеши текущих release files повторно совпали с BUILD-INFO, INI с backup.
Оставшиеся незакрытые критерии и ограничения сведены в плане 50/AUDIT.md.


### 2026-10-19 — план 50: live CI и Dockhand

- GitHub Actions run 39296815640 success, commit e300b4b2e03092fdb195ecfd3f7212cd513b82d1.
- Signed client/server manifests, SHA256SUMS, archive entries/hash проверены после download.
- Три GHCR images anonymous HEAD 200; backend anonymous pull на NAS выполнен;
  полный Dockhand deploy 59 success получил все images и создал 24 контейнера.
- 22 running/restarts 0, migration и topics exit 0. HTTP ready/live 200,
  operator login 200, workstations=[], current deployment=null; frontend proxy ready;
  настоящий SystemService.GetHealth: status ok, service gameclub-backend.
- Kafka consumers получили partitions, Dramatiq workers выполняют периодические jobs.
- release/ обновлён из CI, server.ini сохранён; HubShell.zip только HubShell.exe,
  46550584 bytes, Setup ZIP 76326753 bytes; полный provenance в BUILD-INFO.json.
- Не проверены native Windows, браузер, полный CD server-stage/cron и Windows rollout.
  Это отдельная пустая копия; рабочие volumes и ПК не переключались.

### 2026-10-21 — план 50: main / Compose layout

main 48fb647, CI 39576497937 success. Подписи client/server manifests,
commit/hash/ZIP проверены; digest трёх images сохранены в Dockhand.
Git stack 1 переименован в hubshell, branch main, compose.deploy.yml,
HUBSHELL_BIND_HOST=192.168.0.21. Все 10 secret vars сохранены.
Deploy 151 success: 24 контейнера созданы, 22 работают, migration/topics exit 0.
HTTP страницы и /health/ready через frontend: 200; operator login: 200;
/api/v1/clients и workstations: 200, пустые; current deployment=null.
SystemService.GetHealth: ok/gameclub-backend. Имена контейнеров hubshell-*.
Старые test-контейнеры остановлены и удалены без удаления volumes; старые
checkout-файлы перемещены в backups Dockhand. Тестовые данные не переносились.
Новые hubshell_* volumes пустые; пользователь позже подключит собственную БД/ПК.
Секреты копии сохранены, это не production cutover существующего клуба.
Оставлены только compose.local.yml и compose.deploy.yml; backend infra-only
использует первый файл с сервисами postgres redis. Граф Dockhand принимает YAML
без unknown-tag ошибок (preflight error findings=[]); visual UI не проверен.
Локальная папка release обновлена из того же CI, server.ini сохранён.
Не проверены подключение пользовательских volumes, Windows pilot и full CD cron.

2026-10-25: ночной пакет 21:00–07:00 / 19:37 / 240 ₽ / 2,33 ₽.
66 backend tests (`test_metered_billing.py`, `test_v2_offline_login.py`) и
59 .NET tests (`V2BillingLogicTests`, `V2AccessGateTests`,
`SessionTimeProjectionTests`) прошли на Linux. Новые проверки подтверждают
signed snapshot, отсутствие серверного повторного metering V2, клиентский
автопереход, денежные остатки, закрытие окна и повторные тики.
Нет доказательства реальной доставки Kafka, PostgreSQL reconciliation,
браузерного отображения и native Windows; причина инцидента не установлена.

### 2026-11-06 — независимые задания обновления ПК (план 50)

Отдельный локальный PostgreSQL 16, 127.0.0.1:55439: 46 passed в
`test_session_admission_postgres.py`, `test_client_update_postgres.py`,
`test_client_update_domain.py`, `test_client_update_http_postgres.py`.
Миграция 0087: upgrade, downgrade до 0086, повторный upgrade прошли.
Scoped Ruff, git diff --check прошли. Graphify обновлён с прежними parser/metadata
warnings. Проверен backend первого этапа; полная автодоставка, .NET E2E новой
схемы, NAS и Windows этим запуском не доказаны.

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

### План 50 — чистая установка из EXE

Linux: сборка Windows host x64 и 5 тестов packager. Тест архива проверяет точный состав и содержимое INI. UAC, права файлов, SCM и запуск GUI в сеансе Windows требуют проверки на клубном ПК.

### План 50 — источник выпуска без учётных данных

13 backend и 22 .NET теста на Linux. Проверены открытый HTTP-указатель, отсутствие ответа о неполном выпуске, получение и staging без Authorization и отказ при чужом ключе. Пробный публичный ключ найден в собранном Watchdog.dll. Публикация через GitHub Actions и выполнение службы Windows не проверены.

### План 50 — один адрес сервера и ключ V2

Linux: 19 backend, 28 .NET и 5 тестов упаковки, сборка Windows host x64. Проверены публичный ключ в HTTP-ответе, отсутствие ответа с ключом при ненастроенном подписании, новый и прежний форматы INI. Сквозная авторизация Windows против сервера и повторное получение ключа после сетевого сбоя на Windows не проверены.

### План 50 — разовая замена EXE

Linux: 32 теста обновления и сборка Watchdog. Проверены замена временного EXE, отложенная установка, отказ при порче или недоступности пакета, откат после неготового запуска и восстановление после прерванной замены. Решение о готовности и жизненный цикл GUI подставлены тестом.

### План 50 — интеграция стартовой проверки с Watchdog

Linux: сборки Windows GUI и Watchdog, 53 .NET и 16 backend тестов. Проверено, что запрос подтверждения связан с текущей установкой устройства и точными полями последнего факта. DPAPI, запуск процесса через WTS и реальная готовность нового окна требуют нативного Windows-прогона.

### План 50 — ручная проверка обновления

Linux: 52 .NET теста обновления и Avalonia, сборки GUI и Watchdog. Тест отказа от закрытия проверяет сохранение EXE, снятие запрета и успешную повторную попытку. Локальный обмен живых GUI и службы, UAC, ручная установка и откат требуют Windows-проверки.

### План 50 — переход старой установки

Linux: 56 .NET тестов, 5 тестов упаковки и сборка Windows host. Проверены сохранение прежнего INI, перенос нестандартного gRPC адреса и отказ при неизвестном V2 HTTP. Windows SCM и переход существующего пользователя через перезагрузку пока не проверены.

### План 50 — статус проверки на карте

Linux: 15 backend, 37 .NET, 7 frontend тестов и production build. Проверены запрос наблюдения без чтения задания, передача результата рядом с версией и отображение отката для ПК. Живой Windows heartbeat и отображение в браузере с сервером клуба не проверены.

### План 50 — совместимость соседних выпусков

Linux: 12 тестов публикации, 8 тестов подписанного зеркала и 9 backend-тестов на временной PostgreSQL после Alembic. Проверены потеря ответа при публикации, отказ от неподходящего предыдущего выпуска и одновременные старты сессий на двух ПК. Физические Windows-клиенты и клубный релиз в проверке не участвовали.

### План 50 — пилотная поставка

Linux: 38 .NET тестов, две сборки Windows, публикация self-contained win-x64 и подпись тестовым ключом. Проверены два разных EXE, три файла в Setup ZIP, встроенный публичный ключ, указатель HTTP и серверная сверка архива и EXE. Запуск EXE, SCM, DPAPI, named pipe и перезагрузка реального ПК пока не проверены.

### План 50 — окно HubUpdater

Linux: 39 .NET и 5 тестов упаковки, Windows x64 publish HubUpdater и Watchdog со встроенным окном, проверка ZIP из трёх файлов. Снят кадр Avalonia с подставленным состоянием загрузки. Нативное окно и обмен с Windows-службой не проверены.

### План 51 — переменные Bot API из Dockhand (TASK-92)

Linux: `compose.deploy.yml` интерполирует шесть `GAMECLUB_BOT_*` для `backend-http` из окружения стека; `Settings` получил `env_ignore_empty=True`, пустая строка означает «не настроено». `python3 scripts/check-compose.py` прошёл, `tests/test_bot_occupancy.py` и `tests/test_bot_auth.py` — 24 passed, 9 skipped (нужны `GAMECLUB_TEST_*`), Ruff check и `git diff --check` прошли. Ruff format-check падает на 5 прежних несвязанных файлах, изменённые файлы не затронуты. Применение стека в Dockhand и передача значений в контейнер не проверены.
