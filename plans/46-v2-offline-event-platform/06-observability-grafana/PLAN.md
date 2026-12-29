# V2.06 — Grafana, Loki, Tempo, Prometheus и alerting

Статус: `in_progress`
Владельцы: `backend/`, `win-client/`, `deploy/`
Зависимости: `V2.01`, `V2.02`, `V2.03`, `V2.04`

## Цель

Дать оператору и разработчику единую Grafana-точку расследования без хранения
секретов/PII в технической телеметрии.

## Задачи

1. [~] Добавить OpenTelemetry SDK в Windows client и backend: spans для local
   commit, outbox publish, Kafka consume, ServerInbox, financial transaction,
   analytics consume и payment result.
2. [~] Поднять OpenTelemetry Collector с redaction/enrichment policy; trace
   context передавать в Kafka headers.
3. [~] Развернуть Prometheus для приложений, Kafka, PostgreSQL и host metrics;
   Loki для structured logs; Tempo для traces; Grafana и Grafana Alerting.
4. [~] Запретить password/token/payment details/raw PII в logs/traces. Не
   использовать `client_id`, `session_id`, `operation_id` как Prometheus labels
   высокой кардинальности; для drill-down использовать trace/log fields.
5. [ ] Собрать landing dashboard: здоровье сервиса, активные/offline PCs,
   Kafka lag, oldest outbox age, inbox conflicts, reconciliation, payment and
   debit errors, DB/Kafka health.
6. [ ] Собрать linked панели: финансы/read-only analytics, session/source time,
   client sync, errors, traces. Из метрики должен открываться trace, затем
   безопасные логи и audit reference по `operation_id`.
7. [ ] Настроить alerts, routes, deduplication и runbooks для outbox SLO,
   consumer lag, no heartbeat, NEEDS_REVIEW spike, payment/debit failures,
   Kafka/PostgreSQL unavailable.
8. [ ] Задать retention, backup, RBAC и доступ к финансовым панелям/read-only
   datasource отдельно от обычного просмотра технических логов.

## Проверки

- TrueNAS публикует Grafana на `HUBSHELL_BIND_HOST:3300`. Без настройки адреса
  порт доступен только на самом сервере.
- искусственный duplicate, broker outage и payment retry видны во всех трёх
  сигналах: metric, trace и log;
- PII/secret scan telemetry payloads;
- alert delivery test и доказательство восстановления после outage.

## CP-016 — 2026-09-27: source-level контур наблюдаемости

Выполнено:

- в FastStream-процессе `v2-server-outbox` добавлены opt-in OpenTelemetry и
  Prometheus middleware; технические метрики намеренно не получают labels с
  идентификаторами клиента, сессии или операции;
- для Compose profile `v2` добавлены конфигурации и сервисы OpenTelemetry
  Collector, Prometheus, Loki, Tempo, Alloy и Grafana, а Grafana получает
  подготовленные datasource и стартовую панель V2;
- сбор docker-логов проходит через локальное правило маскирования типовых
  `password`/`token`/`authorization` значений до Loki;
- `docker compose config`, 42 backend contract-теста, Ruff и проверка формата
  diff прошли.

Осталось:

- образы наблюдаемости не были подняты: Docker daemon не может обратиться к
  Docker Registry по IPv6 (`network is unreachable`). Поэтому нет живого
  доказательства Grafana, Loki, Tempo, Prometheus, трассы или log redaction;
- не добавлены exporter-ы Kafka/PostgreSQL/host, alert rules, notification
  routes, RBAC, backup и Windows-клиентская instrumentation;
- сначала нужно устранить сетевую доступность Docker Registry и только затем
  выполнять e2e: outbox publish → metric/log/trace → Grafana drill-down.

## CP-031 — 2026-09-28: живой Compose-контур наблюдаемости

Выполнено:

- Compose-сервисы OpenTelemetry Collector, Prometheus, Loki, Tempo, Alloy и
  Grafana запущены. Для работоспособности исправлены: том Tempo теперь хранит
  данные в `/var/tempo`, OTLP-приёмники Collector и Tempo доступны внутри
  сети Compose, в Loki задано filesystem-хранилище delete requests, а Alloy
  получает Docker-цели через `discovery.docker`;
- Grafana отвечает на health-check, имеет datasource Prometheus/Loki/Tempo и
  панели `GameClub V2` и `GameClub V2 Event Platform`; Prometheus подтверждает
  состояние `up` у `v2-client-facts`;
- реальный факт Kafka дал два спана в Collector, одну трассу в Tempo и логи
  `Received`/`Processed` второго V2 worker в Loki.
- dashboard `GameClub — проблемные логи сервисов` содержит отдельные таблицы
  warning/error, HTTP 4xx и HTTP 5xx прикладных контейнеров `gameshell-*`,
  исключая Alloy, Prometheus, Grafana, Loki, Tempo и Pyroscope; уровень и
  HTTP-статус фильтруются в LogQL, поэтому видны и накопленные логи без нового
  label в Alloy.

Осталось:

- не выполнены secret-redaction test, metric→trace→log→audit drill-down по
  `operation_id`, Kafka/PostgreSQL/host exporter-ы, alert rules/routes, RBAC,
  backup и Windows instrumentation;
- production-параметры retention/доступа и проверка восстановления после
  outage остаются отдельной эксплуатационной работой.

## CP-032 — 2026-12-14: единый контур и третий V2-воркер

Выполнено:

- добавлен общий модуль `backend/src/gameclub_backend/observability.py`:
  OTel-провайдер, Kafka middleware, Prometheus-сервер, HTTP-middleware и
  gRPC-интерцептор. Три копии настройки в воркерах заменены одним вызовом;
- `v2-confirmed-analytics` получил OTel/Prometheus middleware и metrics-сервер
  на `9110`, который уже скрейпит Prometheus. Ранее панель
  `V2 confirmed analytics process` всегда была красной;
- HTTP и gRPC процессы получили spans и метрики длительности запросов на
  отдельном порту `9111`; Prometheus скрейпит `backend-http` и `backend-grpc`.
  В labels нет `client_id`/`session_id`/`operation_id`;
- логи пишутся как `level=... trace_id=... span_id=...`, поэтому лог можно
  связать с активным span и сработал фильтр warning/error в Loki;
- `docker compose config` для `compose.local.yml` и `compose.deploy.yml`
  проходит; unit-тесты наблюдаемости и логирования проходят.

Не проверено:

- живой прогон Compose и Grafana: не подтверждено, что Collector, Tempo и
  Prometheus получают новые спаны и метрики, а `up{job="backend-http"}` и
  `up{job="backend-grpc"}` равны 1;
- redaction секретов в спанах Collector, метрика→трейс→лог→audit drill-down,
  Kafka/PostgreSQL/host exporter-ы, alerts, RBAC, backup и Windows
  instrumentation остаются открытыми.

## CP-033 — 2026-12-14: бизнес-метрики V2-воркеров

Выполнено:

- `gameclub_v2_outbox_published_total`, `gameclub_v2_outbox_failed_total` и
  `gameclub_v2_outbox_oldest_pending_seconds` на порту `9108`: видно застрявшую
  очередь и повторяющиеся сбои отправки в Kafka;
- `gameclub_v2_client_facts_total{status}` и
  `gameclub_v2_confirmed_analytics_total{status}` на `9109`/`9110`: статус —
  замкнутый enum (`accepted`, `duplicate`, `gap`, `conflict`,
  `invalid_envelope`/`invalid_confirmed_event`), без `client_id`, `session_id`
  и `operation_id`;
- метрики заводятся только при включённом `GAMECLUB_V2_OBSERVABILITY_ENABLED`
  и в registry своего процесса; в Prometheus новые скрейп-джобы не нужны.

Проверено: unit-тесты метрик outbox и consumers, импорт трёх воркеров с
включённым флагом, Ruff.

Не проверено: панели Grafana под новые метрики и alert rules не добавлены;
живой прогон Compose не выполнялся.

## CP-034 — 2026-12-14: живая проверка контура и redaction

Выполнено и проверено на `compose.local.yml` (Docker 28.4.0):

- Prometheus видит `up=1` у `v2-server-outbox`, `v2-client-facts`,
  `v2-confirmed-analytics`, `backend-http` и `backend-grpc`; ранее
  `v2-confirmed-analytics` не отдавал метрики;
- метрики отдаются на `9108`–`9111`: outbox `published/failed/oldest_pending`,
  HTTP `gameclub_http_request_duration_seconds{endpoint="live"}` и gRPC
  `gameclub_grpc_request_duration_seconds{method=...,status="OK"}` после
  реального вызова `SystemService/GetHealth`;
- невалидный Kafka-факт дал `gameclub_v2_client_facts_total{status="invalid_envelope"}=1`,
  лог с `trace_id=17bf07c65f…`, и этот же trace найден в Tempo с событиями
  `v2.client-events process` и `v2.failed-events publish`; Loki отдаёт строку
  лога с `level=WARNING` и `trace_id`;
- Collector получил `attributes/redact` (address-процессор удаляет `password`,
  `token`, `authorization`, `http.request.header.authorization`, `db.statement`);
  проверочный span с этими атрибутами дошёл до Tempo только с `kept=yes`;
- dashboard `gameclub-v2-event-platform` провижинится с 9 панелями: добавлены
  `V2 outbox oldest pending`, `V2 outbox delivery rate`, `V2 fact statuses`;
- конфиг Collector проверен `otelcol-contrib validate`.

Осталось: alert rules и маршрутизация (Alertmanager/получатель не выбран),
Kafka/PostgreSQL/host exporters, RBAC, retention и backup.

Дополнение к CP-034: в datasource Loki добавлено derived field `TraceID`
(`trace_id=([0-9a-f]{32})`) со ссылкой на datasource Tempo, поэтому из лога в
Explore/dashboard можно сразу открыть связанный trace. Применяется после
перезапуска Grafana (провижининг datasource не перечитывается на лету).

## Задержка HTTP и PostgreSQL

- Панель `HTTP latency by endpoint` показывает p50/p95/p99 по методу и имени
  обработчика без health-check. Без запросов к ручке данных для неё нет.
- SQLAlchemy создаёт дочерний `db.query` под активным записываемым спаном.
  Видно время выполнения вызова драйвера, а не ожидание пула или commit.
  Текст SQL, параметры и сообщение ошибки в спан не пишутся.

## Идентификация SQL-вызовов в Tempo

1. На общем движке размечать каждый SQL-спан: тип операции из SQLAlchemy
   или из фиксированного списка SQL-ключевых слов. Для неизвестных — `OTHER`.
2. Для бизнес-запросов задавать короткое статическое `gameclub_query_name`
   через `execution_options`. Начать с поиска активной сессии, списка ПК и
   истории баланса. Не подставлять в имя пользовательские данные.
3. Проверить именованный и обычный запрос, ошибку и отсутствие SQL, параметров
   и текста исключения в спане. На стенде найти запрос по `db.query.summary`.

Полное автоматическое покрытие относится к SQL-вызовам внутри записываемых
трейсов общего движка. Ручные бизнес-имена не обязательны: иначе пришлось бы
дублировать разметку при каждом изменении репозитория. Миграции, прямые вызовы
драйвера, ожидание пула и операции вне записываемого трейса не входят в покрытие.

Локальная проверка после пересборки: `/health/ready` вернул `postgres: ok`.
Tempo нашёл трейс `d267c730910a305f0ba5eeeeda8854e8` по
`{ span.db.query.summary = "health.postgres" }`. В дочернем `db.query` только
`db.system.name=postgresql`, `db.operation.name=SELECT` и
`db.query.summary=health.postgres`. Бизнес-запросы на живом стенде не проверены.

## Медленные запросы в Grafana

Таблица показывает p95, число SQL-вызовов и число вызовов дольше 200 мс за
15 минут для HTTP/gRPC. Источник — `gameclub_db_query_duration_seconds`.
Измерение не зависит от записи трейса и включает ошибки. Ручные имена из
`DB_QUERY_NAMES` сохраняют приоритет; для скомпилированных SQLAlchemy-запросов
без ручного имени метка строится по именам таблиц (уникальные, сортированные,
через `+`, не более 4 таблиц и 80 символов). SQL-текст, параметры и значения
пользователя в метку и спан не попадают; raw SQL и `text()` без имени остаются
`unnamed`. Проверка БД исключена из таблицы; 200 мс — ориентир, не правило
алерта.

Фильтры V2 и проблемных логов читают оба Compose-префикса: `gameshell` и
`hubshell`. Метки Alloy не меняются, поэтому видны и ранее собранные логи.

## CP-035 — 2026-12-19: автоимена скомпилированных SQL-запросов

Панель `Медленные запросы к PostgreSQL` на сервере показывала
`SELECT · unnamed`, `INSERT · unnamed`, `UPDATE · unnamed` для запросов без
ручного `gameclub_query_name`. В `observability.py` добавлено безопасное
автоимя для скомпилированных SQLAlchemy-выражений: имена таблиц берутся из
метаданных запроса, сортируются и объединяются через `+` (не более 4 таблиц и
80 символов). Ручное имя из `DB_QUERY_NAMES` имеет приоритет; невалидное
ручное имя не используется. Raw SQL, `text()` и выражения без таблиц остаются
`unnamed`.

Проверено: `pytest tests/test_observability.py` — 6 passed; Ruff check и Ruff
format check по изменённым файлам прошли. Покрыты SELECT/INSERT/UPDATE/DELETE,
JOIN, приоритет и валидация ручного имени, ограничения длины/числа таблиц и
отсутствие SQL/значений в спанах. Не проверено: выкладка на сервер и живая
панель Grafana после релиза; проверить появление имён таблиц вместо `unnamed`.

## CP-036 — 2026-12-19: runtime backend без raw SQL (PRI-36 / #42)

В runtime `backend/src/gameclub_backend` больше нет вызовов `text()`/`sa.text()`/
`exec_driver_sql`; исключение — диагностический `modules/analytics/benchmark.py`.
Advisory-xact-локи всех модулей переведены на общий SQLAlchemy Core helper
`infrastructure/postgres_locks.py` с режимами exclusive/shared, `hashtext`/
`hashtextextended` и статическими именами `lock.advisory_xact` /
`lock.advisory_xact_shared`. Аналитический `heavy_postgres.py` переведён на
SQLAlchemy Core (`insert ... on_conflict_do_nothing/do_update`, select/update/
delete, RETURNING, JSONB); `rebuild_projection` сохраняет атомарный `TRUNCATE`
через `sa.DDL` со статическим именем `analytics.rebuild_projection`. Остальные
точечные запросы и DDL-выражения моделей (`postgresql_where`, `index_where`,
JSONB `server_default`, health, read-only транзакция, выборки/блокировки)
переведены на SQLAlchemy/диалектные конструкции без изменения схемы и семантики.

Проверено на Linux: быстрый набор 591 passed / 28 skipped / 225 deselected;
два падения остаются прежними и не связаны с задачей (`test_workstation_snapshot_cache.py`
ожидает ключ `:v5`, фактический `:v6`; `test_test_conventions.py` — 35 чужих
тестов без русских docstring). Целевые тесты локов/аналитики — 8 passed,
2 skipped; оставшиеся запросы/DDL и AST-запрет raw SQL — 13 passed; связанные
тесты — 18 passed, 14 skipped. Ruff check/format и `git diff --check` прошли.
Не проверено: исполнение PostgreSQL-тестов (17) на живой базе — `GAMECLUB_TEST_POSTGRES_DSN`
не задан, а запуск временного Docker-контейнера заблокирован правом доступа к
`/var/run/docker.sock`; живая панель Grafana после релиза не проверялась.

## CP-037 — 2026-12-21: Kafka UI для топиков и consumer groups (TASK-75)

Выполнено:

- в `compose.local.yml` и `compose.deploy.yml` добавлен `kafka-ui`
  (`ghcr.io/kafbat/kafka-ui:v1.5.1`): `KAFKA_CLUSTERS_0_NAME`,
  `KAFKA_CLUSTERS_0_BOOTSTRAPSERVERS=kafka:9092`,
  `KAFKA_CLUSTERS_0_READONLY=true`, без `DYNAMIC_CONFIG_ENABLED`; healthcheck
  `/actuator/health` через `wget --no-verbose --tries=1 --spider`,
  `depends_on kafka: service_healthy`, `restart: unless-stopped`;
- порт только на bind-host: локально
  `127.0.0.1:${GAMECLUB_KAFKA_UI_PORT:-3301}:8080`, в deploy
  `${HUBSHELL_BIND_HOST:-127.0.0.1}:3301:8080`;
- `scripts/check-compose.py` проверяет образ, env, read-only, отсутствие
  `DYNAMIC_CONFIG_ENABLED`, `depends_on`, точный массив healthcheck, `restart`,
  порты и переопределение `GAMECLUB_KAFKA_UI_PORT`;
- обновлены `.env.example`, `DOCKER.md` (порт, read-only, SSH-туннель с
  удалённой целью на фактический bind-host, UI не заменяет метрики/алерты) и
  `plans/50-cicd-client-updates/DEPLOYMENT.md`;
- фактические consumer groups — `client_session_facts` и `confirmed_analytics`;
  `v2-server-outbox` — producer, consumer lag у него нет (группы не
  переименовывались, чтобы не менять Kafka offsets).

Проверено: `docker compose config --quiet` для обоих файлов, рендер
`docker compose config --format json`, паритет local/deploy, переопределения
портов, `python3 scripts/check-compose.py` (включая мутационную проверку
healthcheck на временной копии), `git diff --check`. Живой запуск проверен на
сервере после синхронизации git stack `hubshell` до `main` (`3cac854`) и полного
deploy: `hubshell-kafka-ui-1` healthy, порт `192.168.0.21:3301->8080`, health
`UP`, кластер `ONLINE`/`readOnly=true`, видны топики `v2.*` и группы
`client_session_facts` и `confirmed_analytics` (`STABLE`, lag 0), read-only API
возвращает `405` (`This cluster is in read-only mode.`) на создание/публикацию и
удаление.

Примечание: app-only CD обновляет только сервисы образов релиза и не создаёт
новый `kafka-ui`; при добавлении сервиса требуется полный deploy стека в
Dockhand.

## CP-038 — 2026-12-21: без `*_created` и панели FastStream/Kafka (TASK-76)

Выполнено:

- в `x-backend-environment` (`compose.local.yml`, `compose.deploy.yml`) добавлено
  `PROMETHEUS_DISABLE_CREATED_SERIES: "true"` — наследуется всеми backend-сервисами,
  включая процессы метрик на `9108`–`9111`; дополнительно `observability.py`
  вызывает `disable_created_metrics()` до создания module-level метрик, чтобы
  отключение действовало и при прямом запуске Python вне Compose;
- в `v2-platform.json` исправлено перекрытие сетки панелей id 10/11 и добавлены
  панели id 12–15: published rate по `destination`/`status`, received/processed
  rate, ошибки и p95 задержки публикации; используются только
  `faststream_*_total`/`_bucket` через `rate`/`histogram_quantile`, без
  абсолютных counter'ов и `*_created`; версия дашборда 5;
- `scripts/check-compose.py` проверяет наличие переменной у `v2-server-outbox`,
  `v2-client-facts`, `v2-confirmed-analytics`, `backend-http`, `backend-grpc` в
  обоих конфигах;
- в `backend/tests/test_observability.py` добавлены регрессионные проверки
  отсутствия `*_created` в экспорте, семейств/`rate`/p95 и непересечения панелей;
  по находкам BugHunter тесты ужесточены против чужих абсолютных counter'ов и p95
  без `rate`, повторный вердикт — `APPROVED`.

Проверено на Linux: `pytest tests/test_observability.py` — 10 passed; Ruff
check/format по изменённым файлам; `python3 scripts/check-compose.py` (оба
Compose-конфига) и проверка JSON дашборда.

Не проверено: живой scrape `/metrics` на `9108`–`9111`, отсутствие исторических
`faststream_*_created` в Prometheus и отображение новых панелей в Grafana после
перезапуска — нужен стенд; исторические серии не чистились и уйдут по retention.
Метрики брокера Kafka (exporter, lag, диск) в задачу не входят.

## CP-039 — 2026-12-29: метрики Prometheus для live-слотов (TASK-106)

Выполнено:

- `deploy/observability/prometheus.yml`: пять прикладных job переведены с
  `static_configs` на `dns_sd_configs` с именами базового сервиса и слотов
  `-a`/`-b`, своими портами `9108`–`9111` и `refresh_interval: 30s`; `instance`
  берётся из `__meta_dns_name`. Docker DNS отдаёт только работающие контейнеры,
  поэтому локальный стек находит базовые имена, live-стек находит слоты, а
  остановленный фоновый слот не оставляет постоянную down-цель;
- `deploy/observability/grafana/dashboards/v2-platform.json`: regex логов
  контейнеров `v2-server-outbox`, `v2-client-facts`, `v2-confirmed-analytics`
  допускает суффикс слота `-[ab]`;
- `DOCKER.md`: предупреждение об observability live-слота обновлено.

Проверено: `promtool check config` для нового `prometheus.yml` — SUCCESS;
`python3 scripts/check-compose.py` — OK; JSON дашборда парсится;
`git diff --check` — OK. Из контейнера Prometheus имена активных слотов
`backend-http-a/-b:9111`, `backend-grpc-a/-b:9111`, `v2-server-outbox-a:9108`,
`v2-client-facts-a:9109`, `v2-confirmed-analytics-a:9110` отдают `/metrics`
`200 OK`, а остановленный `v2-server-outbox-b:9108` не резолвится, поэтому
DNS SD не создаст для него down-цель.

Не проверено: живой scrape после синхронизации конфига на сервере и
перезапуска Prometheus; на сервере продолжает работать прежний конфиг с
базовыми именами.
